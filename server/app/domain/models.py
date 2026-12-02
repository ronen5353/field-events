from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import UUID

from app.domain.enums import EventAction, EventStatus, Priority, Role
from app.domain.errors import PermissionDeniedError, ValidationError
from app.domain.state_machine import resolve_transition

UserId = int

# Actions that take a target technician; every other action keeps the current assignee.
_NEEDS_TECHNICIAN = frozenset({EventAction.ASSIGN, EventAction.TRANSFER})


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class Actor:
    """The authenticated user performing an action (built from the JWT by the API layer)."""

    user_id: UserId
    role: Role


@dataclass(frozen=True, slots=True)
class StatusChange:
    """One row of the event's history. Immutable once recorded."""

    action: EventAction
    from_status: EventStatus | None  # None only for the initial CREATE entry
    to_status: EventStatus
    changed_by: UserId | None        # None when the system (agent ingest) created the event
    changed_at: datetime
    technician_id: UserId | None = None
    reason: str | None = None


@dataclass(slots=True)
class FieldEvent:
    """Aggregate root for a field event. All lifecycle changes go through `apply`."""

    id: UUID
    title: str
    source_id: str
    description: str = ""
    location: str | None = None
    priority: Priority = Priority.NORMAL
    status: EventStatus = EventStatus.NEW
    assigned_technician_id: UserId | None = None
    history: list[StatusChange] = field(default_factory=list)

    @classmethod
    def create(
        cls,
        *,
        id: UUID,
        title: str,
        source_id: str,
        description: str = "",
        location: str | None = None,
        priority: Priority = Priority.NORMAL,
        now: datetime | None = None,
    ) -> "FieldEvent":
        if not title.strip():
            raise ValidationError("title is required")
        event = cls(
            id=id,
            title=title,
            source_id=source_id,
            description=description,
            location=location,
            priority=priority,
        )
        event.history.append(
            StatusChange(
                action=EventAction.CREATE,
                from_status=None,
                to_status=EventStatus.NEW,
                changed_by=None,
                changed_at=now or utc_now(),
            )
        )
        return event

    def apply(
        self,
        action: EventAction,
        actor: Actor,
        *,
        technician_id: UserId | None = None,
        reason: str | None = None,
        now: datetime | None = None,
    ) -> StatusChange:
        """Perform a lifecycle action. Validates everything first, then mutates.

        On any error the event is left untouched (no partial update, no history row).
        """
        to_status = resolve_transition(self.status, action, actor.role)
        self._check_ownership(actor)
        new_technician = self._resolve_technician(action, technician_id)

        change = StatusChange(
            action=action,
            from_status=self.status,
            to_status=to_status,
            changed_by=actor.user_id,
            changed_at=now or utc_now(),
            technician_id=new_technician,
            reason=reason,
        )
        self.status = to_status
        self.assigned_technician_id = new_technician
        self.history.append(change)
        return change

    def set_priority(self, priority: Priority, actor: Actor) -> None:
        """Priority is an attribute, not a lifecycle state, so it is outside the state machine."""
        if actor.role is not Role.DISPATCHER:
            raise PermissionDeniedError("Only a dispatcher may change priority")
        self.priority = priority

    def _check_ownership(self, actor: Actor) -> None:
        # Technician-role actions are only legal for the technician the event is assigned to.
        if actor.role is Role.TECHNICIAN and actor.user_id != self.assigned_technician_id:
            raise PermissionDeniedError("Event is not assigned to this technician")

    def _resolve_technician(self, action: EventAction, technician_id: UserId | None) -> UserId | None:
        if action not in _NEEDS_TECHNICIAN:
            if technician_id is not None:
                raise ValidationError(f"Action '{action}' does not take a technician")
            return self.assigned_technician_id
        if technician_id is None:
            raise ValidationError(f"Action '{action}' requires a technician")
        if action is EventAction.TRANSFER and technician_id == self.assigned_technician_id:
            raise ValidationError("Cannot transfer an event to the technician it is already assigned to")
        return technician_id
