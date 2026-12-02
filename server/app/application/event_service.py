"""Event use cases. Each public function is one business transaction.

Pattern for every command: load -> let the domain decide -> commit -> publish notifications.
Notifications are published only AFTER commit, so nobody is told about a change that was rolled back.
(Trade-off: a crash between commit and publish loses that notification - see ARCHITECTURE.md, "outbox".)
"""

from collections.abc import Callable
from uuid import UUID

from field_events_contracts import EventEnvelope, IngestResult

from app.application.errors import DuplicateError, NotFoundError
from app.application.notifications import Audience, Notification, PushContent
from app.application.ports import EventRecord, Note, NotificationPublisher, UnitOfWork
from app.domain.enums import TERMINAL_STATUSES, EventAction, EventStatus, Priority, Role
from app.domain.errors import PermissionDeniedError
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

def ingest_event(uow_factory: UowFactory, publisher: NotificationPublisher, envelope: EventEnvelope) -> IngestResult:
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
        try:
            uow.commit()
        except DuplicateError:
            # Two deliveries of the same event raced past the get() above; the PK let exactly one win.
            return IngestResult(event_id=envelope.event_id, duplicate=True)

    location = f" @ {event.location}" if event.location else ""
    publisher.publish(Notification(
        type="event.created",
        audience=Audience.dispatchers(),
        data=event_summary(event),
        push=PushContent(
            title=f"New event: {event.title}",
            body=f"{event.priority.value.upper()} | {event.source_id}{location}",
            url=_url(Role.DISPATCHER, event.id),
        ),
    ))
    return IngestResult(event_id=event.id, duplicate=False)


def perform_action(
    uow_factory: UowFactory,
    publisher: NotificationPublisher,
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

        event.apply(action, actor, technician_id=technician_id, reason=reason)
        uow.events.save(event)
        uow.commit()
        updated = uow.events.get(event_id)

    for n in _notifications_for_action(event, action, actor, previous_technician, reason):
        publisher.publish(n)
    return updated


def set_priority(uow_factory: UowFactory, publisher: NotificationPublisher, *, event_id: UUID, actor: Actor, priority: Priority) -> EventRecord:
    with uow_factory() as uow:
        record = _get_visible(uow, event_id, actor)
        record.event.set_priority(priority, actor)
        uow.events.save(record.event)
        uow.commit()
        updated = uow.events.get(event_id)

    publisher.publish(Notification("event.updated", Audience.dispatchers(), event_summary(updated.event)))
    publisher.publish(Notification("event.updated", Audience.users(updated.event.assigned_technician_id), event_summary(updated.event)))
    return updated


def add_note(uow_factory: UowFactory, publisher: NotificationPublisher, *, event_id: UUID, actor: Actor, body: str) -> Note:
    with uow_factory() as uow:
        record = _get_visible(uow, event_id, actor)
        if record.event.status in TERMINAL_STATUSES:
            raise PermissionDeniedError("Cannot add notes to a closed or cancelled event")
        note = uow.events.add_note(event_id, actor.user_id, body)
        uow.commit()

    event = record.event
    data = {"event": event_summary(event), "note": {"id": note.id, "author_id": note.author_id, "body": note.body}}
    if actor.role is Role.TECHNICIAN:
        publisher.publish(Notification(
            "event.note_added", Audience.dispatchers(), data,
            push=PushContent(f"Update on: {event.title}", body[:120], _url(Role.DISPATCHER, event.id)),
        ))
    else:
        publisher.publish(Notification(
            "event.note_added", Audience.users(event.assigned_technician_id), data,
            push=PushContent(f"Dispatcher note: {event.title}", body[:120], _url(Role.TECHNICIAN, event.id)),
        ))
        publisher.publish(Notification("event.note_added", Audience.dispatchers(), data))
    return note


def request_assignment(uow_factory: UowFactory, publisher: NotificationPublisher, *, event_id: UUID, actor: Actor) -> None:
    """SKELETON. A technician asks to take an unassigned (NEW) event; a dispatcher approves via ASSIGN.

    Planned implementation:
      1. load event, require status NEW and actor.role TECHNICIAN
      2. insert into assignment_requests (event_id, technician_id, status='pending') - unique per pair
      3. commit, then publish "event.assignment_requested" to dispatchers WITH push
      4. dispatcher approval = perform_action(ASSIGN, technician_id=...) + mark request 'approved'
    """
    raise NotImplementedError("Assignment requests are part of the skeleton - see docstring")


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
    record = uow.events.get(event_id)
    if record is None:
        raise NotFoundError(f"Event {event_id} not found")
    if actor.role is Role.TECHNICIAN and record.event.assigned_technician_id != actor.user_id:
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
