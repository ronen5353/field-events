"""Event use cases. Each public function is one business transaction.

Pattern for every command: load -> let the domain decide -> stage notifications in the outbox -> commit.
The notifications are rows in the SAME transaction as the change (transactional outbox), so:
  * a rolled-back change notifies nobody;
  * a committed change is always notified, even if the process crashes right after the commit.
The unit of work wakes the notification hub after commit; delivery happens off the request path.
"""

from collections.abc import Callable
from uuid import UUID

from field_events_contracts import EventEnvelope, IngestResult

from app.application.errors import ConflictError, DuplicateError, NotFoundError
from app.application.notifications import Audience, Notification, PushContent
from app.application.ports import AssignmentRequest, EventRecord, Note, UnitOfWork
from app.domain.enums import TERMINAL_STATUSES, EventAction, EventStatus, Priority, Role
from app.domain.errors import InvalidTransitionError, PermissionDeniedError
from app.domain.models import Actor, FieldEvent
from app.domain.state_machine import allowed_actions

UowFactory = Callable[[], UnitOfWork]
ACTIVE_STATUSES = set(EventStatus) - TERMINAL_STATUSES


def event_summary(event: FieldEvent) -> dict:
    """Small payload pushed to clients; they re-fetch details through the API if needed."""
    return {
        "id": str(event.id),
        "title": event.title,
        "source_id": event.source_id,
        "location": event.location,
        "priority": event.priority.value,
        "status": event.status.value,
        "assigned_technician_id": event.assigned_technician_id,
    }


def _url(role: Role, event_id: UUID) -> str:
    return f"/{role.value}/events/{event_id}"


# ---------- commands ----------

def ingest_event(uow_factory: UowFactory, envelope: EventEnvelope) -> IngestResult:
    """Called by the agent. Idempotent: the envelope's event_id is the primary key."""
    with uow_factory() as uow:
        if uow.events.get(envelope.event_id) is not None:
            return IngestResult(event_id=envelope.event_id, duplicate=True)

        event = FieldEvent.create(
            id=envelope.event_id,
            title=envelope.title,
            source_id=envelope.source_id,
            description=envelope.description,
            location=envelope.location,
            priority=Priority(envelope.priority.value),
            now=envelope.received_at,
        )
        uow.events.add(
            event,
            external_id=envelope.external_id,
            occurred_at=envelope.occurred_at,
            received_at=envelope.received_at,
        )
        location = f" @ {event.location}" if event.location else ""
        uow.outbox.add(Notification(
            type="event.created",
            audience=Audience.dispatchers(),
            data=event_summary(event),
            push=PushContent(
                title=f"New event: {event.title}",
                body=f"{event.priority.value.upper()} | {event.source_id}{location}",
                url=_url(Role.DISPATCHER, event.id),
            ),
        ))
        # Technicians' "available events" list updates live; realtime only - not worth waking anyone.
        uow.outbox.add(Notification("event.pool_changed", Audience.technicians(), event_summary(event)))
        try:
            uow.commit()
        except DuplicateError:
            # Two deliveries of the same event raced past the get() above; the PK let exactly one win.
            # The loser's outbox rows were rolled back with it, so dispatchers are notified once.
            return IngestResult(event_id=envelope.event_id, duplicate=True)
    return IngestResult(event_id=event.id, duplicate=False)


def perform_action(
    uow_factory: UowFactory,
    *,
    event_id: UUID,
    actor: Actor,
    action: EventAction,
    technician_id: int | None = None,
    reason: str | None = None,
) -> EventRecord:
    with uow_factory() as uow:
        record = _get_visible(uow, event_id, actor)
        event = record.event
        previous_technician = event.assigned_technician_id

        if technician_id is not None:
            target = uow.users.get(technician_id)
            if target is None or target.role is not Role.TECHNICIAN or not target.is_active:
                raise NotFoundError(f"Technician {technician_id} not found")

        from_status = event.status
        event.apply(action, actor, technician_id=technician_id, reason=reason)
        uow.events.save(event)
        if from_status is EventStatus.NEW:
            # The event left the "free" pool: close open requests in the same transaction.
            # Assigning a requester approves their request; everyone else's is rejected.
            uow.assignment_requests.resolve_for_event(
                event_id, approved_technician=event.assigned_technician_id, decided_by=actor.user_id)
            uow.outbox.add(Notification("event.pool_changed", Audience.technicians(), event_summary(event)))
        for n in _notifications_for_action(event, action, actor, previous_technician, reason):
            uow.outbox.add(n)
        uow.commit()
        return uow.events.get(event_id)


def set_priority(uow_factory: UowFactory, *, event_id: UUID, actor: Actor, priority: Priority) -> EventRecord:
    with uow_factory() as uow:
        record = _get_visible(uow, event_id, actor)
        event = record.event
        event.set_priority(priority, actor)
        uow.events.save(event)
        uow.outbox.add(Notification("event.updated", Audience.dispatchers(), event_summary(event)))
        uow.outbox.add(Notification("event.updated", Audience.users(event.assigned_technician_id), event_summary(event)))
        uow.commit()
        return uow.events.get(event_id)


def add_note(uow_factory: UowFactory, *, event_id: UUID, actor: Actor, body: str) -> Note:
    with uow_factory() as uow:
        record = _get_visible(uow, event_id, actor)
        event = record.event
        if actor.role is Role.TECHNICIAN and event.assigned_technician_id != actor.user_id:
            raise PermissionDeniedError("Only the assigned technician can add notes")
        if event.status in TERMINAL_STATUSES:
            raise PermissionDeniedError("Cannot add notes to a closed or cancelled event")
        note = uow.events.add_note(event_id, actor.user_id, body)

        data = {"event": event_summary(event), "note": {"id": note.id, "author_id": note.author_id, "body": note.body}}
        if actor.role is Role.TECHNICIAN:
            uow.outbox.add(Notification(
                "event.note_added", Audience.dispatchers(), data,
                push=PushContent(f"Update on: {event.title}", body[:120], _url(Role.DISPATCHER, event.id)),
            ))
        else:
            uow.outbox.add(Notification(
                "event.note_added", Audience.users(event.assigned_technician_id), data,
                push=PushContent(f"Dispatcher note: {event.title}", body[:120], _url(Role.TECHNICIAN, event.id)),
            ))
            uow.outbox.add(Notification("event.note_added", Audience.dispatchers(), data))
        uow.commit()
        return note


def request_assignment(uow_factory: UowFactory, *, event_id: UUID, actor: Actor) -> AssignmentRequest:
    """A technician asks to take a free (NEW) event.

    The request does NOT change the event: assignment stays a dispatcher decision, made through the
    normal ASSIGN transition (which then resolves the requests - see perform_action). This keeps the
    state machine the only place where lifecycle changes happen.
    """
    if actor.role is not Role.TECHNICIAN:
        raise PermissionDeniedError("Only technicians can request an event")
    with uow_factory() as uow:
        record = _get_visible(uow, event_id, actor)
        event = record.event
        if event.status is not EventStatus.NEW:
            raise InvalidTransitionError("Only unassigned (new) events can be requested")
        if any(r.technician_id == actor.user_id for r in uow.assignment_requests.pending_for_event(event_id)):
            raise ConflictError("You already requested this event")
        request = uow.assignment_requests.add(event_id, actor.user_id)
        name = uow.users.display_names({actor.user_id}).get(actor.user_id, f"Technician #{actor.user_id}")
        uow.outbox.add(Notification(
            "event.assignment_requested", Audience.dispatchers(),
            {"event": event_summary(event), "technician_id": actor.user_id, "technician_name": name},
            push=PushContent(f"{name} asks to take: {event.title}", "Open the event to approve",
                             _url(Role.DISPATCHER, event.id)),
        ))
        uow.commit()
        return request


def list_assignment_requests(uow_factory: UowFactory, actor: Actor, event_id: UUID) -> list[AssignmentRequest]:
    if actor.role is not Role.DISPATCHER:
        raise PermissionDeniedError("Only dispatchers can review requests")
    with uow_factory() as uow:
        _get_visible(uow, event_id, actor)
        return uow.assignment_requests.pending_for_event(event_id)


def list_available(uow_factory: UowFactory, actor: Actor) -> list[EventRecord]:
    """Free events a technician may request (status NEW, nobody assigned)."""
    with uow_factory() as uow:
        return uow.events.find(statuses={EventStatus.NEW})


# ---------- queries ----------

def list_events(uow_factory: UowFactory, actor: Actor, *, include_closed: bool = False) -> list[EventRecord]:
    statuses = None if include_closed else ACTIVE_STATUSES
    # Ownership filter is applied in the QUERY, not after it: a technician's request never loads other events.
    technician_id = actor.user_id if actor.role is Role.TECHNICIAN else None
    with uow_factory() as uow:
        return uow.events.find(statuses=statuses, technician_id=technician_id)


def get_event(uow_factory: UowFactory, actor: Actor, event_id: UUID) -> EventRecord:
    with uow_factory() as uow:
        return _get_visible(uow, event_id, actor)


def list_notes(uow_factory: UowFactory, actor: Actor, event_id: UUID) -> list[Note]:
    with uow_factory() as uow:
        _get_visible(uow, event_id, actor)
        return uow.events.list_notes(event_id)


def display_names(uow_factory: UowFactory, user_ids: set[int | None]) -> dict[int, str]:
    """Names for ids already visible to the caller (authors, assignees) - not a user directory."""
    with uow_factory() as uow:
        return uow.users.display_names({u for u in user_ids if u is not None})


def actions_for(record: EventRecord, actor: Actor) -> list[EventAction]:
    if actor.role is Role.TECHNICIAN and record.event.assigned_technician_id != actor.user_id:
        return []
    return allowed_actions(record.event.status, actor.role)


# ---------- helpers ----------

def _get_visible(uow: UnitOfWork, event_id: UUID, actor: Actor) -> EventRecord:
    """Visibility rule: dispatchers see everything; a technician sees events assigned to them, plus free
    (NEW) events so they can read one before requesting it. Anything else is 404."""
    record = uow.events.get(event_id)
    if record is None:
        raise NotFoundError(f"Event {event_id} not found")
    if actor.role is Role.TECHNICIAN:
        own = record.event.assigned_technician_id == actor.user_id
        free = record.event.status is EventStatus.NEW
        if not (own or free):
            raise NotFoundError(f"Event {event_id} not found")
    return record


def _notifications_for_action(
    event: FieldEvent, action: EventAction, actor: Actor, previous_technician: int | None, reason: str | None
) -> list[Notification]:
    summary = event_summary(event)
    out = [Notification("event.updated", Audience.dispatchers(), summary)]  # keep every dispatcher screen in sync

    if action in (EventAction.ASSIGN, EventAction.TRANSFER):
        out.append(Notification(
            "event.assigned", Audience.users(event.assigned_technician_id), summary,
            push=PushContent(f"New assignment: {event.title}", f"Priority {event.priority.value}",
                             _url(Role.TECHNICIAN, event.id)),
        ))
        if action is EventAction.TRANSFER and previous_technician is not None:
            out.append(Notification(
                "event.unassigned", Audience.users(previous_technician), summary,
                push=PushContent(f"Reassigned: {event.title}", "This event was transferred to another technician",
                                 "/technician"),
            ))
    elif actor.role is Role.TECHNICIAN:
        out[0] = Notification(
            "event.updated", Audience.dispatchers(), summary,
            push=PushContent(f"{event.title}: {event.status.value.replace('_', ' ')}", reason or "Status updated by technician",
                             _url(Role.DISPATCHER, event.id)),
        )
    else:  # dispatcher closed / cancelled / reopened
        out.append(Notification(
            "event.updated", Audience.users(event.assigned_technician_id), summary,
            push=PushContent(f"{event.title}: {event.status.value.replace('_', ' ')}", reason or "Updated by dispatcher",
                             _url(Role.TECHNICIAN, event.id)),
        ))
    return out
