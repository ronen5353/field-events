from app.domain.errors import DomainError


class ConflictError(DomainError):
    """The request conflicts with the current state, e.g. a duplicate request (-> 409 Conflict)."""


class ConcurrencyError(ConflictError):
    """Optimistic-lock failure: the row changed between load and save (-> 409 Conflict)."""


class DuplicateError(Exception):
    """A unique constraint was violated on commit (raised by the UnitOfWork, storage-agnostic)."""


class NotFoundError(DomainError):
    """Resource does not exist - or exists but the caller may not know about it (-> 404).

    A technician asking for someone else's event gets 404, not 403, so ids of other
    technicians' events are not leaked.
    """
