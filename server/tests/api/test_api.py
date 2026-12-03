"""API-level tests on in-memory SQLite: auth, role/ownership enforcement, idempotent ingest, and the
notification routing (online -> WebSocket, offline -> Web Push).

SQL Server-specific behaviour (NVARCHAR, DATETIME2, error codes) is covered by the manual E2E run in the README.
"""

import time
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.domain.enums import Role
from app.infrastructure.db.orm import Base, UserRow
from app.infrastructure.security import hash_password
from app.main import create_app

AGENT = {"Authorization": "Bearer agent-secret"}


class FakePush:
    def __init__(self):
        self.sent: list[tuple[str, dict]] = []

    def send(self, sub, payload) -> bool:
        self.sent.append((sub.endpoint, payload))
        return not sub.endpoint.endswith("/gone")  # simulate a 410 for one endpoint


@pytest.fixture
def push():
    return FakePush()


@pytest.fixture
def client(push):
    settings = Settings(_env_file=None, DATABASE_URL="sqlite://", jwt_secret="test-jwt-secret-" + "x" * 32,
                        agent_token="agent-secret")
    app = create_app(settings, push_sender=push)
    Base.metadata.create_all(app.state.engine)
    with app.state.container.uow_factory() as uow:
        s = uow._session
        for name, role in [("disp", Role.DISPATCHER), ("t1", Role.TECHNICIAN), ("t2", Role.TECHNICIAN)]:
            s.add(UserRow(username=name, display_name=name.upper(), role=role.value, password_hash=hash_password("pw")))
        s.commit()
    with TestClient(app) as c:
        c.app_ref = app
        yield c


def login(client, username) -> dict:
    r = client.post("/api/auth/login", data={"username": username, "password": "pw"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}", "_token": r.json()["access_token"],
            "_id": str(r.json()["user"]["id"])}


def hdr(auth: dict) -> dict:
    return {"Authorization": auth["Authorization"]}


def envelope(**over) -> dict:
    now = datetime.now(UTC).isoformat()
    return {"event_id": str(uuid4()), "source_id": "sensor-1", "title": "Leak", "occurred_at": now,
            "received_at": now, "priority": "high", **over}


def drain(client):
    """Wait for the notification hub's queue to be processed."""
    client.portal.call(client.app_ref.state.container.hub.drain)


# ---------- auth ----------

def test_login_wrong_password(client):
    assert client.post("/api/auth/login", data={"username": "disp", "password": "nope"}).status_code == 401
    assert client.post("/api/auth/login", data={"username": "ghost", "password": "pw"}).status_code == 401


def test_endpoints_require_token(client):
    assert client.get("/api/events").status_code == 401
    assert client.get("/api/events", headers={"Authorization": "Bearer garbage"}).status_code == 401


# ---------- ingest ----------

def test_ingest_requires_agent_token(client):
    disp = login(client, "disp")
    assert client.post("/api/ingest/events", json=envelope()).status_code == 401
    assert client.post("/api/ingest/events", json=envelope(), headers=hdr(disp)).status_code == 401  # user JWT is not enough


def test_ingest_is_idempotent(client):
    ev = envelope()
    first = client.post("/api/ingest/events", json=ev, headers=AGENT)
    second = client.post("/api/ingest/events", json=ev, headers=AGENT)
    assert (first.status_code, first.json()["duplicate"]) == (201, False)
    assert (second.status_code, second.json()["duplicate"]) == (200, True)
    disp = login(client, "disp")
    assert len(client.get("/api/events", headers=hdr(disp)).json()) == 1


def test_ingest_rejects_invalid_envelope(client):
    assert client.post("/api/ingest/events", json=envelope(title=""), headers=AGENT).status_code == 422
    assert client.post("/api/ingest/events", json=envelope(unknown_field=1), headers=AGENT).status_code == 422


# ---------- E2E notification flow ----------

def test_online_dispatcher_gets_event_over_websocket(client, push):
    disp = login(client, "disp")
    with client.websocket_connect("/ws", subprotocols=["bearer", disp["_token"]]) as ws:
        assert ws.receive_json()["type"] == "connected"
        ev = envelope(title="Pump failure", location="Site 4")
        assert client.post("/api/ingest/events", json=ev, headers=AGENT).status_code == 201
        msg = ws.receive_json()
    assert msg["type"] == "event.created"
    assert (msg["data"]["id"], msg["data"]["title"], msg["data"]["status"]) == (ev["event_id"], "Pump failure", "new")
    drain(client)
    assert push.sent == []  # online -> no OS notification


def test_offline_dispatcher_gets_web_push_with_deep_link(client, push):
    disp = login(client, "disp")
    for endpoint in ("https://push.example/ok", "https://push.example/gone"):
        r = client.post("/api/push/subscriptions", headers=hdr(disp),
                        json={"endpoint": endpoint, "keys": {"p256dh": "k", "auth": "a"}})
        assert r.status_code == 204

    ev = envelope(title="Power failure")
    client.post("/api/ingest/events", json=ev, headers=AGENT)
    drain(client)

    assert [e for e, _ in push.sent] == ["https://push.example/ok", "https://push.example/gone"]
    n = push.sent[0][1]["notification"]
    assert n["title"] == "New event: Power failure"
    assert n["data"]["onActionClick"]["default"]["url"] == f"/dispatcher/events/{ev['event_id']}"

    # the 410 subscription was removed: next push only goes to the live one
    push.sent.clear()
    client.post("/api/ingest/events", json=envelope(), headers=AGENT)
    drain(client)
    assert [e for e, _ in push.sent] == ["https://push.example/ok"]


def _outbox_rows(client):
    from sqlalchemy import select

    from app.infrastructure.db.orm import NotificationOutboxRow

    from types import SimpleNamespace

    with client.app_ref.state.container.uow_factory() as uow:
        rows = uow._session.scalars(select(NotificationOutboxRow).order_by(NotificationOutboxRow.id))
        return [SimpleNamespace(type=r.type, delivered_at=r.delivered_at) for r in rows]


def test_notifications_are_written_in_the_same_transaction_and_marked_delivered(client):
    client.post("/api/ingest/events", json=envelope(), headers=AGENT)
    drain(client)
    rows = _outbox_rows(client)
    assert [r.type for r in rows] == ["event.created", "event.pool_changed"]
    assert all(r.delivered_at is not None for r in rows)


def test_rejected_change_stages_no_notification(client):
    disp = login(client, "disp")
    ev = envelope()
    client.post("/api/ingest/events", json=ev, headers=AGENT)
    before = len(_outbox_rows(client))
    r = client.post(f"/api/events/{ev['event_id']}/actions", headers=hdr(disp), json={"action": "close"})
    assert r.status_code == 409
    assert len(_outbox_rows(client)) == before  # rolled back together with the (refused) change


def test_notification_committed_before_a_crash_is_delivered_later(client, push):
    """Simulates: change + outbox row committed, process died before delivering. On the next pass the
    hub finds the undelivered row and delivers it."""
    from app.application.notifications import Audience, Notification, PushContent

    disp = login(client, "disp")
    client.post("/api/push/subscriptions", headers=hdr(disp),
                json={"endpoint": "https://push.example/ok", "keys": {"p256dh": "k", "auth": "a"}})
    raw_uow = client.app_ref.state.container.hub._uow_factory  # no after_commit -> nobody is woken
    with raw_uow() as uow:
        uow.outbox.add(Notification("event.created", Audience.dispatchers(), {"id": "x"},
                                    push=PushContent("Recovered", "after crash", "/dispatcher")))
        uow.commit()
    assert _outbox_rows(client)[-1].delivered_at is None
    drain(client)
    assert push.sent[-1][1]["notification"]["title"] == "Recovered"
    assert _outbox_rows(client)[-1].delivered_at is not None


def test_websocket_rejects_missing_or_bad_token(client):
    from starlette.websockets import WebSocketDisconnect

    for protocols in ([], ["bearer", "garbage"]):
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/ws", subprotocols=protocols) as ws:
                ws.receive_json()


def test_technician_presence_is_tracked(client):
    disp, t1 = login(client, "disp"), login(client, "t1")
    techs = lambda: {t["username"]: t["online"] for t in client.get("/api/technicians", headers=hdr(disp)).json()}  # noqa: E731
    assert techs() == {"t1": False, "t2": False}
    with client.websocket_connect("/ws", subprotocols=["bearer", t1["_token"]]) as ws:
        ws.receive_json()
        assert techs() == {"t1": True, "t2": False}
    time.sleep(0.05)
    assert techs() == {"t1": False, "t2": False}


# ---------- authorization ----------

def _ingest_and_assign(client, disp, tech_id) -> str:
    ev = envelope()
    client.post("/api/ingest/events", json=ev, headers=AGENT)
    r = client.post(f"/api/events/{ev['event_id']}/actions", headers=hdr(disp),
                    json={"action": "assign", "technician_id": tech_id})
    assert r.status_code == 200, r.text
    drain(client)  # deliver the setup's notifications now, so they cannot reach sockets the test opens next
    return ev["event_id"]


def test_technician_sees_only_own_events(client):
    disp, t1, t2 = login(client, "disp"), login(client, "t1"), login(client, "t2")
    eid = _ingest_and_assign(client, disp, int(t1["_id"]))
    client.post("/api/ingest/events", json=envelope(), headers=AGENT)  # unassigned

    assert [e["id"] for e in client.get("/api/events", headers=hdr(t1)).json()] == [eid]
    assert client.get("/api/events", headers=hdr(t2)).json() == []
    assert client.get(f"/api/events/{eid}", headers=hdr(t2)).status_code == 404
    assert len(client.get("/api/events", headers=hdr(disp)).json()) == 2


def test_role_and_lifecycle_enforced_on_server(client):
    disp, t1 = login(client, "disp"), login(client, "t1")
    eid = _ingest_and_assign(client, disp, int(t1["_id"]))

    act = lambda who, body: client.post(f"/api/events/{eid}/actions", headers=hdr(who), json=body)  # noqa: E731
    assert act(t1, {"action": "cancel"}).status_code == 403          # technician may not cancel
    assert act(disp, {"action": "start"}).status_code == 403         # dispatcher may not start work
    assert act(disp, {"action": "close"}).status_code == 409         # illegal from 'assigned'
    assert act(t1, {"action": "start"}).json()["status"] == "in_progress"
    assert client.put(f"/api/events/{eid}/priority", headers=hdr(t1), json={"priority": "low"}).status_code == 403

    history = client.get(f"/api/events/{eid}/history", headers=hdr(disp)).json()
    assert [(h["action"], h["to_status"]) for h in history] == [
        ("create", "new"), ("assign", "assigned"), ("start", "in_progress")]
    assert history[-1]["changed_by"] == int(t1["_id"])
    assert (history[-1]["changed_by_name"], history[1]["technician_name"]) == ("T1", "T1")

    client.post(f"/api/events/{eid}/notes", headers=hdr(disp), json={"body": "Call me"})
    [note] = client.get(f"/api/events/{eid}/notes", headers=hdr(t1)).json()
    assert note["author_name"] == "DISP"  # technician sees the dispatcher's name, not an id


def test_assign_to_unknown_or_non_technician_is_404(client):
    disp = login(client, "disp")
    ev = envelope()
    client.post("/api/ingest/events", json=ev, headers=AGENT)
    for tid in (999, 1):  # 1 = the dispatcher
        r = client.post(f"/api/events/{ev['event_id']}/actions", headers=hdr(disp),
                        json={"action": "assign", "technician_id": tid})
        assert r.status_code == 404


def test_transfer_notifies_both_technicians(client):
    disp, t1, t2 = login(client, "disp"), login(client, "t1"), login(client, "t2")
    eid = _ingest_and_assign(client, disp, int(t1["_id"]))
    with client.websocket_connect("/ws", subprotocols=["bearer", t1["_token"]]) as ws1, \
         client.websocket_connect("/ws", subprotocols=["bearer", t2["_token"]]) as ws2:
        ws1.receive_json(), ws2.receive_json()
        r = client.post(f"/api/events/{eid}/actions", headers=hdr(disp),
                        json={"action": "transfer", "technician_id": int(t2["_id"])})
        assert r.status_code == 200
        assert ws1.receive_json()["type"] == "event.unassigned"
        assert ws2.receive_json()["type"] == "event.assigned"


def test_technician_note_notifies_dispatcher(client):
    disp, t1 = login(client, "disp"), login(client, "t1")
    eid = _ingest_and_assign(client, disp, int(t1["_id"]))
    with client.websocket_connect("/ws", subprotocols=["bearer", disp["_token"]]) as ws:
        ws.receive_json()
        assert client.post(f"/api/events/{eid}/notes", headers=hdr(t1), json={"body": "On site"}).status_code == 201
        msg = ws.receive_json()
    assert msg["type"] == "event.note_added"
    assert msg["data"]["note"]["body"] == "On site"


def test_technician_requests_free_event_and_dispatcher_approves(client):
    disp, t1, t2 = login(client, "disp"), login(client, "t1"), login(client, "t2")
    ev = envelope(title="Free job")
    client.post("/api/ingest/events", json=ev, headers=AGENT)
    eid = ev["event_id"]
    url = f"/api/events/{eid}/assignment-requests"

    # technicians can browse free events and open one, but not act on it or add notes
    assert [e["id"] for e in client.get("/api/events/available", headers=hdr(t1)).json()] == [eid]
    assert client.get(f"/api/events/{eid}", headers=hdr(t1)).json()["allowed_actions"] == []
    assert client.post(f"/api/events/{eid}/notes", headers=hdr(t1), json={"body": "x"}).status_code == 403

    with client.websocket_connect("/ws", subprotocols=["bearer", disp["_token"]]) as ws:
        ws.receive_json()
        r = client.post(url, headers=hdr(t1))
        assert r.status_code == 201 and r.json()["status"] == "pending"
        msg = ws.receive_json()
    assert msg["type"] == "event.assignment_requested"
    assert (msg["data"]["technician_name"], msg["data"]["event"]["id"]) == ("T1", eid)

    assert client.post(url, headers=hdr(t1)).status_code == 409        # already requested
    assert client.post(url, headers=hdr(t2)).status_code == 201
    assert client.post(url, headers=hdr(disp)).status_code == 403      # dispatchers don't request
    assert client.get(url, headers=hdr(t1)).status_code == 403         # technicians don't review
    assert [r["technician_name"] for r in client.get(url, headers=hdr(disp)).json()] == ["T1", "T2"]

    # approval = the normal ASSIGN transition; it closes all pending requests in the same transaction
    r = client.post(f"/api/events/{eid}/actions", headers=hdr(disp),
                    json={"action": "assign", "technician_id": int(t1["_id"])})
    assert r.json()["status"] == "assigned"
    assert client.get(url, headers=hdr(disp)).json() == []
    assert client.get("/api/events/available", headers=hdr(t2)).json() == []
    assert client.post(url, headers=hdr(t2)).status_code == 404        # no longer free -> not visible to t2
