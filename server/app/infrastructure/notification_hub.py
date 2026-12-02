"""Routes each Notification to the right channel per recipient.

    use case ──publish()──► asyncio.Queue ──worker──► online?  ── yes ─► WebSocket (instant, in-app)
                                                             └─ no ──► Web Push   (OS notification)

The mode decision is made per recipient AT DELIVERY TIME, based on whether the WebSocket send
actually reached them. So there is no stored "mode" that can go stale: closing the last tab
switches that user to push for the very next notification, and reopening switches back.

publish() only enqueues, so the HTTP request (e.g. the agent's ingest call) never waits for
fan-out or for the push service.
"""

import asyncio
import logging

from app.application.notifications import Notification
from app.application.ports import PushSender, UnitOfWork
from app.infrastructure.realtime.connection_manager import ConnectionManager

log = logging.getLogger(__name__)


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
        self._queue: asyncio.Queue[Notification] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._task: asyncio.Task | None = None

    # --- lifecycle (called from FastAPI lifespan) ---
    def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._queue = asyncio.Queue()
        self._task = asyncio.create_task(self._run(), name="notification-hub")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def drain(self) -> None:
        """Wait until everything published so far is delivered (used by tests)."""
        if self._queue:
            await self._queue.join()

    # --- NotificationPublisher port ---
    def publish(self, notification: Notification) -> None:
        if self._loop is None or self._queue is None:
            log.warning("notification hub not started, dropping %s", notification.type)
            return
        # Use cases run in FastAPI's threadpool (sync DB code); hand over to the event loop thread-safely.
        self._loop.call_soon_threadsafe(self._queue.put_nowait, notification)

    # --- worker ---
    async def _run(self) -> None:
        assert self._queue is not None
        while True:
            n = await self._queue.get()
            try:
                await self._deliver(n)
            except Exception:  # one bad notification must not kill the worker
                log.exception("failed to deliver %s", n.type)
            finally:
                self._queue.task_done()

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

    # --- blocking helpers, run in a worker thread ---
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
