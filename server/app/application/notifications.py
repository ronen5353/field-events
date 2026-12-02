"""What the application wants to tell users - independent of HOW it is delivered.

Use cases add a Notification to the unit of work's outbox (same DB transaction as the change).
After commit, the notification hub delivers it: per recipient, over the live WebSocket (user online)
or Web Push (user offline).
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

    def to_dict(self) -> dict[str, Any]:
        """JSON-safe form, stored in the notification outbox table."""
        return {
            "type": self.type,
            "roles": sorted(r.value for r in self.audience.roles),
            "user_ids": sorted(self.audience.user_ids),
            "data": self.data,
            "push": None if self.push is None else
            {"title": self.push.title, "body": self.push.body, "url": self.push.url},
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Notification":
        return cls(
            type=d["type"],
            audience=Audience(roles=frozenset(Role(r) for r in d["roles"]), user_ids=frozenset(d["user_ids"])),
            data=d["data"],
            push=PushContent(**d["push"]) if d.get("push") else None,
        )
