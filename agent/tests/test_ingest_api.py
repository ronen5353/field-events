import json
import time

import pytest
from fastapi.testclient import TestClient

from agent.main import create_app
from agent.security import sign
from tests.conftest import SECRET


@pytest.fixture
def client(settings):
    app = create_app(settings, start_background=False)
    with TestClient(app) as c:
        c.outbox = app.state.outbox
        yield c


def post(client, source_id: str, payload: dict, secret: str = SECRET):
    body = json.dumps(payload).encode()
    ts = int(time.time())
    return client.post(f"/ingest/{source_id}", content=body,
                       headers={"X-Timestamp": str(ts), "X-Signature": sign(secret, ts, body)})


def test_signed_event_is_accepted_and_queued(client):
    r = post(client, "sensor-1", {"title": "Leak", "external_id": "a1", "priority": "high"})
    assert r.status_code == 202
    [item] = client.outbox.due()
    assert (item.envelope.title, item.envelope.priority, item.envelope.source_id) == ("Leak", "high", "sensor-1")


def test_same_external_id_gives_same_event_id(client):
    a = post(client, "sensor-1", {"title": "Leak", "external_id": "a1"}).json()["event_id"]
    b = post(client, "sensor-1", {"title": "Leak", "external_id": "a1"}).json()["event_id"]
    assert a == b
    assert client.outbox.stats()["pending"] == 1


@pytest.mark.parametrize("source_id", ["sensor-1", "no-such-source", "off-1"])
def test_bad_signature_unknown_or_disabled_source_get_identical_401(client, source_id):
    r = post(client, source_id, {"title": "x"}, secret="wrong" if source_id == "sensor-1" else SECRET)
    assert r.status_code == 401
    assert r.json()["detail"] == "unknown source or invalid signature"
    assert client.outbox.stats()["pending"] == 0


def test_unsigned_request_rejected(client):
    assert client.post("/ingest/sensor-1", json={"title": "x"}).status_code == 401


@pytest.mark.parametrize("payload", [{"description": "no title"}, {"title": "x", "priority": "urgent"}, {"title": ""}])
def test_invalid_payload_is_422(client, payload):
    assert post(client, "sensor-1", payload).status_code == 422


def test_scada_format_is_mapped(client):
    r = post(client, "scada-1", {"alarmId": 77, "tag": "PUMP_7", "message": "Low pressure", "site": "North", "severity": 1})
    assert r.status_code == 202
    [item] = client.outbox.due()
    assert item.envelope.title == "PUMP_7: Low pressure"
    assert item.envelope.priority == "critical"
    assert item.envelope.external_id == "77"


def test_oversized_body_rejected(client):
    assert post(client, "sensor-1", {"title": "x", "description": "a" * 70_000}).status_code == 413
