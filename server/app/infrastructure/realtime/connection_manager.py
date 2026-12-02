"""Live WebSocket connections, grouped by user and role. Also the source of truth for presence.

A user is "online" while they have at least one open socket (several tabs/devices = several sockets).
Dead connections are detected by uvicorn's WebSocket ping/pong (every 20s by default), which closes
the socket and triggers disconnect() - so presence does not stay "online" after a crash or lost network.

Scope: in-process memory. Correct for ONE server process. Running several workers/instances needs a
shared backplane (Redis pub/sub for fan-out + Redis set for presence) behind the same interface.
"""

import asyncio
import json
import logging
from collections import defaultdict

from fastapi import WebSocket

from app.domain.enums import Role
from app.domain.models import Actor

log = logging.getLogger(__name__)


class ConnectionManager:
    def __init__(self) -> None:
        self._by_user: dict[int, set[WebSocket]] = defaultdict(set)
        self._role_of: dict[int, Role] = {}

    async def connect(self, ws: WebSocket, actor: Actor) -> bool:
        """Register an accepted socket. Returns True if the user just came online (first socket)."""
        first = not self._by_user[actor.user_id]
        self._by_user[actor.user_id].add(ws)
        self._role_of[actor.user_id] = actor.role
        return first

    def disconnect(self, ws: WebSocket, actor: Actor) -> bool:
        """Returns True if the user just went offline (last socket closed)."""
        sockets = self._by_user.get(actor.user_id)
        if not sockets:
            return False
        sockets.discard(ws)
        if sockets:
            return False
        del self._by_user[actor.user_id]
        self._role_of.pop(actor.user_id, None)
        return True

    # --- PresenceTracker port. Only call on the event loop (async endpoints / hub), never from a threadpool. ---
    def is_online(self, user_id: int) -> bool:
        return bool(self._by_user.get(user_id))

    def online_user_ids(self) -> set[int]:
        return set(self._by_user)

    # --- delivery ---
    async def send_to_users(self, user_ids: set[int], message: dict) -> set[int]:
        """Send to every socket of the given users. Returns the users reached on at least one socket."""
        text = json.dumps(message, default=str)
        reached: set[int] = set()
        targets = [(uid, ws) for uid in user_ids for ws in list(self._by_user.get(uid, ()))]
        results = await asyncio.gather(*(ws.send_text(text) for _, ws in targets), return_exceptions=True)
        for (uid, ws), result in zip(targets, results):
            if isinstance(result, Exception):
                log.info("drop dead socket of user %s: %s", uid, result)
                self._by_user.get(uid, set()).discard(ws)
            else:
                reached.add(uid)
        return reached

    def online_users_with_role(self, role: Role) -> set[int]:
        return {uid for uid, r in self._role_of.items() if r is role}
