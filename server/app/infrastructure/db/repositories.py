"""SQLAlchemy implementations of the application ports + translation ORM rows <-> domain objects."""

import json
from collections.abc import Callable
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.orm.exc import StaleDataError

from app.application.errors import ConcurrencyError, DuplicateError
from app.application.notifications import Notification
from app.application.ports import AssignmentRequest, EventRecord, Note, PushSubscription, User
from app.domain.enums import EventAction, EventStatus, Priority, Role
from app.domain.models import FieldEvent, StatusChange
from app.infrastructure.db.orm import (
    AssignmentRequestRow,
    EventNoteRow,
    EventRow,
    NotificationOutboxRow,
    PushSubscriptionRow,
    StatusHistoryRow,
    UserRow,
    utc_now,
)


def _to_domain(row: EventRow) -> FieldEvent:
    return FieldEvent(
        id=row.id,
        title=row.title,
        source_id=row.source_id,
        description=row.description,
        location=row.location,
        priority=Priority(row.priority),
        status=EventStatus(row.status),
        assigned_technician_id=row.assigned_technician_id,
        history=[
            StatusChange(
                action=EventAction(h.action),
                from_status=EventStatus(h.from_status) if h.from_status else None,
                to_status=EventStatus(h.to_status),
                changed_by=h.changed_by,
                changed_at=h.changed_at,
                technician_id=h.technician_id,
                reason=h.reason,
            )
            for h in row.history
        ],
    )


def _history_row(change: StatusChange) -> StatusHistoryRow:
    return StatusHistoryRow(
        action=change.action.value,
        from_status=change.from_status.value if change.from_status else None,
        to_status=change.to_status.value,
        changed_by=change.changed_by,
        changed_at=change.changed_at,
        technician_id=change.technician_id,
        reason=change.reason,
    )


def _record(row: EventRow) -> EventRecord:
    return EventRecord(
        event=_to_domain(row),
        external_id=row.external_id,
        occurred_at=row.occurred_at,
        received_at=row.received_at,
        updated_at=row.updated_at,
        version=row.version,
    )


class SqlEventRepository:
    def __init__(self, session: Session):
        self._s = session
        # rows loaded in this unit of work, so save() can update them and append only NEW history entries
        self._loaded: dict[UUID, EventRow] = {}

    def get(self, event_id: UUID) -> EventRecord | None:
        row = self._s.scalar(
            select(EventRow).options(selectinload(EventRow.history)).where(EventRow.id == event_id)
        )
        if row is None:
            return None
        self._loaded[event_id] = row
        return _record(row)

    def add(self, event: FieldEvent, *, external_id: str | None, occurred_at: datetime, received_at: datetime) -> None:
        row = EventRow(
            id=event.id,
            source_id=event.source_id,
            external_id=external_id,
            title=event.title,
            description=event.description,
            location=event.location,
            priority=event.priority.value,
            status=event.status.value,
            assigned_technician_id=event.assigned_technician_id,
            occurred_at=occurred_at,
            received_at=received_at,
            updated_at=received_at,
            history=[_history_row(h) for h in event.history],
        )
        self._s.add(row)
        self._loaded[event.id] = row

    def save(self, event: FieldEvent) -> None:
        row = self._loaded.get(event.id)
        if row is None:
            raise RuntimeError("save() called for an event that was not loaded in this unit of work")
        row.status = event.status.value
        row.priority = event.priority.value
        row.assigned_technician_id = event.assigned_technician_id
        row.updated_at = utc_now()
        for change in event.history[len(row.history):]:  # history is append-only
            row.history.append(_history_row(change))

    def find(self, *, statuses: set[EventStatus] | None = None, technician_id: int | None = None) -> list[EventRecord]:
        q = select(EventRow).options(selectinload(EventRow.history)).order_by(EventRow.received_at.desc())
        if statuses is not None:
            q = q.where(EventRow.status.in_([s.value for s in statuses]))
        if technician_id is not None:
            q = q.where(EventRow.assigned_technician_id == technician_id)
        return [_record(r) for r in self._s.scalars(q)]

    def add_note(self, event_id: UUID, author_id: int, body: str) -> Note:
        row = EventNoteRow(event_id=event_id, author_id=author_id, body=body, created_at=utc_now())
        self._s.add(row)
        self._s.flush()  # get the identity value
        return Note(row.id, row.event_id, row.author_id, row.body, row.created_at)

    def list_notes(self, event_id: UUID) -> list[Note]:
        rows = self._s.scalars(select(EventNoteRow).where(EventNoteRow.event_id == event_id).order_by(EventNoteRow.id))
        return [Note(r.id, r.event_id, r.author_id, r.body, r.created_at) for r in rows]


def _user(row: UserRow) -> User:
    return User(row.id, row.username, row.display_name, Role(row.role), row.password_hash, row.is_active)


class SqlUserRepository:
    def __init__(self, session: Session):
        self._s = session

    def get(self, user_id: int) -> User | None:
        row = self._s.get(UserRow, user_id)
        return _user(row) if row else None

    def get_by_username(self, username: str) -> User | None:
        row = self._s.scalar(select(UserRow).where(UserRow.username == username))
        return _user(row) if row else None

    def display_names(self, user_ids: set[int]) -> dict[int, str]:
        if not user_ids:
            return {}
        rows = self._s.execute(select(UserRow.id, UserRow.display_name).where(UserRow.id.in_(user_ids)))
        return {uid: name for uid, name in rows}

    def list_by_role(self, role: Role) -> list[User]:
        rows = self._s.scalars(select(UserRow).where(UserRow.role == role.value, UserRow.is_active).order_by(UserRow.id))
        return [_user(r) for r in rows]


class SqlPushSubscriptionRepository:
    def __init__(self, session: Session):
        self._s = session

    def upsert(self, user_id: int, sub: PushSubscription, user_agent: str | None) -> None:
        row = self._s.scalar(select(PushSubscriptionRow).where(PushSubscriptionRow.endpoint == sub.endpoint))
        if row is None:
            self._s.add(PushSubscriptionRow(user_id=user_id, endpoint=sub.endpoint, p256dh=sub.p256dh,
                                            auth=sub.auth, user_agent=user_agent))
        else:  # same browser, maybe a different user logged in now -> the subscription follows the user
            row.user_id, row.p256dh, row.auth, row.user_agent, row.updated_at = (
                user_id, sub.p256dh, sub.auth, user_agent, utc_now())

    def delete(self, endpoint: str) -> None:
        row = self._s.scalar(select(PushSubscriptionRow).where(PushSubscriptionRow.endpoint == endpoint))
        if row is not None:
            self._s.delete(row)

    def list_for_users(self, user_ids: set[int]) -> dict[int, list[PushSubscription]]:
        if not user_ids:
            return {}
        out: dict[int, list[PushSubscription]] = {}
        for r in self._s.scalars(select(PushSubscriptionRow).where(PushSubscriptionRow.user_id.in_(user_ids))):
            out.setdefault(r.user_id, []).append(PushSubscription(r.endpoint, r.p256dh, r.auth))
        return out


def _request(r: AssignmentRequestRow) -> AssignmentRequest:
    return AssignmentRequest(r.id, r.event_id, r.technician_id, r.status, r.created_at)


class SqlAssignmentRequestRepository:
    def __init__(self, session: Session):
        self._s = session

    def add(self, event_id: UUID, technician_id: int) -> AssignmentRequest:
        row = AssignmentRequestRow(event_id=event_id, technician_id=technician_id, status="pending",
                                   created_at=utc_now())
        self._s.add(row)
        self._s.flush()
        return _request(row)

    def pending_for_event(self, event_id: UUID) -> list[AssignmentRequest]:
        rows = self._s.scalars(select(AssignmentRequestRow).where(
            AssignmentRequestRow.event_id == event_id, AssignmentRequestRow.status == "pending",
        ).order_by(AssignmentRequestRow.id))
        return [_request(r) for r in rows]

    def resolve_for_event(self, event_id: UUID, *, approved_technician: int | None, decided_by: int) -> None:
        rows = self._s.scalars(select(AssignmentRequestRow).where(
            AssignmentRequestRow.event_id == event_id, AssignmentRequestRow.status == "pending"))
        now = utc_now()
        for r in rows:
            r.status = "approved" if r.technician_id == approved_technician else "rejected"
            r.decided_by, r.decided_at = decided_by, now


class SqlNotificationOutbox:
    def __init__(self, session: Session):
        self._s = session

    def add(self, notification: Notification) -> None:
        self._s.add(NotificationOutboxRow(type=notification.type, payload=json.dumps(notification.to_dict()),
                                          created_at=utc_now()))

    def pending(self, limit: int = 100) -> list[tuple[int, Notification]]:
        rows = self._s.scalars(select(NotificationOutboxRow).where(NotificationOutboxRow.delivered_at.is_(None))
                               .order_by(NotificationOutboxRow.id).limit(limit))
        return [(r.id, Notification.from_dict(json.loads(r.payload))) for r in rows]

    def mark_delivered(self, outbox_id: int) -> None:
        self._s.execute(update(NotificationOutboxRow).where(NotificationOutboxRow.id == outbox_id)
                        .values(delivered_at=utc_now()))

    def mark_failed(self, outbox_id: int, error: str, *, max_attempts: int) -> None:
        row = self._s.get(NotificationOutboxRow, outbox_id)
        if row is None:
            return
        row.attempts += 1
        row.last_error = error[:500]
        if row.attempts >= max_attempts:  # poison row: stop retrying it, keep it for inspection
            row.delivered_at = utc_now()

    def purge_delivered(self, older_than_seconds: float) -> int:
        cutoff = utc_now() - timedelta(seconds=older_than_seconds)
        return self._s.execute(delete(NotificationOutboxRow).where(
            NotificationOutboxRow.delivered_at.is_not(None), NotificationOutboxRow.delivered_at < cutoff)).rowcount


class SqlUnitOfWork:
    def __init__(self, session_factory, *, after_commit: Callable[[], None] | None = None):
        self._session_factory = session_factory
        self._after_commit = after_commit  # e.g. wake the notification hub

    def __enter__(self) -> "SqlUnitOfWork":
        self._session: Session = self._session_factory()
        self.events = SqlEventRepository(self._session)
        self.users = SqlUserRepository(self._session)
        self.push_subscriptions = SqlPushSubscriptionRepository(self._session)
        self.assignment_requests = SqlAssignmentRequestRepository(self._session)
        self.outbox = SqlNotificationOutbox(self._session)
        return self

    def __exit__(self, *exc) -> None:
        self._session.rollback()  # no-op after a successful commit; undoes everything otherwise
        self._session.close()

    def commit(self) -> None:
        try:
            self._session.commit()
        except IntegrityError as e:
            self._session.rollback()
            if _is_unique_violation(e):
                raise DuplicateError(str(e.orig)) from e
            raise
        except StaleDataError as e:
            self._session.rollback()
            raise ConcurrencyError("The event was changed by someone else - reload and retry") from e
        if self._after_commit is not None:
            self._after_commit()


def _is_unique_violation(e: IntegrityError) -> bool:
    # SQL Server: 2627 = PK/unique constraint, 2601 = unique index. SQLite: "UNIQUE constraint failed".
    msg = str(e.orig)
    return "2627" in msg or "2601" in msg or "UNIQUE constraint failed" in msg
