"""What the application wants to tell users - independent of HOW it is delivered.

Use cases build a Notification and hand it to a NotificationPublisher. The infrastructure decides
per recipient whether it goes over the live WebSocket (user online) or Web Push (user offline).
"""

from dataclasses import dataclass, field
from typing import Any

from app.domain.enums import Role
from app.domain.models import UserId


@dataclass(frozen=True, slots=True)
class Audience:
    roles: frozenset[Role] = frozenset()
    user_ids: frozenset[UserId] = frozenset()

    @classmethod
    def dispatchers(cls) -> "Audience":
        return cls(roles=frozenset({Role.DISPATCHER}))

    @classmethod
    def technicians(cls) -> "Audience":
        return cls(roles=frozenset({Role.TECHNICIAN}))

    @classmethod
    def users(cls, *ids: UserId | None) -> "Audience":
        return cls(user_ids=frozenset(i for i in ids if i is not None))


@dataclass(frozen=True, slots=True)
class PushContent:
    """Shown by the OS when the user is offline. `url` is the in-app route opened on click."""

    title: str
    body: str
    url: str


@dataclass(frozen=True, slots=True)
class Notification:
    type: str                     # e.g. "event.created" - the client switches on this
    audience: Audience
    data: dict[str, Any] = field(default_factory=dict)
    push: PushContent | None = None  # None = realtime only, never worth waking an offline user
