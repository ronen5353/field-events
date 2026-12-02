"""Delivers notifications, choosing the channel per recipient.

    use case: change + uow.outbox.add(n) ──one DB transaction──► commit ──after_commit──► hub.wake()
                                                                                             │
    worker: read undelivered outbox rows ─► for each recipient: online? ── yes ─► WebSocket (instant, in-app)
                                         ─► mark row delivered                └─ no ──► Web Push (OS notification)

Transactional outbox: a notification exists if and only if its change was committed. A crash after
commit loses nothing - undelivered rows are picked up when the worker (re)starts. Delivery is
at-least-once; messages mean "this changed, refresh", so a repeat is harmless (and a repeated push
replaces the previous one thanks to the notification `tag`).

The mode decision is made per recipient AT DELIVERY TIME, based on whether the WebSocket send
actually reached them. There is no stored "mode" that can go stale: closing the last tab switches
that user to push for the very next notification, and reopening switches back.

Ephemeral notifications (technician online/offline) skip the table via publish(): replaying a stale
presence change after a restart would be wrong, and presence is rebuilt from live sockets anyway.

Scaling note: one worker per process. With several server instances, rows must be claimed
(e.g. UPDATE ... OUTPUT ... WITH (READPAST, UPDLOCK)) and fan-out goes through a Redis backplane.
"""

import asyncio
import logging
import time

from app.application.notifications import Notification
from app.application.ports import PushSender
from app.infrastructure.realtime.connection_manager import ConnectionManager

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 5
POLL_SECONDS = 5.0              # safety net if a wake-up is missed
PURGE_EVERY_SECONDS = 3600
KEEP_DELIVERED_SECONDS = 24 * 3600


def push_payload(n: Notification) -> dict:
    """Format understood by Angular's service worker (ngsw): shows the notification and, on click,
    focuses an open app window or opens a new one at `url`."""
    assert n.push is not None
    return {
        "notification": {
            "title": n.push.title,
            "body": n.push.body,
            "icon": "/icons/icon-192x192.png",
            "tag": n.data.get("id") or n.type,  # same event -> replaces the previous notification
            "data": {
                "type": n.type,
                "url": n.push.url,
                "onActionClick": {"default": {"operation": "navigateLastFocusedOrOpen", "url": n.push.url}},
            },
        }
    }


class NotificationHub:
    def __init__(self, connections: ConnectionManager, uow_factory, push_sender: PushSender):
        self._connections = connections
        self._uow_factory = uow_factory
        self._push = push_sender
        self._ephemeral: asyncio.Queue[Notification] | None = None
        self._wake: asyncio.Event | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._task: asyncio.Task | None = None
        self._lock: asyncio.Lock | None = None
        self._last_purge = 0.0

    # --- lifecycle (called from FastAPI lifespan) ---
    def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._ephemeral = asyncio.Queue()
        self._wake = asyncio.Event()
        self._lock = asyncio.Lock()
        self._wake.set()  # deliver anything left over from before a restart
        self._task = asyncio.create_task(self._run(), name="notification-hub")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def drain(self) -> None:
        """Deliver everything committed/published so far (used by tests)."""
        await self._drain_once()

    # --- called from request threads ---
    def wake(self) -> None:
        """after_commit hook of the unit of work: there may be new outbox rows."""
        if self._loop is not None and self._wake is not None:
            self._loop.call_soon_threadsafe(self._wake.set)

    def publish(self, notification: Notification) -> None:
        """Ephemeral, not persisted (presence)."""
        if self._loop is None or self._ephemeral is None:
            log.warning("notification hub not started, dropping %s", notification.type)
            return
        self._loop.call_soon_threadsafe(self._ephemeral.put_nowait, notification)
        self.wake()

    # --- worker ---
    async def _run(self) -> None:
        assert self._wake is not None
        while True:
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=POLL_SECONDS)
            except TimeoutError:
                pass
            self._wake.clear()  # cleared BEFORE reading, so a commit during the drain triggers another pass
            try:
                await self._drain_once()
                await self._maybe_purge()
            except Exception:  # e.g. DB unavailable: keep the worker alive, rows stay pending
                log.exception("notification delivery pass failed")

    async def _drain_once(self) -> None:
        assert self._lock is not None and self._ephemeral is not None
        async with self._lock:  # the worker and drain() never deliver the same rows concurrently
            while not self._ephemeral.empty():
                await self._safe_deliver(self._ephemeral.get_nowait())
            while True:
                batch = await asyncio.to_thread(self._pending)
                if not batch:
                    return
                for outbox_id, n in batch:
                    try:
                        await self._deliver(n)
                        await asyncio.to_thread(self._mark, outbox_id, None)
                    except Exception as e:
                        log.exception("failed to deliver outbox row %s (%s)", outbox_id, n.type)
                        await asyncio.to_thread(self._mark, outbox_id, repr(e))

    async def _safe_deliver(self, n: Notification) -> None:
        try:
            await self._deliver(n)
        except Exception:
            log.exception("failed to deliver ephemeral %s", n.type)

    async def _deliver(self, n: Notification) -> None:
        aud = n.audience
        online_targets = {u for u in aud.user_ids if self._connections.is_online(u)}
        for role in aud.roles:
            online_targets |= self._connections.online_users_with_role(role)

        reached = await self._connections.send_to_users(online_targets, {"type": n.type, "data": n.data})
        log.info("%s -> realtime to users %s", n.type, sorted(reached))

        if n.push is None:
            return
        everyone = await asyncio.to_thread(self._resolve_audience, n)
        offline = everyone - reached
        if offline:
            await asyncio.to_thread(self._push_to, offline, push_payload(n))
            log.info("%s -> web push to offline users %s", n.type, sorted(offline))

    async def _maybe_purge(self) -> None:
        if time.monotonic() - self._last_purge > PURGE_EVERY_SECONDS:
            self._last_purge = time.monotonic()
            await asyncio.to_thread(self._purge)

    # --- blocking helpers, run in a worker thread ---
    def _pending(self) -> list[tuple[int, Notification]]:
        with self._uow_factory() as uow:
            return uow.outbox.pending()

    def _mark(self, outbox_id: int, error: str | None) -> None:
        with self._uow_factory() as uow:
            if error is None:
                uow.outbox.mark_delivered(outbox_id)
            else:  # gives up after MAX_ATTEMPTS so one bad row can't block the rest forever
                uow.outbox.mark_failed(outbox_id, error, max_attempts=MAX_ATTEMPTS)
            uow.commit()

    def _purge(self) -> None:
        with self._uow_factory() as uow:
            removed = uow.outbox.purge_delivered(KEEP_DELIVERED_SECONDS)
            uow.commit()
        if removed:
            log.info("purged %d delivered outbox rows", removed)

    def _resolve_audience(self, n: Notification) -> set[int]:
        ids = set(n.audience.user_ids)
        if n.audience.roles:
            with self._uow_factory() as uow:
                for role in n.audience.roles:
                    ids |= {u.id for u in uow.users.list_by_role(role)}
        return ids

    def _push_to(self, user_ids: set[int], payload: dict) -> None:
        with self._uow_factory() as uow:
            subs_by_user = uow.push_subscriptions.list_for_users(user_ids)
            gone = [s.endpoint for subs in subs_by_user.values() for s in subs if not self._push.send(s, payload)]
            for endpoint in gone:
                uow.push_subscriptions.delete(endpoint)
            if gone:
                uow.commit()
