# Field Event Management System

Realtime management of field events: **sources → Agent → Server → SQL Server → Dispatcher / Technician**.
Home assignment: Software Developer, level D. Stack: **Python 3.13 (FastAPI) · SQL Server 2022 ·
Angular 22 (PWA) · WebSocket + Web Push**.

## Documents

| Document | What it contains |
|---|---|
| **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)** | The architecture document: diagrams, every component, the Agent in detail, state machine, data model (ERD), security, behaviour when a component is down, trade-offs and rejected alternatives, the Offline bonus, use of AI |
| **[docs/Field-Events-Architecture-HE.pdf](docs/Field-Events-Architecture-HE.pdf)** | The same design in Hebrew (PDF, 16 pages): decisions, diagrams, implementation summary and how to run the demo |
| This README | How to run, the demo flow, tests, and where each requirement of the assignment is implemented |
| Swagger UI | http://localhost:8000/docs once the server runs (the full API; log in with **Authorize**) |

## The assignment at a glance

### Required deliverables (section 7)

| Deliverable | Status | Where |
|---|---|---|
| A. Architecture document | Done | `docs/ARCHITECTURE.md` (English), `docs/Field-Events-Architecture-HE.pdf` (Hebrew) |
| B. Full E2E flow: source → Agent → Server → DB → dispatcher realtime alert | Implemented and tested | [Demo](#demo-the-required-end-to-end-flow), steps 1–5 |
| C. Skeleton for the rest of the system | Done; most of it is implemented beyond a skeleton | [Implemented vs skeleton](#implemented-vs-skeleton) |
| Organised Git repository | Done | [Repository layout](#repository-layout) |
| README with run instructions | Done | this file |
| All projects build and run without errors | Done | Docker Compose, or three local processes |
| At least unit tests for the State Machine | Done: full transition matrix; 238 tests in total | [Tests](#tests) |
| Bonus: Offline mode (theory only) | Done | ARCHITECTURE §10 |

### Requirements → implementation

| Requirement (assignment section) | How it is met | Code / doc |
|---|---|---|
| **Agent**: standalone service running continuously (2A) | FastAPI + asyncio service: an HTTP ingest endpoint for push sources, supervised polling source plugins, a background forwarder | `agent/agent/main.py`, ARCH §3 |
| How the agent is exposed to sources | `POST /ingest/{source_id}` for webhooks; polling plugins for SCADA, simulated sensor, MQTT (stub) | `agent/agent/sources/`, ARCH §3.1 |
| Agent → server channel, and why | HTTPS REST + agent bearer token; at-least-once delivery with an idempotent server (deterministic `event_id`) | `agent/agent/forwarder.py`, ARCH §2 |
| At least two alternatives for the agent | .NET Worker Service, Node.js, an off-the-shelf collector (Fluent Bit / NiFi); for the channel: gRPC, a message broker, WebSocket | ARCH §2 |
| Authenticating each source | Per-source HMAC-SHA256 over timestamp + body, replay window, constant-time compare, identical 401s | `agent/agent/security.py`, ARCH §3.3 |
| Server unavailable: no event is lost | Durable SQLite outbox (WAL, `synchronous=FULL`) written before the 202; retry with backoff + jitter; dead letter for rejected events | `agent/agent/outbox.py`, ARCH §3.4 |
| Adding a new source easily | Same format: one entry in `sources.json`. New format: one small adapter class registered by name | `agent/agent/sources/`, ARCH §3.2 |
| **Server**: state machine per event (2B, 5) | Transition table `(status, action) → (new status, roles)`; anything not in it → 409; each change stored with time and user | `server/app/domain/state_machine.py`, ARCH §4 |
| Permissions, server-side (2B, 6) | JWT + role checks in API dependencies **and** ownership checks in the domain; technician queries filtered in SQL | `server/app/api/deps.py`, `server/app/application/event_service.py` |
| Notify the technician on assignment, online or not | WebSocket if connected, otherwise Web Push, decided at delivery time; transactional notification outbox | `server/app/infrastructure/notification_hub.py`, ARCH §5 |
| Technicians with online/offline status in realtime | Presence = open WebSocket connections; changes pushed to dispatchers | `server/app/infrastructure/realtime/connection_manager.py` |
| Events assigned to each technician | Dispatcher dashboard per technician; the technician's "My events" | `client/src/app/features/` |
| Transfer between technicians, both sides updated | `transfer` action; old technician, new technician and dispatchers are notified | `server/app/application/event_service.py` (`perform_action`) |
| All data and history in the DB | SQL Server via SQLAlchemy + Alembic: events, status history, notes, assignment requests, push subscriptions, notification outbox | `server/app/infrastructure/db/`, ARCH §7 (ERD) |
| **UI**: a separate interface per user type, realtime (2C, 3) | Dispatcher dashboard and technician screens, role route guards, live updates and toasts | `client/src/app/` |
| Dispatcher: all active events, alert on every new one even with the browser closed | `event.created` over WebSocket; Web Push with a deep link when offline | `features/dispatcher/dashboard.ts`, [Demo](#demo-the-required-end-to-end-flow) |
| Dispatcher: assign, transfer, close, set priority; alerted on technician updates | Event detail screen; technician status changes and notes notify dispatchers | `features/events/event-detail.ts` |
| Technician: only own events, status updates, request a free event, notes | Server-side filtering; `start / request_info / resume / resolve`; "Request" on available events; notes | `features/technician/my-events.ts`, `features/events/event-detail.ts` |
| Realtime: online vs. browser closed (4) | WebSocket when connected; Web Push (VAPID) through the Angular service worker when not; clicking opens the event | ARCH §5 |
| How the server knows each user's mode; switching modes; storing subscriptions | Registry of open sockets; channel chosen per notification at delivery; `push_subscriptions` table per user and device | ARCH §5.1 |
| Status history shown in the UI (5) | History timeline on the event detail screen | `features/events/event-detail.ts` |
| Encryption on all channels (6) | Designed per hop: TLS everywhere, encrypted Web Push payloads (RFC 8291), `Encrypt=yes` to SQL Server. The local demo runs on `localhost` | ARCH §6 |

### Implemented vs skeleton

The assignment requires one flow end-to-end and a skeleton for the rest. Most of the rest was
implemented and tested anyway, because it reuses the same infrastructure:

| Implemented and tested | Skeleton / design only |
|---|---|
| Source → agent (HMAC) → outbox → server → DB → dispatcher realtime + Web Push with deep link | MQTT source (`mqtt_stub.py`: interface + documented plan) |
| State machine + history + server-side authorization | Multi-instance realtime (Redis backplane, ARCH §5.2) |
| Assign / transfer / status changes / notes / priority, with notifications | Technician Offline mode (bonus, ARCH §10) |
| Presence dashboard; technician requests for free events | Production hardening listed in ARCH §6 (OIDC, rate limiting, secrets vault) |

## Repository layout

```
contracts/   shared wire contract (EventEnvelope), used by agent and server
agent/       event collection agent  (port 8100)
server/      central server          (port 8000, Swagger at /docs)
             app/domain → app/application → app/infrastructure + app/api  (layered, ports as Protocols)
client/      Angular UI              (port 4200)
tools/       dev_setup.py (secrets), simulator.py (external source)
docs/        ARCHITECTURE.md, Field-Events-Architecture-HE.pdf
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
