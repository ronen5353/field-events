from datetime import datetime
from typing import Any

from agent.sources.base import NormalizedEvent, SourceConfig, register

_PRIORITIES = {"low", "normal", "high", "critical"}


@register("generic_json")
class GenericJsonAdapter:
    """Our own documented format - for sources we control or that can be configured to send it.

    {"external_id": "abc-1", "title": "...", "description": "...", "location": "...",
     "priority": "low|normal|high|critical", "occurred_at": "2026-12-01T08:00:00Z"}
    """

    def __init__(self, config: SourceConfig):
        self.config = config

    def normalize(self, payload: dict[str, Any]) -> NormalizedEvent:
        priority = str(payload.get("priority", "normal")).lower()
        if priority not in _PRIORITIES:
            raise ValueError(f"unknown priority {priority!r}")
        occurred = payload.get("occurred_at")
        return NormalizedEvent(
            title=str(payload["title"]),
            external_id=str(payload["external_id"]) if payload.get("external_id") else None,
            description=str(payload.get("description", "")),
            location=payload.get("location"),
            priority=priority,
            occurred_at=datetime.fromisoformat(occurred) if occurred else None,
        )
