from enum import StrEnum


class EventStatus(StrEnum):
    NEW = "new"                            # entered the system, not assigned yet
    ASSIGNED = "assigned"                  # assigned to a technician, work not started
    IN_PROGRESS = "in_progress"            # technician is working on it
    WAITING_FOR_INFO = "waiting_for_info"  # paused, technician needs more information
    RESOLVED = "resolved"                  # technician finished, awaiting dispatcher approval
    CLOSED = "closed"                      # terminal: approved by dispatcher
    CANCELLED = "cancelled"                # terminal: cancelled by dispatcher


TERMINAL_STATUSES = frozenset({EventStatus.CLOSED, EventStatus.CANCELLED})


class EventAction(StrEnum):
    """Domain verbs. Callers ask for an action; the state machine decides the target status."""

    CREATE = "create"  # only recorded in history on ingest; never a legal transition
    ASSIGN = "assign"
    TRANSFER = "transfer"
    START = "start"
    REQUEST_INFO = "request_info"
    RESUME = "resume"
    RESOLVE = "resolve"
    REOPEN = "reopen"
    CLOSE = "close"
    CANCEL = "cancel"


class Role(StrEnum):
    DISPATCHER = "dispatcher"
    TECHNICIAN = "technician"


class Priority(StrEnum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    CRITICAL = "critical"
