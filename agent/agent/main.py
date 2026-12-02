"""Field events agent: receives events from many sources, stores them durably, forwards to the server.

    source ──HTTPS + HMAC──► POST /ingest/{source_id} ──► adapter.normalize ──► outbox (SQLite, fsync)
                                                                                  │  202 Accepted
    polling sources (MQTT, simulator...) ──emit()──────────────────────────────►─┘
                                                                                  ▼
                                                    forwarder (retry/backoff) ──HTTPS + agent token──► server

Run: uv run uvicorn agent.main:create_app --factory --port 8100
"""

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import httpx
from fastapi import FastAPI, HTTPException, Request, status
from field_events_contracts import EventEnvelope, make_event_id
from pydantic import ValidationError

from agent import security
from agent.config import Settings
from agent.forwarder import Forwarder
from agent.outbox import SqliteOutbox
from agent.sources import REGISTRY, SourceConfig, load_sources
from agent.sources.base import NormalizedEvent, is_push

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s [%(name)s] %(message)s")
log = logging.getLogger("agent")

MAX_BODY_BYTES = 64 * 1024  # events are small messages; anything bigger is rejected before parsing


def _utc(d: datetime | None, default: datetime) -> datetime:
    if d is None:
        return default
    return d.replace(tzinfo=UTC) if d.tzinfo is None else d.astimezone(UTC)


def build_envelope(source_id: str, ev: NormalizedEvent) -> EventEnvelope:
    now = datetime.now(UTC)
    return EventEnvelope(
        event_id=make_event_id(source_id, ev.external_id),
        source_id=source_id,
        external_id=ev.external_id,
        title=ev.title,
        description=ev.description,
        location=ev.location,
        priority=ev.priority,
        occurred_at=_utc(ev.occurred_at, now),
        received_at=now,
    )


def create_app(settings: Settings | None = None, *, transport: httpx.AsyncBaseTransport | None = None,
               start_background: bool = True) -> FastAPI:
    settings = settings or Settings()
    sources: dict[str, SourceConfig] = {s.id: s for s in load_sources(settings.sources_file) if s.enabled}
    push_adapters = {sid: REGISTRY[c.type](c) for sid, c in sources.items() if is_push(REGISTRY[c.type])}
    polling = [REGISTRY[c.type](c) for c in sources.values() if not is_push(REGISTRY[c.type])]

    outbox = SqliteOutbox(settings.outbox_path)
    client = httpx.AsyncClient(timeout=settings.request_timeout_seconds, verify=settings.server_tls_verify,
                               transport=transport)
    forwarder = Forwarder(
        outbox, client, server_url=settings.server_url, token=settings.agent_token.get_secret_value(),
        retry_base=settings.retry_base_seconds, retry_max=settings.retry_max_seconds,
        idle_poll=settings.idle_poll_seconds, sent_retention_seconds=settings.sent_retention_hours * 3600,
    )

    async def accept(source_id: str, ev: NormalizedEvent) -> EventEnvelope:
        envelope = build_envelope(source_id, ev)
        inserted = await asyncio.to_thread(outbox.enqueue, envelope)
        log.info("accepted %s from %s%s", envelope.event_id, source_id, "" if inserted else " (duplicate, ignored)")
        forwarder.wake()
        return envelope

    async def supervise(src) -> None:
        """Keep a polling source alive: restart with a delay if it crashes."""
        while True:
            try:
                await src.run(lambda ev, sid=src.config.id: accept(sid, ev))
                return
            except asyncio.CancelledError:
                raise
            except NotImplementedError as e:
                log.warning("source %s disabled: %s", src.config.id, e)
                return
            except Exception:
                log.exception("source %s crashed, restarting in 10s", src.config.id)
                await asyncio.sleep(10)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        tasks = []
        if start_background:
            tasks.append(asyncio.create_task(forwarder.run(), name="forwarder"))
            tasks += [asyncio.create_task(supervise(s), name=f"source:{s.config.id}") for s in polling]
        log.info("agent up: %d push sources %s, %d polling sources, server %s",
                 len(push_adapters), sorted(push_adapters), len(polling), settings.server_url)
        yield
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await client.aclose()

    app = FastAPI(title="Field Events Agent", version="0.1.0", lifespan=lifespan)
    app.state.outbox, app.state.forwarder = outbox, forwarder

    @app.post("/ingest/{source_id}", status_code=status.HTTP_202_ACCEPTED)
    async def ingest(source_id: str, request: Request) -> dict:
        """Endpoint for external sources. Body = the source's own JSON format, signed with its secret.

        202 means: durably stored by the agent, delivery to the server will follow (possibly later).
        """
        body = await request.body()
        if len(body) > MAX_BODY_BYTES:
            raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "event too large")

        adapter = push_adapters.get(source_id)
        # Unknown source and bad signature get the SAME answer: don't reveal which source ids exist.
        if adapter is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "unknown source or invalid signature")
        try:
            security.verify(
                adapter.config.secret.get_secret_value(),
                request.headers.get(security.TIMESTAMP_HEADER),
                request.headers.get(security.SIGNATURE_HEADER),
                body,
                max_skew_seconds=settings.max_clock_skew_seconds,
            )
        except security.SignatureError as e:
            log.warning("rejected request for source %s: %s", source_id, e)
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "unknown source or invalid signature") from None

        try:
            payload = json.loads(body)
            envelope = await accept(source_id, adapter.normalize(payload))
        except (ValueError, KeyError, TypeError, ValidationError) as e:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"invalid payload: {e}") from None
        return {"event_id": str(envelope.event_id), "status": "queued"}

    @app.get("/health")
    async def health() -> dict:
        return {
            "status": "ok",
            "server_reachable": forwarder.server_reachable,
            "outbox": await asyncio.to_thread(outbox.stats),
            "sources": sorted(sources),
        }

    return app
