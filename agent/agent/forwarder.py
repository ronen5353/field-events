"""Background task that drains the outbox to the central server.

Delivery semantics: AT-LEAST-ONCE from the agent + IDEMPOTENT ingest on the server (event_id is the
primary key) = each event stored exactly once, even if a response is lost and we re-send.

Response handling:
  2xx            -> sent (200 duplicate also counts: the server already has it)
  400/409/422    -> dead letter: the server says the event itself is invalid; retrying cannot help
  401/403        -> retry with backoff: a configuration problem (token) - never drop data for it
  429/5xx/network -> retry with exponential backoff + jitter
On a connection-level failure the current batch stops, so a down server is not hammered with
one request per queued event.
"""

import asyncio
import logging
import random
import time

import httpx

from agent.outbox import SqliteOutbox

log = logging.getLogger(__name__)
_PERMANENT_FAILURES = {400, 409, 422}


class Forwarder:
    def __init__(self, outbox: SqliteOutbox, client: httpx.AsyncClient, *, server_url: str, token: str,
                 retry_base: float, retry_max: float, idle_poll: float, sent_retention_seconds: float):
        self._outbox = outbox
        self._client = client
        self._url = server_url.rstrip("/") + "/api/ingest/events"
        self._headers = {"Authorization": f"Bearer {token}"}
        self._retry_base, self._retry_max, self._idle_poll = retry_base, retry_max, idle_poll
        self._retention = sent_retention_seconds
        self._wake = asyncio.Event()
        self._consecutive_outages = 0  # drives a global pause while the server is unreachable
        self.server_reachable: bool | None = None  # exposed on /health

    def wake(self) -> None:
        """Called after enqueue so a new event is sent immediately instead of on the next poll."""
        self._wake.set()

    def backoff(self, attempts: int) -> float:
        delay = min(self._retry_max, self._retry_base * (2 ** attempts))
        return delay * random.uniform(0.5, 1.0)  # jitter: many agents don't retry in lockstep

    async def run(self) -> None:
        last_purge = 0.0
        while True:
            # Clear BEFORE reading the outbox: an enqueue that happens during the drain re-sets the flag,
            # so the sleep below returns immediately instead of missing that event for idle_poll seconds.
            self._wake.clear()
            try:
                await self.drain_once()
                if time.time() - last_purge > 3600:
                    await asyncio.to_thread(self._outbox.purge_sent, self._retention)
                    last_purge = time.time()
            except Exception:
                log.exception("forwarder iteration failed")
            await self._sleep_until_next()

    async def drain_once(self) -> int:
        """Send every due item once. Returns how many were delivered."""
        delivered = 0
        for item in await asyncio.to_thread(self._outbox.due):
            outcome = await self._send(item.event_id, item.envelope.model_dump(mode="json"), item.attempts)
            if outcome == "sent":
                delivered += 1
                self._consecutive_outages = 0
            elif outcome == "unreachable":
                self._consecutive_outages += 1
                break
        return delivered

    async def _send(self, event_id: str, body: dict, attempts: int) -> str:
        try:
            r = await self._client.post(self._url, json=body, headers=self._headers)
        except httpx.TransportError as e:  # connection refused, DNS, TLS, timeout
            self.server_reachable = False
            await self._retry(event_id, f"transport: {e!r}", attempts)
            return "unreachable"

        self.server_reachable = True
        if r.is_success:
            await asyncio.to_thread(self._outbox.mark_sent, event_id)
            log.info("forwarded %s -> %s%s", event_id, r.status_code, " (duplicate)" if r.status_code == 200 else "")
            return "sent"
        if r.status_code in _PERMANENT_FAILURES:
            await asyncio.to_thread(self._outbox.mark_dead, event_id, f"{r.status_code}: {r.text[:300]}")
            log.error("server rejected %s permanently: %s %s", event_id, r.status_code, r.text[:200])
            return "dead"
        if r.status_code in (401, 403):
            log.error("server refused agent credentials (%s) - check AGENT_TOKEN", r.status_code)
        await self._retry(event_id, f"http {r.status_code}", attempts)
        return "unreachable" if r.status_code >= 500 or r.status_code == 429 else "retry"

    async def _retry(self, event_id: str, error: str, attempts: int) -> None:
        delay = self.backoff(attempts)
        log.warning("delivery of %s failed (%s), attempt %d, retry in %.1fs", event_id, error, attempts + 1, delay)
        await asyncio.to_thread(self._outbox.mark_retry, event_id, error, time.time() + delay)

    async def _sleep_until_next(self) -> None:
        if self._consecutive_outages:
            # Server down: pause the whole forwarder (new events keep landing safely in the outbox).
            await asyncio.sleep(self.backoff(self._consecutive_outages - 1))
            return
        next_at = await asyncio.to_thread(self._outbox.next_due_at)
        timeout = self._idle_poll if next_at is None else max(0.0, min(self._idle_poll, next_at - time.time()))
        try:
            await asyncio.wait_for(self._wake.wait(), timeout=timeout)
        except TimeoutError:
            pass
