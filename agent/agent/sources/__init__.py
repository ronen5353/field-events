from agent.sources.base import REGISTRY, SourceConfig, load_sources

# Importing the modules registers their adapters in REGISTRY.
from agent.sources import generic_json, mqtt_stub, scada_alarm, simulated_sensor  # noqa: F401,E402

__all__ = ["REGISTRY", "SourceConfig", "load_sources"]
