"""FastAPI dependencies: wiring + authentication/authorization.

Authorization is enforced HERE (role) and in the domain/use cases (ownership, lifecycle rules).
The Angular client hides buttons too, but that is UX only - never the security boundary.
"""

import hmac
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer, OAuth2PasswordBearer

from app.config import Settings
from app.domain.enums import Role
from app.domain.models import Actor
from app.infrastructure.notification_hub import NotificationHub
from app.infrastructure.realtime.connection_manager import ConnectionManager
from app.infrastructure.security import InvalidTokenError, decode_token


@dataclass
class Container:
    """Composition root - everything the routers need, built once in create_app()."""

    settings: Settings
    uow_factory: object
    hub: NotificationHub
    connections: ConnectionManager


def get_container(request: Request) -> Container:
    return request.app.state.container


ContainerDep = Annotated[Container, Depends(get_container)]

_user_bearer = OAuth2PasswordBearer(tokenUrl="/api/auth/login", scheme_name="UserJWT")
_agent_bearer = HTTPBearer(scheme_name="AgentToken", auto_error=False)

_UNAUTHORIZED = HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token",
                              headers={"WWW-Authenticate": "Bearer"})


def current_actor(token: Annotated[str, Depends(_user_bearer)], c: ContainerDep) -> Actor:
    try:
        return decode_token(token, c.settings.jwt_secret.get_secret_value())
    except InvalidTokenError:
        raise _UNAUTHORIZED from None


ActorDep = Annotated[Actor, Depends(current_actor)]


def require_role(*roles: Role):
    def checker(actor: ActorDep) -> Actor:
        if actor.role not in roles:
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"Requires role: {', '.join(r.value for r in roles)}")
        return actor

    return Depends(checker)


DispatcherDep = Annotated[Actor, require_role(Role.DISPATCHER)]
TechnicianDep = Annotated[Actor, require_role(Role.TECHNICIAN)]


def require_agent(
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_agent_bearer)], c: ContainerDep
) -> None:
    """Machine-to-machine auth for the agent. Constant-time compare to avoid timing leaks."""
    expected = c.settings.agent_token.get_secret_value()
    if not creds or not expected or not hmac.compare_digest(creds.credentials.encode(), expected.encode()):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid agent token", headers={"WWW-Authenticate": "Bearer"})
