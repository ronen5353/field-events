# Field Event Management System — Architecture

> Scope of this document: the decisions, the boundaries between components, and *why* each choice
> was made over its alternatives. Diagrams are Mermaid (rendered by GitHub / VS Code).

## 1. Overview

Field teams receive events from sensors, external systems and manual reports. The system moves each
event from the moment it enters until it is closed, with realtime communication between the
**dispatcher** and the **technician** in the field.

Key characteristic that drives many decisions: **events are small** (a title, short description,
source, location). The system moves *short messages in realtime*, not files or large volumes.
So we optimise for **reliability, latency and simplicity**, not throughput.

```mermaid
flowchart LR
    subgraph Sources["External sources"]
        S1[Sensor gateway<br/>generic JSON]
        S2[SCADA system<br/>own alarm format]
        S3[Manual hotline]
        S4[MQTT / polling<br/>skeleton]
    end

    subgraph Agent["Agent (Python, FastAPI + asyncio)"]
        IN[POST /ingest/source_id<br/>HMAC verify]
        AD[Source adapters<br/>normalize]
        OB[(Outbox<br/>SQLite, fsync)]
        FW[Forwarder<br/>retry + backoff]
        IN --> AD --> OB --> FW
    end

    subgraph Server["Central server (Python, FastAPI)"]
        API[REST API<br/>JWT + roles]
        ING[Ingest endpoint<br/>agent token, idempotent]
        DOM[Domain<br/>state machine]
        HUB[Notification hub]
        WS[WebSocket<br/>connection manager<br/>= presence]
        PUSH[Web Push sender<br/>VAPID]
        ING --> DOM
        API --> DOM
        DOM --> HUB
        HUB -->|user online| WS
        HUB -->|user offline| PUSH
    end

    DB[(SQL Server)]
    PS[Browser push service<br/>FCM / Mozilla / WNS]

    subgraph Clients["Angular client (PWA)"]
        DISP[Dispatcher UI]
        TECH[Technician UI]
        SW[Service worker]
    end

    S1 & S2 & S3 -->|HTTPS + HMAC| IN
    S4 -.-> AD
    FW -->|HTTPS + agent token| ING
    DOM <--> DB
    API <-->|HTTPS REST| DISP & TECH
    WS -->|WSS| DISP & TECH
    PUSH -->|encrypted push| PS --> SW
```

| Component | Responsibility | Does NOT do |
|---|---|---|
| **Agent** | Receive events from many sources, authenticate each source, translate formats, store durably, deliver to the server | Business logic, users, lifecycle |
| **Server** | Lifecycle (state machine), authorization, persistence + history, deciding who to notify and how | Talk to sources directly; know any source format |
| **Client** | Separate UIs per role, live updates, receiving push when closed | Enforce rules (it only reflects `allowed_actions` from the server) |
| **SQL Server** | System of record: events, history, notes, users, push subscriptions | — |

The contract between the agent and the server is one versioned model, `EventEnvelope`
(`contracts/`), imported by both sides, so validation is identical on both ends.

---

## 2. Technology choices

| Area | Choice | Alternatives considered | Why |
|---|---|---|---|
| Backend language | **Python 3.13 + FastAPI** | .NET 8/10 (ASP.NET Core) | The assignment allows both. I know the Python stack well and can defend every line of it. FastAPI gives typed validation (Pydantic), OpenAPI/Swagger, WebSockets and async out of the box. .NET + SignalR would have been an equally valid choice. |
| Agent technology | **Python FastAPI + asyncio, same process for receiving and forwarding** | (a) .NET Worker Service, (b) Node.js, (c) off-the-shelf collector (Fluent Bit / Logstash / NiFi) | (a)/(b) are equivalent technically, but one language for agent and server means the contract is shared code, not a copy. (c) is strong at log shipping but per-source HMAC auth, format adapters and idempotency would be plugin work in a foreign ecosystem. |
| Agent → server channel | **HTTPS REST + agent bearer token** | gRPC, message broker (RabbitMQ / Kafka / Azure Service Bus), WebSocket/SignalR | Small, low-volume messages: REST is simple, debuggable, firewall/proxy friendly. Durability comes from the agent's local outbox, so a broker's main benefit is already covered without operating one more system. gRPC streaming is not needed. **Upgrade path:** if volume grows or several consumers need the events, put a broker between the agent and the server; the agent's forwarder is the only class that changes. |
| ORM / migrations | SQLAlchemy 2 + Alembic | raw SQL, Django ORM | Standard for SQL Server in Python; explicit migrations reviewed by hand (one autogen bug was caught this way — see AI section). |
| Realtime (browser open) | **Native WebSocket** (FastAPI/Starlette) | Socket.IO, Server-Sent Events, long polling | Server → client only; client actions go over REST. Native WS has no extra protocol or dependency, and rooms/presence are ~80 lines I fully control. Socket.IO adds rooms and reconnect for free but is a custom protocol and a heavy dependency on both sides. SSE is attractive (auto-reconnect, `Last-Event-ID`), but `EventSource` cannot send an `Authorization` header and is one-way if we later need acks. |
| Notifications (browser closed) | **Web Push (RFC 8030) + VAPID + Angular service worker** | Polling, email/SMS, native app + FCM/APNs | The only browser standard that wakes a closed page. See §5 for its limits. |
| State machine | **Hand-written transition table** | `transitions` / `python-statemachine` libraries | 14 rules in one dict are easier to read, review and test than library callbacks; no hidden behaviour. |
| Auth | **JWT (HS256) issued by the server, argon2id passwords** | Sessions + cookies, OIDC IdP (Keycloak / Entra ID) | Stateless tokens work the same for REST and the WebSocket handshake. Production: OIDC (see §6). |
| Client | **Angular 22**, standalone components, signals | — | Required. Signals keep realtime updates simple (no manual change detection). |

---

## 3. The Agent

### 3.1 How sources reach the agent

```mermaid
sequenceDiagram
    autonumber
    participant Src as Source (sensor / SCADA)
    participant Ag as Agent /ingest/{source_id}
    participant Ad as Adapter
    participant Ob as Outbox (SQLite)
    participant Fw as Forwarder
    participant Sv as Server /api/ingest/events
    participant DB as SQL Server
    participant Hub as Notification hub
    participant D as Dispatcher browser

    Src->>Ag: POST body + X-Timestamp + X-Signature (HMAC)
    Ag->>Ag: verify signature, timestamp window, size
    Ag->>Ad: normalize(source payload)
    Ad-->>Ag: NormalizedEvent
    Ag->>Ob: INSERT OR IGNORE (event_id = uuid5(source, external_id)), fsync
    Ag-->>Src: 202 Accepted {event_id}
    Note over Ag,Src: from here the agent owns delivery
    Fw->>Ob: due items
    Fw->>Sv: POST EventEnvelope (Bearer agent token)
    Sv->>DB: INSERT event + history(create) — PK = event_id
    Sv-->>Fw: 201 (or 200 duplicate)
    Fw->>Ob: mark sent
    Sv->>Hub: publish event.created (after commit)
    Hub->>D: WebSocket message (online) / Web Push (offline)
```

* **Push sources** (webhooks) call `POST /ingest/{source_id}`.
* **Polling sources** (MQTT, REST polling, file drop) run as supervised background tasks inside the
  agent and call `emit()`; the simulated sensor is a working example, MQTT is a documented skeleton.

### 3.2 Extensibility — adding a source

`agent/agent/sources/` is a plugin registry. A new source is:

1. one class with `@register("type-name")` implementing either `normalize(payload)` (push) or
   `async run(emit)` (polling);
2. one entry in `sources.json` (`id`, `type`, `secret`, options).

Signature checking, outbox, retries and forwarding are shared — the adapter only translates.
`scada_alarm.py` shows the important case: integrating an *external* system **as-is**, mapping its
`severity 1–4` and its own field names, instead of asking it to change.

### 3.3 Authenticating each source

HMAC-SHA256 request signing (the scheme used by GitHub / Stripe webhooks):
`X-Signature = sha256=HMAC(secret_of_source, f"{timestamp}." + raw_body)`.

* **Authenticity** — only the holder of that source's secret can sign. Secrets are per source, so a
  leaked secret affects one source and can be rotated alone.
* **Integrity** — any change to the body breaks the signature.
* **Replay protection** — the timestamp is signed and must be within ±5 min; a replay inside the
  window yields the same deterministic `event_id` and is deduplicated.
* Unknown source and bad signature return the **same** 401, so source ids can't be enumerated.
* Bodies over 64 KB are rejected before parsing (events are small by definition).

Alternatives: a plain API key (no integrity, replayable as-is); **mTLS** (strongest, needs a PKI and
per-device certificates — the recommended path for hardware sensors and the MQTT source);
OAuth2 client credentials (requires every source to integrate with an IdP).

### 3.4 When the server is unavailable — no event is lost

* The event is written to the **SQLite outbox with `synchronous=FULL`** (fsync) *before* the source
  gets `202`. Agent crash or restart → the row is still on disk.
* The forwarder retries with **exponential backoff + jitter** (1 s → 60 s cap); the retry time is
  persisted in the outbox, so it also survives restarts.
* On a connection failure the whole forwarder **pauses** (global backoff) instead of trying every
  queued event against a dead server.
* `400/409/422` → **dead letter** (the event itself is invalid; retrying can't help; kept for
  inspection). `401/403` → retried — a config error must never cause data loss.
* **At-least-once + idempotent ingest** (event_id is the primary key on the server) = stored exactly
  once, even if the server's `201` is lost and we re-send.
* `GET /health` on the agent shows `pending / sent / dead` counts and `server_reachable`.

Why SQLite: an in-memory queue loses data on crash; a broker next to every agent is another service
to install, secure and monitor at every site. SQLite is one transactional file with zero operations.

Limit: if the **agent's host** is down, sources must retry (that is the source's responsibility; a
`202` was never returned). For high availability, run two agents behind a load balancer — the
deterministic `event_id` makes duplicates across agents harmless.

---

## 4. Event lifecycle — state machine

```mermaid
stateDiagram-v2
    [*] --> new : create (agent ingest)
    new --> assigned : assign [D]
    new --> cancelled : cancel [D]
    assigned --> in_progress : start [T]
    assigned --> assigned : transfer [D]
    in_progress --> waiting_for_info : request_info [T]
    waiting_for_info --> in_progress : resume [T]
    in_progress --> resolved : resolve [T]
    in_progress --> assigned : transfer [D]
    waiting_for_info --> assigned : transfer [D]
    resolved --> closed : close [D]
    resolved --> in_progress : reopen [D]
    assigned --> cancelled : cancel [D]
    in_progress --> cancelled : cancel [D]
    waiting_for_info --> cancelled : cancel [D]
    closed --> [*]
    cancelled --> [*]
```
`[D]` dispatcher only, `[T]` only the technician the event is assigned to.

Design decisions (`server/app/domain/`):

1. **Callers request an action, not a target status.** The table `(status, action) → (new status,
   allowed roles)` is the single source of truth; any pair not in it is illegal (`409`).
2. **Authorization of lifecycle changes lives in the domain**: role per transition + ownership
   (technician actions only by the assignee, `403`). A new endpoint cannot forget the check.
3. **Illegal is checked before permission** — an impossible move is `409` for everyone.
4. **Transfer resets to `assigned`** — the new technician starts fresh; the previous one loses access
   immediately and both are notified.
5. **`close` only after `resolved`** — "stopped without resolution" is `cancel`, keeping reports honest.
6. **Priority is not a state** — separate dispatcher-only operation.
7. **Atomic** — `apply()` validates everything before mutating; a failed action leaves no trace.
8. **Every change is a history row** (action, from, to, by, at, technician, reason); history is
   append-only and shown in the UI.
9. **Optimistic concurrency** — `version` column (`UPDATE … WHERE version = :v`); concurrent edits
   produce `409` instead of a silent overwrite.

Tests: `server/tests/domain/test_state_machine.py` — the full 7 × 10 status/action matrix for both
roles, an independently written copy of the rules (so an accidental edit to the table fails), ownership,
transfer from every allowed state, atomicity on failure, history chaining.

---

## 5. Realtime and notifications

### 5.1 Two modes, one decision point

```mermaid
flowchart TD
    UC["Use case: change + uow.outbox.add(notification)"] --> TX[(ONE transaction<br/>events + history + notification_outbox)]
    TX -->|after commit| W["hub.wake()"]
    W --> H[Hub reads undelivered outbox rows<br/>also on startup and every 5 s]
    H --> R{For each recipient:<br/>open WebSocket?}
    R --> M[mark row delivered]
    R -->|yes| WS[Send over WebSocket<br/>UI updates instantly]
    R -->|no, and notification has push content| WP[Web Push to every stored<br/>subscription of the user]
    WP --> G{push service replies 404/410?}
    G -->|yes| DEL[delete subscription]
```

* **Transactional outbox (no lost notifications):** a use case never sends anything itself. It adds
  the notification to `notification_outbox` **in the same DB transaction** as the change. Rolled back
  → nobody is told; committed → it *will* be delivered, even if the server crashes right after the
  commit (the hub drains undelivered rows on startup). The unit of work wakes the hub after commit,
  so latency stays in milliseconds. Delivery is at-least-once: messages mean "this changed — refresh",
  and repeated pushes replace each other (same `tag`), so duplicates are harmless. A row that fails 5
  times is parked (marked with its error) so it cannot block the queue. Ephemeral presence messages
  skip the table on purpose — replaying a stale "tech went offline" after a restart would be wrong.
  This is the same pattern the agent uses towards the server: both hops now have a durable outbox.
* **How the server knows the mode:** presence = "the user has ≥ 1 open WebSocket". The
  `ConnectionManager` counts sockets per user (several tabs/devices are fine). Dead connections are
  detected by WebSocket ping/pong (uvicorn, 20 s), so a crashed laptop goes offline by itself.
* **How the switch happens:** there is no stored "mode" that could go stale. The decision is taken
  **per recipient at delivery time**, by whether the WebSocket send actually reached them. Closing
  the last tab switches that user to push for the very next notification; reopening switches back.
* **Mode A (online):** the WebSocket message carries a small event summary; screens re-fetch details
  over REST. After every *re*connect the client re-syncs over REST, because the socket does not
  replay missed messages — this keeps the UI correct even though the socket is best-effort.
* **Mode B (offline):** Web Push. The browser created a subscription bound to our **VAPID public
  key**; the server stores it in `push_subscriptions` (one row per browser/device, keyed by the
  unique endpoint URL). The payload is encrypted end-to-end (RFC 8291) — the push service can't read
  it. Angular's service worker shows the notification; **clicking it opens or focuses the app at the
  deep link** (`/dispatcher/events/{id}`) via `onActionClick: navigateLastFocusedOrOpen`.
* **Tab open but hidden:** the user is online for the server (no push), so the client itself shows a
  local OS notification through the same service worker when `document.hidden`.
* **Subscriptions follow the user:** re-sent after login, deleted on logout (shared computers).
* **Who gets what:** new event → all dispatchers (push). Assign/transfer → new technician (push) +
  previous technician (push) + dispatcher screens (realtime only). Technician status change or note
  → dispatchers (push). Presence changes → dispatcher screens (realtime only).

Implemented end-to-end for the required flow (new event → dispatcher, both modes). The same
mechanism already delivers assign/transfer/note notifications; the technician-side push is wired but
was verified less extensively.

### 5.2 Limits stated honestly

* **"Browser completely closed"**: Web Push wakes the service worker only if the browser process is
  running in the background (Chrome on Windows does this by default: "Continue running background
  apps"). If the browser is fully quit, the push service holds the message (TTL 1 h) and delivers it
  on next start. A hard guarantee for a field technician means a **native/PWA-installed app with
  FCM/APNs** — the server side (`PushSender` port) stays the same.
* **Single server process:** connections and presence live in memory. Correct for one process.
  Scale-out: Redis pub/sub as the fan-out backplane + a Redis set for presence, behind the same
  `PresenceTracker` / hub interfaces.
* **Multiple server instances and the outbox:** today one hub per process reads the table. With several
  instances, rows must be claimed atomically (`UPDATE … OUTPUT … WITH (UPDLOCK, READPAST)`) so two
  instances don't deliver the same row, and fan-out needs the Redis backplane above.

---

## 6. Security

| Channel / concern | Mechanism |
|---|---|
| Source → Agent | HTTPS + per-source HMAC signature with timestamp (§3.3) |
| Agent → Server | HTTPS + agent bearer token (constant-time compare). Prod: mTLS or OAuth2 client credentials |
| Browser → Server (REST) | HTTPS + JWT bearer (`Authorization` header) |
| Browser ← Server (realtime) | WSS; JWT sent in the `Sec-WebSocket-Protocol` header, **not the URL** (URLs end up in access logs) |
| Server → Browser (push) | Payload encrypted per subscription (RFC 8291, aes128gcm); server identified by VAPID (RFC 8292) |
| Server → SQL Server | `Encrypt=yes` (TDS over TLS). Dev container uses a self-signed cert, hence `TrustServerCertificate=yes` in dev only |
| Passwords | argon2id; login is constant-time for unknown users (no username enumeration) |
| Authorization | Role checks in FastAPI dependencies **and** ownership/lifecycle checks in the domain. Technician queries are filtered *in SQL*. Another technician's event returns 404 (not 403) to avoid leaking ids. The client's route guards are UX only. |
| Secrets | Never committed; generated per machine by `tools/dev_setup.py` into git-ignored files |

**Local dev runs on plain HTTP/WS on `localhost`** (browsers treat localhost as a secure context, so
service workers and push work). Production: TLS termination at a reverse proxy (nginx / ingress)
with real certificates for every hop, `TrustServerCertificate=no`, HSTS.

Production hardening not done here: OIDC IdP with short access tokens + refresh tokens (revocation),
token in an httpOnly cookie instead of `localStorage` (needs CSRF protection and cookie auth on the WS),
rate limiting on login and ingest, a least-privilege DB login instead of `sa`, secrets in a vault/KMS.

---

## 7. Data model

```mermaid
erDiagram
    users ||--o{ events : "assigned_technician_id"
    users ||--o{ event_status_history : "changed_by"
    users ||--o{ event_notes : "author_id"
    users ||--o{ push_subscriptions : "user_id"
    users ||--o{ assignment_requests : "technician_id"
    events ||--o{ event_status_history : "event_id"
    events ||--o{ event_notes : "event_id"
    events ||--o{ assignment_requests : "event_id"

    users {
        int id PK
        varchar username UK
        nvarchar display_name
        varchar password_hash "argon2id"
        varchar role "dispatcher | technician"
        bit is_active
    }
    events {
        uniqueidentifier id PK "= idempotency key from agent"
        varchar source_id
        varchar external_id
        nvarchar title
        nvarchar description
        nvarchar location
        varchar priority
        varchar status
        int assigned_technician_id FK
        datetime2 occurred_at "UTC"
        datetime2 received_at "UTC"
        datetime2 updated_at
        int version "optimistic lock"
    }
    event_status_history {
        bigint id PK
        uniqueidentifier event_id FK
        varchar action
        varchar from_status
        varchar to_status
        int changed_by FK "NULL = system"
        datetime2 changed_at
        int technician_id
        nvarchar reason
    }
    event_notes {
        bigint id PK
        uniqueidentifier event_id FK
        int author_id FK
        nvarchar body
        datetime2 created_at
    }
    push_subscriptions {
        int id PK
        int user_id FK
        varchar endpoint UK "one row per browser/device"
        varchar p256dh
        varchar auth
    }
    assignment_requests {
        int id PK "skeleton"
        uniqueidentifier event_id FK
        int technician_id FK
        varchar status "pending|approved|rejected"
    }
```

Notes: free text is `NVARCHAR` (Hebrew), identifiers/enums are `VARCHAR`. All times are stored as UTC
`DATETIME2`; local time is a UI concern. Assignment history needs no separate table — every
assign/transfer row in `event_status_history` carries `technician_id`. Indexes: `events(status)`,
`events(assigned_technician_id, status)` (the technician's "my events" query), FK indexes on children.

---

## 8. Behaviour when a component is unavailable

| Down | What happens | Data lost? |
|---|---|---|
| **Server** | Agent keeps accepting (202) into the outbox, forwarder backs off and drains when the server returns. Browsers show "disconnected" and reconnect with backoff, then re-sync over REST. | No |
| **SQL Server** | Server returns 5xx; agent treats it as transient and retries; UI actions fail with an error message. | No |
| **Agent** | Sources get connection errors and must retry (no 202 was given). Run 2 agents for HA. | No, if sources retry |
| **Network agent ↔ server** | Same as "server down" from the agent's view. | No |
| **Browser push service** | Push fails and is logged; realtime still works; subscription kept unless 404/410. | Notification only |
| **Client offline / closed** | Push delivers when possible; on reopen the UI loads current state over REST. | No |
| **Server crash between commit and notify** | The notification is already a committed row in `notification_outbox`; the hub delivers it on restart (§5.1). | No |

---

## 9. Code organisation

```
contracts/   EventEnvelope — the wire contract shared by agent and server
agent/agent/ main.py (wiring), security.py (HMAC), sources/ (plugins), outbox.py, forwarder.py
server/app/
  domain/          enums, state_machine.py, models.py (FieldEvent aggregate) — no framework imports
  application/     event_service.py (use cases), ports.py (Protocols), notifications.py
  infrastructure/  db/ (SQLAlchemy, repositories, UoW), realtime/, push/, notification_hub.py, security.py
  api/             routers/, deps.py (auth), schemas.py (HTTP models)
client/src/app/
  core/            auth, api, realtime (WebSocket), push, toasts, guards, models
  features/        login/, dispatcher/, technician/, events/ (shared detail screen)
```

Dependencies point inwards: `api → application → domain`; `infrastructure` implements
`application/ports.py`. Use cases depend on Protocols (`UnitOfWork`, `NotificationPublisher`,
`PushSender`, `PresenceTracker`), so storage or delivery technology can change without touching them,
and the API tests swap in SQLite and a fake push sender.

**Implemented vs skeleton**

| Implemented and tested | Skeleton (structure, interfaces, stubs) |
|---|---|
| Source → agent (HMAC) → outbox → server → DB → dispatcher realtime + Web Push with deep link | MQTT source (`mqtt_stub.py`, documented plan) |
| State machine + history + server-side authorization | Redis backplane for multi-instance (designed, §5.2) |
| Assign / transfer / status changes / notes / priority with notifications | Offline mode for technicians (§10, design only) |
| Presence (online/offline) dashboard | |
| Technician requests a free event → dispatchers notified → approval is the normal ASSIGN (requests resolved in the same transaction) | |

**Assignment requests — design note.** A request never changes the event: assignment stays a
dispatcher decision made through the state machine's `assign`, which also closes all pending
requests for that event in the same transaction (the assignee's → `approved`, others → `rejected`).
Technicians may *view* free (`new`) events to decide, but cannot act on them or add notes; once the
event is taken it disappears from their view (404). The "available" list updates live through a
realtime-only `event.pool_changed` message to technicians.

---

## 10. Bonus — technician offline mode (design only)

**What is stored locally (IndexedDB, via a small wrapper such as Dexie):**
the technician's assigned events with their `version`, history and notes (a few KB each), a
**pending-actions queue**, and the reference data the screens need (technician names, allowed
actions computed at last sync). The Angular service worker already caches the app shell, so the app
opens with no network.

**Recording actions offline:** every action (start, resolve, note…) is applied optimistically to the
local copy and appended to the queue as `{client_action_id (UUID), event_id, action, payload,
base_version, performed_at}`. The UI marks those items as "pending sync".

**Sync on reconnect** (online event / Background Sync API / app start): replay the queue **in order**
to a new endpoint `POST /api/sync/actions`. The server processes each action through the *same*
state machine and records `performed_at` from the device. `client_action_id` is stored with a unique
index, so a replay after a dropped response is idempotent (the same idea as the agent's `event_id`).
After the queue, the client pulls a fresh snapshot of its events.

**Conflicts** (the event also changed on the server meanwhile — `base_version` ≠ current `version`):

* **Notes** — append-only, never conflict: always accepted.
* **Status actions** — re-validated against the *current* server state:
  * still legal and still assigned to this technician (e.g. dispatcher only changed priority) →
    applied; history shows both changes in order;
  * no longer legal (e.g. the dispatcher cancelled or transferred the event) → **rejected**,
    returned in the sync response as a conflict; the client shows it to the technician, keeps their
    note text, and the dispatcher is notified so a human decides.
* Rule of thumb: **the server's state machine is the arbiter**, the dispatcher's decisions win over
  stale field actions, and no field input is silently discarded.

What changes: client (IndexedDB store, queue, sync service, conflict UI), server (sync endpoint,
`client_action_id` column/index, `performed_at` vs `recorded_at` in history), and the SW (Background Sync).

---

## 11. Use of AI tools

See the **"Use of AI tools"** section in the [README](../README.md#use-of-ai-tools).
