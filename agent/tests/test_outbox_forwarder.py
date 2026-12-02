"""The agent's core promise: an accepted event is never lost, and is delivered once the server is back."""

import asyncio
import time
from datetime import UTC, datetime

import httpx
import pytest

from agent.forwarder import Forwarder
from agent.main import build_envelope
from agent.outbox import SqliteOutbox
from agent.sources.base import NormalizedEvent


def make_forwarder(outbox, handler) -> Forwarder:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return Forwarder(outbox, client, server_url="http://server.test", token="t", retry_base=0.01,
                     retry_max=0.05, idle_poll=0.05, sent_retention_seconds=60)


def envelope(ext: str = "e-1"):
    return build_envelope("sensor-1", NormalizedEvent(title="Pump", external_id=ext))


@pytest.fixture
def outbox(tmp_path) -> SqliteOutbox:
    return SqliteOutbox(str(tmp_path / "o.sqlite3"))


def test_enqueue_is_idempotent(outbox):
    assert outbox.enqueue(envelope()) is True
    assert outbox.enqueue(envelope()) is False  # same source + external_id -> same event_id
    assert outbox.stats()["pending"] == 1


def test_outbox_survives_restart(tmp_path):
    path = str(tmp_path / "o.sqlite3")
    SqliteOutbox(path).enqueue(envelope())
    reopened = SqliteOutbox(path)  # simulates an agent process restart
    assert [i.envelope.title for i in reopened.due()] == ["Pump"]


def test_delivers_and_sends_agent_token(outbox):
    seen = []

    def handler(req: httpx.Request):
        seen.append(req)
        return httpx.Response(201, json={})

    outbox.enqueue(envelope())
    fw = make_forwarder(outbox, handler)
    assert asyncio.run(fw.drain_once()) == 1
    assert outbox.stats() == {"pending": 0, "sent": 1, "dead": 0}
    assert seen[0].url.path == "/api/ingest/events"
    assert seen[0].headers["authorization"] == "Bearer t"


def test_server_down_keeps_event_then_delivers_when_back(outbox):
    server_up = False

    def handler(req):
        if not server_up:
            raise httpx.ConnectError("connection refused")
        return httpx.Response(201, json={})

    outbox.enqueue(envelope())
    fw = make_forwarder(outbox, handler)
    assert asyncio.run(fw.drain_once()) == 0
    assert fw.server_reachable is False
    assert outbox.stats()["pending"] == 1  # still safely stored

    server_up = True
    time.sleep(0.06)  # let the backoff expire
    assert asyncio.run(fw.drain_once()) == 1
    assert outbox.stats() == {"pending": 0, "sent": 1, "dead": 0}


def test_outage_stops_the_batch_instead_of_hammering(outbox):
    calls = 0

    def handler(req):
        nonlocal calls
        calls += 1
        raise httpx.ConnectError("down")

    for i in range(10):
        outbox.enqueue(envelope(f"e-{i}"))
    asyncio.run(make_forwarder(outbox, handler).drain_once())
    assert calls == 1


@pytest.mark.parametrize("status", [500, 503, 429, 401])
def test_transient_errors_are_retried_with_backoff(outbox, status):
    outbox.enqueue(envelope())
    fw = make_forwarder(outbox, lambda req: httpx.Response(status))
    fw._retry_base, fw._retry_max = 10.0, 60.0  # backoff 5-10s for the first retry
    asyncio.run(fw.drain_once())
    assert outbox.stats()["pending"] == 1
    assert outbox.due(now=time.time()) == []          # not due again immediately
    assert outbox.due(now=time.time() + 11)[0].attempts == 1


def test_invalid_event_goes_to_dead_letter(outbox):
    outbox.enqueue(envelope())
    fw = make_forwarder(outbox, lambda req: httpx.Response(422, json={"detail": "bad"}))
    asyncio.run(fw.drain_once())
    assert outbox.stats() == {"pending": 0, "sent": 0, "dead": 1}


def test_server_duplicate_counts_as_delivered(outbox):
    outbox.enqueue(envelope())
    fw = make_forwarder(outbox, lambda req: httpx.Response(200, json={"duplicate": True}))
    assert asyncio.run(fw.drain_once()) == 1


def test_backoff_grows_and_is_capped(outbox):
    fw = make_forwarder(outbox, lambda r: httpx.Response(201))
    fw._retry_base, fw._retry_max = 1.0, 30.0
    assert 0.5 <= fw.backoff(0) <= 1.0
    assert 4.0 <= fw.backoff(3) <= 8.0
    assert fw.backoff(20) <= 30.0


def test_naive_source_timestamp_is_treated_as_utc():
    env = build_envelope("s", NormalizedEvent(title="x", occurred_at=datetime(2026, 1, 1, 8, 0)))
    assert env.occurred_at == datetime(2026, 1, 1, 8, 0, tzinfo=UTC)
