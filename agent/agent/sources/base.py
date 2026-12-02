"""Source plugin model.

Two kinds of sources, because the outside world delivers events in two ways:

  * PushAdapter    - the source calls US (webhook). The agent's HTTP endpoint receives the request,
                     verifies its signature, and the adapter only translates the source's own JSON
                     format into a NormalizedEvent.
  * PollingSource  - WE go and get events (poll an API, subscribe to MQTT, tail a file...). It runs as a
                     background task inside the agent and calls `emit()` for each event.

Adding a new source = one class with @register("type-name") + one entry in sources.json.
Nothing else in the agent changes: signature check, outbox, retries and forwarding are shared.
"""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, SecretStr


@dataclass(frozen=True, slots=True)
class NormalizedEvent:
    title: str
    external_id: str | None = None
    description: str = ""
    location: str | None = None
    priority: str = "normal"
    occurred_at: datetime | None = None


class SourceConfig(BaseModel):
    model_config = ConfigDict(extra="allow")  # adapter-specific options (e.g. interval_seconds)

    id: str
    type: str
    secret: SecretStr | None = None
    enabled: bool = True
    description: str = ""

    def option(self, name: str, default: Any = None) -> Any:
        return (self.model_extra or {}).get(name, default)


class PushAdapter(Protocol):
    def __init__(self, config: SourceConfig) -> None: ...
    def normalize(self, payload: dict[str, Any]) -> NormalizedEvent:
        """Translate the source's payload. Raise ValueError/KeyError for an invalid payload (-> 422)."""
        ...


Emit = Callable[[NormalizedEvent], Awaitable[None]]


class PollingSource(Protocol):
    def __init__(self, config: SourceConfig) -> None: ...
    async def run(self, emit: Emit) -> None:
        """Run until cancelled. Must handle its own reconnects; the agent restarts it if it crashes."""
        ...


REGISTRY: dict[str, type] = {}


def register(type_name: str):
    def deco(cls: type) -> type:
        REGISTRY[type_name] = cls
        return cls

    return deco


def is_push(cls: type) -> bool:
    return hasattr(cls, "normalize")


def load_sources(path: str | Path) -> list[SourceConfig]:
    configs = [SourceConfig.model_validate(item) for item in json.loads(Path(path).read_text(encoding="utf-8"))]
    for c in configs:
        cls = REGISTRY.get(c.type)
        if cls is None:
            raise ValueError(f"source {c.id!r}: unknown type {c.type!r} (known: {sorted(REGISTRY)})")
        if is_push(cls) and c.enabled and not (c.secret and c.secret.get_secret_value()):
            raise ValueError(f"source {c.id!r}: push sources require a secret")
    ids = [c.id for c in configs]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate source ids in sources file")
    return configs
