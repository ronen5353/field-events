from collections import Counter

from fastapi import APIRouter
from starlette.concurrency import run_in_threadpool

from app.api.deps import ContainerDep, DispatcherDep
from app.api.schemas import TechnicianOut
from app.application.event_service import ACTIVE_STATUSES
from app.domain.enums import Role

router = APIRouter(prefix="/api/technicians", tags=["technicians"])


def _load(c):
    with c.uow_factory() as uow:
        techs = uow.users.list_by_role(Role.TECHNICIAN)
        counts = Counter(r.event.assigned_technician_id for r in uow.events.find(statuses=ACTIVE_STATUSES))
    return techs, counts


@router.get("", response_model=list[TechnicianOut])
async def list_technicians(_: DispatcherDep, c: ContainerDep) -> list[TechnicianOut]:
    """Dispatcher dashboard: every technician with live online/offline status.

    async on purpose: presence lives on the event loop, so it is read here; the DB part runs in the threadpool.
    """
    techs, counts = await run_in_threadpool(_load, c)
    online = c.connections.online_user_ids()
    return [
        TechnicianOut(id=t.id, username=t.username, display_name=t.display_name,
                      online=t.id in online, active_event_count=counts.get(t.id, 0))
        for t in techs
    ]
