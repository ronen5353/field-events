# Build context: repository root (the server depends on ../contracts).
FROM python:3.13-slim-bookworm

# Microsoft ODBC Driver 18 for SQL Server (pyodbc needs it).
RUN apt-get update \
 && apt-get install -y --no-install-recommends curl gnupg ca-certificates \
 && curl -fsSL https://packages.microsoft.com/keys/microsoft.asc | gpg --dearmor -o /usr/share/keyrings/microsoft-prod.gpg \
 && curl -fsSL https://packages.microsoft.com/config/debian/12/prod.list -o /etc/apt/sources.list.d/mssql-release.list \
 && apt-get update \
 && ACCEPT_EULA=Y apt-get install -y --no-install-recommends msodbcsql18 unixodbc libgssapi-krb5-2 \
 && apt-get purge -y curl gnupg && rm -rf /var/lib/apt/lists/*
# libgssapi-krb5-2 is needed by the driver but not declared by it: it used to arrive via curl and was
# removed with it ("Can't open lib ... libmsodbcsql-18 ... file not found"). Installed explicitly now.

COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1

WORKDIR /app
COPY contracts ./contracts
COPY server/pyproject.toml server/uv.lock ./server/
RUN cd server && uv sync --frozen --no-dev --no-install-project
COPY server ./server

WORKDIR /app/server
ENV PATH="/app/server/.venv/bin:$PATH"
RUN useradd --system --uid 1001 app && chown -R app /app
USER app
EXPOSE 8000

# Migrations + demo users are idempotent, so running them on every start is safe.
# DB_INIT_MODE: "init" (local compose: may create the database) | "migrate" (hosted: never creates one).
# PORT: set by the hosting platform (Render); 8000 locally. --proxy-headers: TLS ends at the platform's proxy.
CMD ["sh", "-c", "python -m app.cli ${DB_INIT_MODE:-init} && exec uvicorn app.main:create_app --factory --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]
