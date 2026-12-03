import os

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # AGENT_ENV_FILE lets the same agent target another server (e.g. deploy/agent.cloud.env -> the hosted one).
    model_config = SettingsConfigDict(env_file=os.environ.get("AGENT_ENV_FILE", ".env"),
                                      env_file_encoding="utf-8", extra="ignore")

    server_url: str = "http://127.0.0.1:8000"  # not "localhost": on Windows it tries IPv6 first (~2s delay)
    agent_token: SecretStr = SecretStr("")
    # TLS to the server: True = system CAs, or a path to a CA bundle (e.g. internal PKI). Never False in prod.
    server_tls_verify: bool | str = True
    request_timeout_seconds: float = 10.0

    outbox_path: str = "outbox.sqlite3"
    sources_file: str = "sources.json"

    max_clock_skew_seconds: int = 300   # signed requests older/newer than this are rejected (replay window)
    retry_base_seconds: float = 1.0     # backoff: base * 2^attempt, capped, with jitter
    retry_max_seconds: float = 60.0
    idle_poll_seconds: float = 5.0      # forwarder re-checks the outbox at least this often
    sent_retention_hours: int = 24      # delivered rows kept this long for troubleshooting
