from typing import Annotated

from fastapi import APIRouter, Header, status

from app.api.deps import ActorDep, ContainerDep
from app.api.schemas import PushSubscriptionIn, PushUnsubscribeIn
from app.application.ports import PushSubscription

router = APIRouter(prefix="/api/push", tags=["web push"])


@router.get("/vapid-public-key")
def vapid_public_key(c: ContainerDep) -> dict:
    """Public by design: the browser needs it to create a subscription bound to this server."""
    return {"public_key": c.settings.vapid_public_key}


@router.post("/subscriptions", status_code=status.HTTP_204_NO_CONTENT)
def subscribe(body: PushSubscriptionIn, actor: ActorDep, c: ContainerDep,
              user_agent: Annotated[str | None, Header()] = None) -> None:
    """Store this browser's subscription for the logged-in user (one user may have many devices)."""
    with c.uow_factory() as uow:
        uow.push_subscriptions.upsert(
            actor.user_id, PushSubscription(body.endpoint, body.keys.p256dh, body.keys.auth),
            (user_agent or "")[:300] or None,
        )
        uow.commit()


@router.post("/subscriptions/delete", status_code=status.HTTP_204_NO_CONTENT)
def unsubscribe(body: PushUnsubscribeIn, _: ActorDep, c: ContainerDep) -> None:
    """Called on logout so a shared computer stops receiving the previous user's notifications."""
    with c.uow_factory() as uow:
        uow.push_subscriptions.delete(body.endpoint)
        uow.commit()
