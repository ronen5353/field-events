from uuid import UUID

from fastapi import APIRouter, HTTPException, status

from app.api.deps import ActorDep, ContainerDep, DispatcherDep, TechnicianDep
from app.api.schemas import ActionIn, EventOut, HistoryOut, NoteIn, NoteOut, PriorityIn
from app.application import event_service as svc

router = APIRouter(prefix="/api/events", tags=["events"])


@router.get("", response_model=list[EventOut])
def list_events(actor: ActorDep, c: ContainerDep, include_closed: bool = False) -> list[EventOut]:
    """Dispatcher: all events. Technician: only events assigned to them (filtered in the DB query)."""
    records = svc.list_events(c.uow_factory, actor, include_closed=include_closed)
    return [EventOut.from_record(r, svc.actions_for(r, actor)) for r in records]


@router.get("/{event_id}", response_model=EventOut)
def get_event(event_id: UUID, actor: ActorDep, c: ContainerDep) -> EventOut:
    r = svc.get_event(c.uow_factory, actor, event_id)
    return EventOut.from_record(r, svc.actions_for(r, actor))


@router.get("/{event_id}/history", response_model=list[HistoryOut])
def get_history(event_id: UUID, actor: ActorDep, c: ContainerDep) -> list[HistoryOut]:
    r = svc.get_event(c.uow_factory, actor, event_id)
    return [HistoryOut(**{f: getattr(h, f) for f in HistoryOut.model_fields}) for h in r.event.history]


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
    return [NoteOut.from_note(n) for n in svc.list_notes(c.uow_factory, actor, event_id)]


@router.post("/{event_id}/notes", response_model=NoteOut, status_code=status.HTTP_201_CREATED)
def add_note(event_id: UUID, body: NoteIn, actor: ActorDep, c: ContainerDep) -> NoteOut:
    """Technician -> dispatcher update (or dispatcher -> technician). Notifies the other side."""
    return NoteOut.from_note(svc.add_note(c.uow_factory, c.hub, event_id=event_id, actor=actor, body=body.body))


@router.post("/{event_id}/assignment-requests", status_code=status.HTTP_202_ACCEPTED)
def request_assignment(event_id: UUID, actor: TechnicianDep, c: ContainerDep) -> None:
    """SKELETON: technician asks to take a free (NEW) event. Returns 501 until implemented."""
    try:
        svc.request_assignment(c.uow_factory, c.hub, event_id=event_id, actor=actor)
    except NotImplementedError as e:
        raise HTTPException(status.HTTP_501_NOT_IMPLEMENTED, str(e)) from None
