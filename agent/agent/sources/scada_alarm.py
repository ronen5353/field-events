from datetime import UTC, datetime
from typing import Any

from agent.sources.base import NormalizedEvent, SourceConfig, register

# SCADA severity 1 (most severe) .. 4
_SEVERITY = {1: "critical", 2: "high", 3: "normal", 4: "low"}


@register("scada_alarm")
class ScadaAlarmAdapter:
    """Example of integrating an EXTERNAL system as-is: it keeps its own alarm format and we map it.

    {"alarmId": 9912, "tag": "PUMP_07.PRESSURE_LOW", "message": "Low discharge pressure",
     "site": "North station", "severity": 2, "raisedAt": 1764576000}
    """

    def __init__(self, config: SourceConfig):
        self.config = config

    def normalize(self, payload: dict[str, Any]) -> NormalizedEvent:
        severity = int(payload.get("severity", 3))
        if severity not in _SEVERITY:
            raise ValueError(f"severity must be 1-4, got {severity}")
        raised = payload.get("raisedAt")
        return NormalizedEvent(
            title=f"{payload['tag']}: {payload['message']}",
            external_id=str(payload["alarmId"]),
            description=str(payload.get("details", "")),
            location=payload.get("site"),
            priority=_SEVERITY[severity],
            occurred_at=datetime.fromtimestamp(int(raised), UTC) if raised else None,
        )
