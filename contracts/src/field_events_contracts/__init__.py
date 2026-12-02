"""Agent -> Server wire contract.

Both sides import the same model, so a field added here is validated identically on both ends.
The contract is versioned (`schema_version`) so the server can accept older agents during a rollout.
"""

from datetime import datetime
from enum import StrEnum
from uuid import UUID, NAMESPACE_URL, uuid4, uuid5

from pydantic import BaseModel, ConfigDict, Field

SCHEMA_VERSION = 1


class EventPriority(StrEnum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    CRITICAL = "critical"


class EventEnvelope(BaseModel):
    """A normalized event, as forwarded by the agent to the server."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: int = SCHEMA_VERSION
    event_id: UUID = Field(description="Idempotency key. Same source + external_id always yields the same id.")
    source_id: str = Field(min_length=1, max_length=100)
    external_id: str | None = Field(default=None, max_length=200)
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)
    location: str | None = Field(default=None, max_length=200)
    priority: EventPriority = EventPriority.NORMAL
    occurred_at: datetime = Field(description="When the source says the event happened (UTC)")
    received_at: datetime = Field(description="When the agent accepted the event (UTC)")


_EVENT_NAMESPACE = uuid5(NAMESPACE_URL, "urn:field-events:event")


def make_event_id(source_id: str, external_id: str | None) -> UUID:
    """Deterministic id when the source gives its own id, so a source retry is deduplicated end to end."""
    if external_id:
        return uuid5(_EVENT_NAMESPACE, f"{source_id}:{external_id}")
    return uuid4()


class IngestResult(BaseModel):
    event_id: UUID
    duplicate: bool
