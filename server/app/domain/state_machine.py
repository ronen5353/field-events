"""Event lifecycle rules.

The transition table below is the single source of truth: any (status, action) pair that is not
listed is illegal. Each entry also states which roles may perform it, so authorization of
lifecycle changes lives in the domain and cannot be bypassed by a new endpoint.
"""

from dataclasses import dataclass

from app.domain.enums import EventAction, EventStatus, Role
from app.domain.errors import InvalidTransitionError, PermissionDeniedError

S = EventStatus
A = EventAction
D = Role.DISPATCHER
T = Role.TECHNICIAN


@dataclass(frozen=True, slots=True)
class Transition:
    to: EventStatus
    roles: frozenset[Role]


def _t(to: EventStatus, *roles: Role) -> Transition:
    return Transition(to, frozenset(roles))


TRANSITIONS: dict[tuple[EventStatus, EventAction], Transition] = {
    (S.NEW, A.ASSIGN): _t(S.ASSIGNED, D),
    (S.NEW, A.CANCEL): _t(S.CANCELLED, D),

    (S.ASSIGNED, A.START): _t(S.IN_PROGRESS, T),
    (S.ASSIGNED, A.TRANSFER): _t(S.ASSIGNED, D),
    (S.ASSIGNED, A.CANCEL): _t(S.CANCELLED, D),

    (S.IN_PROGRESS, A.REQUEST_INFO): _t(S.WAITING_FOR_INFO, T),
    (S.IN_PROGRESS, A.RESOLVE): _t(S.RESOLVED, T),
    (S.IN_PROGRESS, A.TRANSFER): _t(S.ASSIGNED, D),
    (S.IN_PROGRESS, A.CANCEL): _t(S.CANCELLED, D),

    (S.WAITING_FOR_INFO, A.RESUME): _t(S.IN_PROGRESS, T),
    (S.WAITING_FOR_INFO, A.TRANSFER): _t(S.ASSIGNED, D),
    (S.WAITING_FOR_INFO, A.CANCEL): _t(S.CANCELLED, D),

    (S.RESOLVED, A.CLOSE): _t(S.CLOSED, D),
    (S.RESOLVED, A.REOPEN): _t(S.IN_PROGRESS, D),
}


def resolve_transition(status: EventStatus, action: EventAction, role: Role) -> EventStatus:
    """Return the target status, or raise if the action is illegal or not permitted for the role.

    Illegality is checked before permission: an impossible move is a 409 for everyone,
    regardless of who asks.
    """
    transition = TRANSITIONS.get((status, action))
    if transition is None:
        raise InvalidTransitionError(f"Action '{action}' is not allowed from status '{status}'")
    if role not in transition.roles:
        raise PermissionDeniedError(f"Role '{role}' may not perform '{action}' from '{status}'")
    return transition.to


def allowed_actions(status: EventStatus, role: Role) -> list[EventAction]:
    """Actions the role may perform from this status - used by the UI to render buttons."""
    return [
        action
        for (from_status, action), transition in TRANSITIONS.items()
        if from_status == status and role in transition.roles
    ]
