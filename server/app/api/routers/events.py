from uuid import UUID

from fastapi import APIRouter, status

from app.api.deps import ActorDep, ContainerDep, DispatcherDep, TechnicianDep
from app.api.schemas import ActionIn, AssignmentRequestOut, EventOut, HistoryOut, NoteIn, NoteOut, PriorityIn
from app.application import event_service as svc

router = APIRouter(prefix="/api/events", tags=["events"])


@router.get("", response_model=list[EventOut])
def list_events(actor: ActorDep, c: ContainerDep, include_closed: bool = False) -> list[EventOut]:
    """Dispatcher: all events. Technician: only events assigned to them (filtered in the DB query)."""
    records = svc.list_events(c.uow_factory, actor, include_closed=include_closed)
    return [EventOut.from_record(r, svc.actions_for(r, actor)) for r in records]


@router.get("/available", response_model=list[EventOut])
def list_available(actor: TechnicianDep, c: ContainerDep) -> list[EventOut]:
    """Free (unassigned) events a technician may request. Declared before /{event_id} so it matches first."""
    return [EventOut.from_record(r, []) for r in svc.list_available(c.uow_factory, actor)]


@router.get("/{event_id}", response_model=EventOut)
def get_event(event_id: UUID, actor: ActorDep, c: ContainerDep) -> EventOut:
    r = svc.get_event(c.uow_factory, actor, event_id)
    return EventOut.from_record(r, svc.actions_for(r, actor))


@router.get("/{event_id}/history", response_model=list[HistoryOut])
def get_history(event_id: UUID, actor: ActorDep, c: ContainerDep) -> list[HistoryOut]:
    r = svc.get_event(c.uow_factory, actor, event_id)
    names = svc.display_names(c.uow_factory, {h.changed_by for h in r.event.history} |
                              {h.technician_id for h in r.event.history})
    return [
        HistoryOut(action=h.action, from_status=h.from_status, to_status=h.to_status, changed_by=h.changed_by,
                   changed_by_name=names.get(h.changed_by), changed_at=h.changed_at, technician_id=h.technician_id,
                   technician_name=names.get(h.technician_id), reason=h.reason)
        for h in r.event.history
    ]


@router.post("/{event_id}/actions", response_model=EventOut)
def perform_action(event_id: UUID, body: ActionIn, actor: ActorDep, c: ContainerDep) -> EventOut:
    """Lifecycle change (assign, transfer, start, resolve, close, cancel...).

    Role and ownership are checked by the domain state machine: 403 if not permitted,
    409 if the action is illegal from the current status.
    """
    r = svc.perform_action(c.uow_factory, c.hub, event_id=event_id, actor=actor, action=body.action,
                           technician_id=body.technician_id, reason=body.reason)
    return EventOut.from_record(r, svc.actions_for(r, actor))


@router.put("/{event_id}/priority", response_model=EventOut)
def set_priority(event_id: UUID, body: PriorityIn, actor: DispatcherDep, c: ContainerDep) -> EventOut:
    r = svc.set_priority(c.uow_factory, c.hub, event_id=event_id, actor=actor, priority=body.priority)
    return EventOut.from_record(r, svc.actions_for(r, actor))


@router.get("/{event_id}/notes", response_model=list[NoteOut])
def list_notes(event_id: UUID, actor: ActorDep, c: ContainerDep) -> list[NoteOut]:
    notes = svc.list_notes(c.uow_factory, actor, event_id)
    names = svc.display_names(c.uow_factory, {n.author_id for n in notes})
    return [NoteOut.from_note(n, names) for n in notes]


@router.post("/{event_id}/notes", response_model=NoteOut, status_code=status.HTTP_201_CREATED)
def add_note(event_id: UUID, body: NoteIn, actor: ActorDep, c: ContainerDep) -> NoteOut:
    """Technician -> dispatcher update (or dispatcher -> technician). Notifies the other side."""
    note = svc.add_note(c.uow_factory, c.hub, event_id=event_id, actor=actor, body=body.body)
    return NoteOut.from_note(note, svc.display_names(c.uow_factory, {note.author_id}))


@router.post("/{event_id}/assignment-requests", response_model=AssignmentRequestOut,
             status_code=status.HTTP_201_CREATED)
def request_assignment(event_id: UUID, actor: TechnicianDep, c: ContainerDep) -> AssignmentRequestOut:
    """Technician asks to take a free (NEW) event. Dispatchers are notified; approval = assign."""
    r = svc.request_assignment(c.uow_factory, c.hub, event_id=event_id, actor=actor)
    return AssignmentRequestOut.from_request(r, svc.display_names(c.uow_factory, {r.technician_id}))


@router.get("/{event_id}/assignment-requests", response_model=list[AssignmentRequestOut])
def list_assignment_requests(event_id: UUID, actor: DispatcherDep, c: ContainerDep) -> list[AssignmentRequestOut]:
    """Pending requests for an event (dispatcher)."""
    requests = svc.list_assignment_requests(c.uow_factory, actor, event_id)
    names = svc.display_names(c.uow_factory, {r.technician_id for r in requests})
    return [AssignmentRequestOut.from_request(r, names) for r in requests]
