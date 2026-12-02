"""Durable store-and-forward queue (the "outbox") on local disk, using SQLite.

Contract: an event is written here - and fsync'ed - BEFORE the source gets 202 Accepted.
From that moment the agent owns delivery. If the server is down, the network is cut, or the agent
itself restarts, the row is still on disk and the forwarder keeps retrying.

Why SQLite and not an in-memory queue / a broker:
  * in-memory: lost on crash or restart - violates "the event must not be lost"
  * RabbitMQ/Kafka next to every agent: strong, but another service to run and secure per site
  * SQLite: one file, transactional, survives power loss with synchronous=FULL, zero ops
"""

import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from field_events_contracts import EventEnvelope

_SCHEMA = """
CREATE TABLE IF NOT EXISTS outbox (
    event_id        TEXT PRIMARY KEY,           -- idempotency key: a repeated event is ignored
    payload         TEXT NOT NULL,              -- the EventEnvelope as JSON
    state           TEXT NOT NULL DEFAULT 'pending' CHECK (state IN ('pending', 'sent', 'dead')),
    attempts        INTEGER NOT NULL DEFAULT 0,
    next_attempt_at REAL NOT NULL,
    created_at      REAL NOT NULL,
    sent_at         REAL,
    last_error      TEXT
);
CREATE INDEX IF NOT EXISTS ix_outbox_due ON outbox (state, next_attempt_at);
"""


@dataclass(frozen=True, slots=True)
class OutboxItem:
    event_id: str
    envelope: EventEnvelope
    attempts: int


class SqliteOutbox:
    def __init__(self, path: str):
        self._path = path
        self._lock = threading.Lock()  # one writer at a time; calls come from several threads
        with self._connect() as db:
            db.executescript(_SCHEMA)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self._path, timeout=10, isolation_level=None)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=FULL")  # fsync on commit: durable once enqueue() returns
            yield db
        finally:
            db.close()

    def enqueue(self, envelope: EventEnvelope) -> bool:
        """Persist the event. Returns False if it was already queued (duplicate from the source)."""
        now = time.time()
        with self._lock, self._connect() as db:
            cur = db.execute(
                "INSERT OR IGNORE INTO outbox (event_id, payload, next_attempt_at, created_at) VALUES (?, ?, ?, ?)",
                (str(envelope.event_id), envelope.model_dump_json(), now, now),
            )
            return cur.rowcount == 1

    def due(self, limit: int = 50, now: float | None = None) -> list[OutboxItem]:
        now = now if now is not None else time.time()
        with self._connect() as db:
            rows = db.execute(
                "SELECT event_id, payload, attempts FROM outbox WHERE state = 'pending' AND next_attempt_at <= ? "
                "ORDER BY created_at LIMIT ?",
                (now, limit),
            ).fetchall()
        return [OutboxItem(r[0], EventEnvelope.model_validate_json(r[1]), r[2]) for r in rows]

    def next_due_at(self) -> float | None:
        with self._connect() as db:
            row = db.execute("SELECT MIN(next_attempt_at) FROM outbox WHERE state = 'pending'").fetchone()
        return row[0]

    def mark_sent(self, event_id: str) -> None:
        self._update("UPDATE outbox SET state='sent', sent_at=?, last_error=NULL WHERE event_id=?",
                     (time.time(), event_id))

    def mark_retry(self, event_id: str, error: str, next_attempt_at: float) -> None:
        self._update("UPDATE outbox SET attempts=attempts+1, last_error=?, next_attempt_at=? WHERE event_id=?",
                     (error[:500], next_attempt_at, event_id))

    def mark_dead(self, event_id: str, error: str) -> None:
        """Poison message: the server rejected it as invalid. Kept for inspection, never retried."""
        self._update("UPDATE outbox SET state='dead', attempts=attempts+1, last_error=? WHERE event_id=?",
                     (error[:500], event_id))

    def purge_sent(self, older_than_seconds: float) -> int:
        with self._lock, self._connect() as db:
            return db.execute("DELETE FROM outbox WHERE state='sent' AND sent_at < ?",
                              (time.time() - older_than_seconds,)).rowcount

    def stats(self) -> dict[str, int]:
        with self._connect() as db:
            counts = dict(db.execute("SELECT state, COUNT(*) FROM outbox GROUP BY state").fetchall())
        return {s: counts.get(s, 0) for s in ("pending", "sent", "dead")}

    def _update(self, sql: str, params: tuple) -> None:
        with self._lock, self._connect() as db:
            db.execute(sql, params)
