"""Unit tests for the event lifecycle.

The table-level tests check the rule set itself (all 7 statuses x 10 actions pairs);
the aggregate-level tests check that FieldEvent.apply enforces ownership, arguments, history
and atomicity on top of the table.
"""

from datetime import UTC, datetime
from itertools import product
from uuid import uuid4

import pytest

from app.domain.enums import TERMINAL_STATUSES, EventAction, EventStatus, Priority, Role
from app.domain.errors import InvalidTransitionError, PermissionDeniedError, ValidationError
from app.domain.models import Actor, FieldEvent
from app.domain.state_machine import TRANSITIONS, allowed_actions, resolve_transition

S, A = EventStatus, EventAction

DISPATCHER = Actor(user_id=1, role=Role.DISPATCHER)
TECH_A = Actor(user_id=10, role=Role.TECHNICIAN)
TECH_B = Actor(user_id=20, role=Role.TECHNICIAN)
T0 = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)

# The expected rules, written out independently of the implementation table on purpose:
# if someone edits TRANSITIONS by mistake, this test fails.
EXPECTED: dict[tuple[EventStatus, EventAction], tuple[EventStatus, Role]] = {
    (S.NEW, A.ASSIGN): (S.ASSIGNED, Role.DISPATCHER),
    (S.NEW, A.CANCEL): (S.CANCELLED, Role.DISPATCHER),
    (S.ASSIGNED, A.START): (S.IN_PROGRESS, Role.TECHNICIAN),
    (S.ASSIGNED, A.TRANSFER): (S.ASSIGNED, Role.DISPATCHER),
    (S.ASSIGNED, A.CANCEL): (S.CANCELLED, Role.DISPATCHER),
    (S.IN_PROGRESS, A.REQUEST_INFO): (S.WAITING_FOR_INFO, Role.TECHNICIAN),
    (S.IN_PROGRESS, A.RESOLVE): (S.RESOLVED, Role.TECHNICIAN),
    (S.IN_PROGRESS, A.TRANSFER): (S.ASSIGNED, Role.DISPATCHER),
    (S.IN_PROGRESS, A.CANCEL): (S.CANCELLED, Role.DISPATCHER),
    (S.WAITING_FOR_INFO, A.RESUME): (S.IN_PROGRESS, Role.TECHNICIAN),
    (S.WAITING_FOR_INFO, A.TRANSFER): (S.ASSIGNED, Role.DISPATCHER),
    (S.WAITING_FOR_INFO, A.CANCEL): (S.CANCELLED, Role.DISPATCHER),
    (S.RESOLVED, A.CLOSE): (S.CLOSED, Role.DISPATCHER),
    (S.RESOLVED, A.REOPEN): (S.IN_PROGRESS, Role.DISPATCHER),
}

ALL_PAIRS = list(product(EventStatus, EventAction))
ILLEGAL_PAIRS = [pair for pair in ALL_PAIRS if pair not in EXPECTED]


def _other_role(role: Role) -> Role:
    return Role.TECHNICIAN if role is Role.DISPATCHER else Role.DISPATCHER


# ---------- transition table ----------

def test_table_matches_expected_rules_exactly():
    actual = {k: (t.to, *t.roles) for k, t in TRANSITIONS.items()}
    assert actual == {k: (to, role) for k, (to, role) in EXPECTED.items()}


@pytest.mark.parametrize(("status", "action"), list(EXPECTED))
def test_legal_transition_reaches_expected_status(status, action):
    to, role = EXPECTED[(status, action)]
    assert resolve_transition(status, action, role) is to


@pytest.mark.parametrize(("status", "action"), list(EXPECTED))
def test_legal_transition_rejects_wrong_role(status, action):
    _, role = EXPECTED[(status, action)]
    with pytest.raises(PermissionDeniedError):
        resolve_transition(status, action, _other_role(role))


@pytest.mark.parametrize(("status", "action"), ILLEGAL_PAIRS)
@pytest.mark.parametrize("role", list(Role))
def test_illegal_transition_rejected_for_every_role(status, action, role):
    with pytest.raises(InvalidTransitionError):
        resolve_transition(status, action, role)


@pytest.mark.parametrize("status", sorted(TERMINAL_STATUSES))
@pytest.mark.parametrize("role", list(Role))
def test_terminal_statuses_have_no_way_out(status, role):
    assert allowed_actions(status, role) == []


@pytest.mark.parametrize("role", list(Role))
def test_create_is_never_a_legal_action(role):
    for status in EventStatus:
        with pytest.raises(InvalidTransitionError):
            resolve_transition(status, A.CREATE, role)


def test_allowed_actions_per_role():
    assert set(allowed_actions(S.IN_PROGRESS, Role.TECHNICIAN)) == {A.REQUEST_INFO, A.RESOLVE}
    assert set(allowed_actions(S.IN_PROGRESS, Role.DISPATCHER)) == {A.TRANSFER, A.CANCEL}


# ---------- FieldEvent aggregate ----------

def _new_event() -> FieldEvent:
    return FieldEvent.create(id=uuid4(), title="Pump pressure drop", source_id="sensor-7", now=T0)


def _assigned_to(tech: Actor) -> FieldEvent:
    event = _new_event()
    event.apply(A.ASSIGN, DISPATCHER, technician_id=tech.user_id, now=T0)
    return event


def test_create_starts_in_new_with_system_history_entry():
    event = _new_event()
    assert event.status is S.NEW
    assert event.assigned_technician_id is None
    [entry] = event.history
    assert (entry.action, entry.from_status, entry.to_status, entry.changed_by) == (A.CREATE, None, S.NEW, None)
    assert entry.changed_at == T0


def test_create_requires_title():
    with pytest.raises(ValidationError):
        FieldEvent.create(id=uuid4(), title="  ", source_id="sensor-7")


def test_full_happy_path_records_every_step():
    event = _new_event()
    event.apply(A.ASSIGN, DISPATCHER, technician_id=TECH_A.user_id)
    event.apply(A.START, TECH_A)
    event.apply(A.REQUEST_INFO, TECH_A, reason="Need valve model")
    event.apply(A.RESUME, TECH_A)
    event.apply(A.RESOLVE, TECH_A)
    event.apply(A.CLOSE, DISPATCHER)

    assert event.status is S.CLOSED
    assert [h.to_status for h in event.history] == [
        S.NEW, S.ASSIGNED, S.IN_PROGRESS, S.WAITING_FOR_INFO, S.IN_PROGRESS, S.RESOLVED, S.CLOSED,
    ]
    # every entry after creation is chained: from_status == previous to_status
    for prev, cur in zip(event.history, event.history[1:]):
        assert cur.from_status is prev.to_status


def test_history_entry_records_actor_time_and_reason():
    event = _assigned_to(TECH_A)
    when = datetime(2026, 12, 1, 9, 30, tzinfo=UTC)
    change = event.apply(A.START, TECH_A, reason="On site", now=when)
    assert change is event.history[-1]
    assert (change.changed_by, change.changed_at, change.reason) == (TECH_A.user_id, when, "On site")


def test_assign_requires_technician():
    with pytest.raises(ValidationError):
        _new_event().apply(A.ASSIGN, DISPATCHER)


def test_non_assignment_action_rejects_technician_argument():
    event = _assigned_to(TECH_A)
    with pytest.raises(ValidationError):
        event.apply(A.CANCEL, DISPATCHER, technician_id=TECH_B.user_id)


def test_only_assigned_technician_can_act():
    event = _assigned_to(TECH_A)
    with pytest.raises(PermissionDeniedError):
        event.apply(A.START, TECH_B)


@pytest.mark.parametrize("prepare", [
    lambda e: None,                                                   # from ASSIGNED
    lambda e: e.apply(A.START, TECH_A),                               # from IN_PROGRESS
    lambda e: (e.apply(A.START, TECH_A), e.apply(A.REQUEST_INFO, TECH_A)),  # from WAITING_FOR_INFO
])
def test_transfer_moves_ownership_and_resets_to_assigned(prepare):
    event = _assigned_to(TECH_A)
    prepare(event)
    change = event.apply(A.TRANSFER, DISPATCHER, technician_id=TECH_B.user_id)

    assert event.status is S.ASSIGNED
    assert event.assigned_technician_id == TECH_B.user_id
    assert change.technician_id == TECH_B.user_id
    # the new owner can act, the previous owner no longer can
    with pytest.raises(PermissionDeniedError):
        event.apply(A.START, TECH_A)
    event.apply(A.START, TECH_B)


def test_transfer_to_same_technician_rejected():
    event = _assigned_to(TECH_A)
    with pytest.raises(ValidationError):
        event.apply(A.TRANSFER, DISPATCHER, technician_id=TECH_A.user_id)


def test_reopen_returns_to_same_technician():
    event = _assigned_to(TECH_A)
    event.apply(A.START, TECH_A)
    event.apply(A.RESOLVE, TECH_A)
    event.apply(A.REOPEN, DISPATCHER, reason="Still leaking")
    assert event.status is S.IN_PROGRESS
    assert event.assigned_technician_id == TECH_A.user_id


@pytest.mark.parametrize(("action", "actor", "kwargs", "error"), [
    (A.CLOSE, DISPATCHER, {}, InvalidTransitionError),                 # illegal from ASSIGNED
    (A.START, TECH_B, {}, PermissionDeniedError),                      # not the owner
    (A.ASSIGN, TECH_A, {"technician_id": 10}, InvalidTransitionError), # ASSIGN illegal from ASSIGNED
    (A.TRANSFER, DISPATCHER, {"technician_id": 10}, ValidationError),  # same technician
])
def test_failed_action_leaves_event_untouched(action, actor, kwargs, error):
    event = _assigned_to(TECH_A)
    before = (event.status, event.assigned_technician_id, list(event.history))
    with pytest.raises(error):
        event.apply(action, actor, **kwargs)
    assert (event.status, event.assigned_technician_id, event.history) == before


def test_only_dispatcher_sets_priority():
    event = _assigned_to(TECH_A)
    with pytest.raises(PermissionDeniedError):
        event.set_priority(Priority.HIGH, TECH_A)
    event.set_priority(Priority.CRITICAL, DISPATCHER)
    assert event.priority is Priority.CRITICAL
