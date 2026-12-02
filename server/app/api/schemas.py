"""HTTP request/response models (the public API shape), separate from domain objects."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field

from app.application.ports import AssignmentRequest, EventRecord, Note
from app.domain.enums import EventAction, EventStatus, Priority, Role


class UserOut(BaseModel):
    id: int
    username: str
    display_name: str
    role: Role


class LoginOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


class EventOut(BaseModel):
    id: UUID
    title: str
    description: str
    location: str | None
    source_id: str
    external_id: str | None
    priority: Priority
    status: EventStatus
    assigned_technician_id: int | None
    occurred_at: datetime
    received_at: datetime
    updated_at: datetime
    version: int
    allowed_actions: list[EventAction]

    @classmethod
    def from_record(cls, r: EventRecord, allowed: list[EventAction]) -> "EventOut":
        e = r.event
        return cls(
            id=e.id, title=e.title, description=e.description, location=e.location, source_id=e.source_id,
            external_id=r.external_id, priority=e.priority, status=e.status,
            assigned_technician_id=e.assigned_technician_id, occurred_at=r.occurred_at,
            received_at=r.received_at, updated_at=r.updated_at, version=r.version, allowed_actions=allowed,
        )


class HistoryOut(BaseModel):
    action: EventAction
    from_status: EventStatus | None
    to_status: EventStatus
    changed_by: int | None
    changed_by_name: str | None = None
    changed_at: datetime
    technician_id: int | None
    technician_name: str | None = None
    reason: str | None


class NoteOut(BaseModel):
    id: int
    author_id: int
    author_name: str | None = None
    body: str
    created_at: datetime

    @classmethod
    def from_note(cls, n: Note, names: dict[int, str] | None = None) -> "NoteOut":
        return cls(id=n.id, author_id=n.author_id, author_name=(names or {}).get(n.author_id), body=n.body,
                   created_at=n.created_at)


class AssignmentRequestOut(BaseModel):
    id: int
    event_id: UUID
    technician_id: int
    technician_name: str | None
    status: str
    created_at: datetime

    @classmethod
    def from_request(cls, r: AssignmentRequest, names: dict[int, str]) -> "AssignmentRequestOut":
        return cls(id=r.id, event_id=r.event_id, technician_id=r.technician_id,
                   technician_name=names.get(r.technician_id), status=r.status, created_at=r.created_at)


class ActionIn(BaseModel):
    action: EventAction
    technician_id: int | None = None
    reason: str | None = Field(default=None, max_length=500)


class PriorityIn(BaseModel):
    priority: Priority


class NoteIn(BaseModel):
    body: str = Field(min_length=1, max_length=2000)


class TechnicianOut(BaseModel):
    id: int
    username: str
    display_name: str
    online: bool
    active_event_count: int


class PushKeysIn(BaseModel):
    p256dh: str = Field(max_length=200)
    auth: str = Field(max_length=100)


class PushSubscriptionIn(BaseModel):
    """Exactly the JSON produced by the browser's PushSubscription.toJSON()."""

    endpoint: str = Field(max_length=800, pattern=r"^https://")
    keys: PushKeysIn
    expirationTime: float | None = None


class PushUnsubscribeIn(BaseModel):
    endpoint: str = Field(max_length=800)
