class DomainError(Exception):
    """Base class for business-rule violations. The API layer maps these to 4xx responses."""


class InvalidTransitionError(DomainError):
    """The requested action is not allowed from the event's current status (-> 409 Conflict)."""


class PermissionDeniedError(DomainError):
    """The actor's role or ownership does not allow this action (-> 403 Forbidden)."""


class ValidationError(DomainError):
    """The action is allowed but its arguments are invalid (-> 422)."""
