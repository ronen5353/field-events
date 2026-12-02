# Build context: repository root (the agent depends on ../contracts).
FROM python:3.13-slim-bookworm

COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1

WORKDIR /app
COPY contracts ./contracts
COPY agent/pyproject.toml agent/uv.lock ./agent/
RUN cd agent && uv sync --frozen --no-dev --no-install-project
COPY agent ./agent

WORKDIR /app/agent
ENV PATH="/app/agent/.venv/bin:$PATH" \
    OUTBOX_PATH=/data/outbox.sqlite3 \
    SOURCES_FILE=/config/sources.json
RUN useradd --system --uid 1001 app && mkdir -p /data && chown -R app /app /data
USER app
EXPOSE 8100
# /data is a volume: the outbox must survive container restarts, or "no event is lost" would be false.
VOLUME ["/data"]

CMD ["uvicorn", "agent.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8100"]
