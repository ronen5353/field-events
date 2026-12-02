import json

import pytest

from agent.config import Settings

SECRET = "test-secret-123"


@pytest.fixture
def settings(tmp_path) -> Settings:
    sources = [
        {"id": "sensor-1", "type": "generic_json", "secret": SECRET},
        {"id": "scada-1", "type": "scada_alarm", "secret": SECRET},
        {"id": "off-1", "type": "generic_json", "secret": SECRET, "enabled": False},
    ]
    (tmp_path / "sources.json").write_text(json.dumps(sources))
    return Settings(
        _env_file=None,
        server_url="http://server.test",
        agent_token="agent-token",
        outbox_path=str(tmp_path / "outbox.sqlite3"),
        sources_file=str(tmp_path / "sources.json"),
        retry_base_seconds=0.01,
        retry_max_seconds=0.05,
    )
