import asyncio
import itertools
import random
from datetime import UTC, datetime

from agent.sources.base import Emit, NormalizedEvent, SourceConfig, register

_READINGS = [
    ("Pressure drop", "high"), ("Temperature above threshold", "normal"),
    ("Vibration anomaly", "normal"), ("Device offline", "critical"),
]


@register("simulated_sensor")
class SimulatedSensorSource:
    """Pull-style source example: generates a reading every `interval_seconds`.

    A real polling source (REST API, OPC-UA, file drop) has the same shape: loop, fetch, emit.
    """

    def __init__(self, config: SourceConfig):
        self.config = config
        self.interval = float(config.option("interval_seconds", 60))

    async def run(self, emit: Emit) -> None:
        for n in itertools.count(1):
            await asyncio.sleep(self.interval)
            what, priority = random.choice(_READINGS)
            now = datetime.now(UTC)
            await emit(NormalizedEvent(
                title=f"[SIM] {what}",
                external_id=f"{now:%Y%m%d%H%M%S}-{n}",
                location=f"Simulated site {random.randint(1, 5)}",
                priority=priority,
                occurred_at=now,
            ))
