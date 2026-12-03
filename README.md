# Field Event Management System

Realtime management of field events: **sources → Agent → Server → SQL Server → Dispatcher / Technician**.

* Architecture, decisions and trade-offs: **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)**
* Stack: Python 3.13 (FastAPI) · SQL Server 2022 · Angular 22 (PWA) · WebSocket + Web Push

```
contracts/   shared wire contract (EventEnvelope)
agent/       event collection agent  (port 8100)
server/      central server          (port 8000, Swagger at /docs)
client/      Angular UI              (port 4200)
tools/       dev_setup.py (secrets), simulator.py (external source)
docs/        ARCHITECTURE.md
```

## Prerequisites

| Tool | Why | Install (Windows) |
|---|---|---|
| Docker Desktop | runs SQL Server | docker.com |
| Python 3.13 + [uv](https://docs.astral.sh/uv/) | agent + server | `winget install astral-sh.uv` |
| Microsoft ODBC Driver 18 for SQL Server | Python ↔ SQL Server | `winget install Microsoft.msodbcsql.18` |
| Node.js 20+ | Angular client | nodejs.org |

## Quick start: everything in Docker

Needs only Docker and Python/uv for the one-time secret generation.

```powershell
cd server; uv run python ../tools/dev_setup.py; cd ..    # secrets + config (git-ignored)
docker compose --profile app up -d --build               # SQL Server + server + agent + client
# open http://localhost:4200  (server creates the DB, migrates and seeds demo users on start)
uv run --no-project python tools/simulator.py --title "Hello" --priority high
docker compose --profile app down                         # stop (data and the agent outbox are kept in volumes)
```

## Local development setup (without containers for the apps)

```powershell
# 1. secrets + config (writes git-ignored .env files, agent/sources.json, VAPID keys)
cd server
uv sync
uv run python ../tools/dev_setup.py
cd ..

# 2. database
docker compose up -d                      # SQL Server 2022 (wait ~20s until healthy)
cd server
uv run python -m app.cli init             # creates DB, runs migrations, seeds demo users
cd ..

# 3. agent + client dependencies
cd agent;  uv sync; cd ..
cd client; npm install; cd ..
```

## Run (three terminals)

```powershell
# terminal 1 - server
cd server; uv run uvicorn app.main:create_app --factory --port 8000

# terminal 2 - agent
cd agent;  uv run uvicorn agent.main:create_app --factory --port 8100

# terminal 3 - client (production build: needed for the service worker / Web Push)
cd client; npm run start:pwa              # http://localhost:4200
#  (for UI development only: npm start  -> ng serve, live reload, no push)
```

Demo users (dev only, created by `app.cli init`):

| User | Password | Role |
|---|---|---|
| `dispatcher` | `Dispatch123!` | dispatcher |
| `tech1` | `Tech123!` | technician |
| `tech2` | `Tech123!` | technician |

## Demo: the required end-to-end flow

1. Open http://localhost:4200, log in as **dispatcher**. The header shows **● connected** (WebSocket).
2. Send an event as an external source would (signed with the source's HMAC secret):
   ```powershell
   uv run --no-project python tools/simulator.py --title "Water leak" --priority critical --location "Gate 3"
   ```
   → the row appears instantly at the top of the dashboard (highlighted) with a toast, no refresh.
3. **Browser closed / offline mode:** click **Enable notifications** and allow them in Chrome.
   Close the tab (keep Chrome running), send another event → a Windows notification appears;
   clicking it opens `/dispatcher/events/<id>`.
4. Other source formats and safety checks:
   ```powershell
   uv run --no-project python tools/simulator.py --source scada-north   # external SCADA format
   uv run --no-project python tools/simulator.py --duplicate            # same event twice -> stored once
   uv run --no-project python tools/simulator.py --bad-signature        # 401
   ```
5. **Server down, no event lost:** stop the server (Ctrl+C in terminal 1), send events
   (agent still answers 202), check `http://127.0.0.1:8100/health` → `pending: N`.
   Start the server again → the agent delivers them within seconds and they appear in the UI.
6. Rest of the lifecycle: open an event → assign to a technician → log in as that technician
   (another browser profile / incognito) → start / request info / resolve / add a note → the
   dispatcher sees it live. Transfer to the other technician → both technicians are notified.

Also useful: Swagger UI at http://localhost:8000/docs (click **Authorize** and log in with a demo user).

## Tests

```powershell
cd server; uv run pytest      # 183 tests: state machine (full transition matrix) + API/notifications/outbox
cd agent;  uv run pytest      # 33 tests: HMAC, outbox durability, retry/backoff, dead letter, ingest API
cd client; npx ng test --watch=false   # 22 tests: realtime reconnect/resync, auth interceptor, guards, message routing
```

The server API tests run on in-memory SQLite and include the notification routing: an online
dispatcher receives `event.created` over the WebSocket; an offline one gets a Web Push with the deep
link; expired subscriptions are removed.

## Hosted demo (free tiers)

| Part | Where | Notes |
|---|---|---|
| UI | Vercel (`client/vercel.json`) | static Angular build; the server address is baked in at build time (`API_URL`) |
| Server | Render free web service (`render.yaml`, `server/Dockerfile`) | sleeps after 15 min idle - the first request takes ~50 s to wake it |
| Database | Azure SQL Database (free offer) | real SQL Server; created once in the portal, the app only migrates it (`DB_INIT_MODE=migrate`) |
| Agent | your machine | the agent belongs next to the sources; it forwards to the hosted server |

Running the agent locally against the hosted server is the intended topology (agent on site, server in
the cloud). It also shows the outbox at work: while the free server is waking up, events wait in the
agent's outbox and are delivered once it answers.

Setup (one time):

1. `cd server; uv run python ../tools/gen_deploy_env.py` → writes the git-ignored `deploy/render.env`
   (secrets + demo passwords) and `deploy/agent.cloud.env`.
2. **Azure SQL:** create a free-offer database; under *Networking* allow public access. Render's free
   plan has no fixed outbound IPs, so the demo allows all IPv4 addresses and relies on the SQL login +
   TLS (a production setup would use private networking).
3. **Render:** New → Blueprint → this repo. Paste `deploy/render.env` (with the Azure values filled in)
   into the service's Environment.
4. **Vercel:** New Project → this repo, *Root Directory* `client`, environment variable
   `API_URL=https://<service>.onrender.com`. Then set `CORS_ORIGINS=["https://<app>.vercel.app"]` on Render.
5. Agent → hosted server, then send events as usual:
   ```powershell
   cd agent; $env:AGENT_ENV_FILE="../deploy/agent.cloud.env"; uv run uvicorn agent.main:create_app --factory --port 8100
   uv run --no-project python tools/simulator.py --title "Hello from the field"
   ```

The hosted demo's passwords differ from the local defaults and are shared privately, not in this README.

## Troubleshooting

* **`uv` not found** right after installing → open a new terminal (PATH was updated).
* **Login fails / 500 on first run** → make sure `docker compose ps` shows the container `healthy`
  and you ran `uv run python -m app.cli init`.
* **No push notification** → push works only with `npm run start:pwa` (not `ng serve`), the browser
  must allow notifications for `localhost:4200`, and Chrome must be running (see ARCHITECTURE §5.2).
* Agent/simulator use `127.0.0.1` rather than `localhost`: on Windows `localhost` tries IPv6 first
  and adds ~2 s per connection when the server listens on IPv4 only.

## Use of AI tools

**Tools:** Claude Code (Anthropic Claude Opus model) as a pair programmer for planning, scaffolding,
code and docs; official docs for FastAPI, SQLAlchemy, Angular service worker, pywebpush and the
Web Push RFCs to verify behaviour.

**How I worked with it:** I set the requirements and made the architectural decisions (it proposed
options with trade-offs, I chose and asked for justification), then reviewed every file, ran it, and
had it explain anything I would need to defend. Nothing was accepted without running tests or the
real flow.

**Suggestions I changed or rejected:**

* **Stack:** the first plan proposed .NET + SignalR. I chose Python/FastAPI, which I can defend
  line by line; the architecture stayed the same.
* **Realtime:** Socket.IO was considered and rejected in favour of native WebSocket (no custom
  protocol); SSE rejected because `EventSource` can't send an auth header.
* **Retry library:** the plan used `tenacity` for agent retries. Rejected: in-memory retries are lost on
  restart. Retry state (`attempts`, `next_attempt_at`) is persisted in the outbox instead.
* **WebSocket auth:** token moved from the query string to the `Sec-WebSocket-Protocol` header so it
  never appears in access logs.

**Defects found in review / testing and fixed:**

* First draft of `FieldEvent.create()` had a placeholder hack for the initial history row → replaced
  by an explicit `CREATE` action that is never a legal transition (with a test).
* A repository method named `list` shadowed the builtin inside the class body → server failed to start
  (`'function' object is not subscriptable`) → renamed to `find`.
* Alembic's autogenerated migration referenced the custom `UtcDateTime` type without importing it →
  fixed in the migration and in the template.
* SQLAlchemy `String` maps to `VARCHAR` on SQL Server → Hebrew text would be corrupted → free-text
  columns changed to `Unicode` (`NVARCHAR`).
* Forwarder: a race could lose a wake-up signal (event delayed up to 5 s) and an outage could make it
  hit the dead server once per queued event → wake flag cleared before draining; global pause on outage.
  Both are covered by tests.
* All unique-constraint errors were first treated as "duplicate" → narrowed to PK/unique violations
  only, so an FK error isn't silently reported as a duplicate.
* Windows `localhost` → IPv6 first → ~2 s delay per request → service-to-service URLs use `127.0.0.1`.
* TypeScript discriminated union with a union-typed `type` field broke narrowing → one member per type.
* Server Docker image: `apt-get autoremove` (after removing curl) also removed `libgssapi-krb5-2`, which the
  ODBC driver needs but does not declare → "Can't open lib … file not found" at startup. Found with `ldd`;
  the library is now installed explicitly.
* The first version notified users *after* commit from memory — a crash in between lost the
  notification. Replaced by a transactional outbox table (same pattern as the agent).
