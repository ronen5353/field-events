from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from field_events_contracts import EventEnvelope, IngestResult

from app.api.deps import ContainerDep, require_agent
from app.application import event_service

router = APIRouter(prefix="/api/ingest", tags=["ingest (agent only)"], dependencies=[Depends(require_agent)])


@router.post(
    "/events",
    response_model=IngestResult,
    status_code=status.HTTP_201_CREATED,
    responses={200: {"description": "Duplicate - already stored, nothing changed"}},
)
def ingest(envelope: EventEnvelope, response: Response, c: ContainerDep) -> IngestResult:
    """Receive one normalized event from the agent.

    Idempotent: re-sending the same event_id returns 200 + duplicate=true, so the agent can
    safely retry after a timeout without creating a second event.
    """
    result = event_service.ingest_event(c.uow_factory, c.hub, envelope)
    if result.duplicate:
        response.status_code = status.HTTP_200_OK
    return result
