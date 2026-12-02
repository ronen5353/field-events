"""Interfaces the application layer depends on. Infrastructure provides the implementations.

Use cases only see these Protocols, so they can be unit-tested with fakes and the storage or
delivery technology can change (e.g. Redis presence, a message broker) without touching them.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, Self
from uuid import UUID

from app.application.notifications import Notification
from app.domain.enums import EventStatus, Role
from app.domain.models import FieldEvent, UserId


@dataclass(frozen=True, slots=True)
class User:
    id: UserId
    username: str
    display_name: str
    role: Role
    password_hash: str
    is_active: bool = True


@dataclass(frozen=True, slots=True)
class EventRecord:
    """Read model: the domain event plus persistence metadata the UI needs."""

    event: FieldEvent
    external_id: str | None
    occurred_at: datetime
    received_at: datetime
    updated_at: datetime
    version: int


@dataclass(frozen=True, slots=True)
class PushSubscription:
    endpoint: str
    p256dh: str
    auth: str


@dataclass(frozen=True, slots=True)
class Note:
    id: int
    event_id: UUID
    author_id: UserId
    body: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class AssignmentRequest:
    id: int
    event_id: UUID
    technician_id: UserId
    status: str  # pending | approved | rejected
    created_at: datetime


class AssignmentRequestRepository(Protocol):
    def add(self, event_id: UUID, technician_id: UserId) -> AssignmentRequest: ...
    def pending_for_event(self, event_id: UUID) -> list[AssignmentRequest]: ...
    def resolve_for_event(self, event_id: UUID, *, approved_technician: UserId | None, decided_by: UserId) -> None: ...


class EventRepository(Protocol):
    def get(self, event_id: UUID) -> EventRecord | None: ...
    def add(self, event: FieldEvent, *, external_id: str | None, occurred_at: datetime, received_at: datetime) -> None: ...
    def save(self, event: FieldEvent) -> None: ...
    def find(self, *, statuses: set[EventStatus] | None = None, technician_id: UserId | None = None) -> list[EventRecord]: ...
    def add_note(self, event_id: UUID, author_id: UserId, body: str) -> Note: ...
    def list_notes(self, event_id: UUID) -> list[Note]: ...


class UserRepository(Protocol):
    def get(self, user_id: UserId) -> User | None: ...
    def get_by_username(self, username: str) -> User | None: ...
    def display_names(self, user_ids: set[UserId]) -> dict[UserId, str]: ...
    def list_by_role(self, role: Role) -> list[User]: ...


class PushSubscriptionRepository(Protocol):
    def upsert(self, user_id: UserId, sub: PushSubscription, user_agent: str | None) -> None: ...
    def delete(self, endpoint: str) -> None: ...
    def list_for_users(self, user_ids: set[UserId]) -> dict[UserId, list[PushSubscription]]: ...


class NotificationOutbox(Protocol):
    """Notifications stored in the SAME transaction as the change that caused them (transactional outbox).

    If the transaction rolls back, nobody is notified; if the process crashes after commit, the rows are
    still there and are delivered on restart. Delivery is at-least-once: clients treat messages as
    "something changed, refresh", so a repeat is harmless.
    """

    def add(self, notification: Notification) -> None: ...
    def pending(self, limit: int = 100) -> list[tuple[int, Notification]]: ...
    def mark_delivered(self, outbox_id: int) -> None: ...
    def mark_failed(self, outbox_id: int, error: str, *, max_attempts: int) -> None: ...
    def purge_delivered(self, older_than_seconds: float) -> int: ...


class UnitOfWork(Protocol):
    """One business transaction. Changes become visible only on commit()."""

    events: EventRepository
    users: UserRepository
    push_subscriptions: PushSubscriptionRepository
    assignment_requests: AssignmentRequestRepository
    outbox: NotificationOutbox

    def __enter__(self) -> Self: ...
    def __exit__(self, *exc) -> None: ...
    def commit(self) -> None: ...


class NotificationPublisher(Protocol):
    """Fire-and-forget hand-off for EPHEMERAL notifications that are not worth persisting
    (e.g. technician online/offline - stale the moment it is replayed). Must be safe to call from
    any thread and must never block the request. Business notifications go through the outbox."""

    def publish(self, notification: Notification) -> None: ...


class PresenceTracker(Protocol):
    def is_online(self, user_id: UserId) -> bool: ...
    def online_user_ids(self) -> set[UserId]: ...


class PushSender(Protocol):
    def send(self, sub: PushSubscription, payload: dict) -> bool:
        """Deliver one push. Returns False when the subscription is gone (404/410) and should be deleted."""
        ...
