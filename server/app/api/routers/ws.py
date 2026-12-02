"""Realtime channel for logged-in browsers (server -> client only; client actions go through REST).

Auth: the JWT is sent in the Sec-WebSocket-Protocol header (`new WebSocket(url, ["bearer", token])`)
instead of the query string, because query strings end up in access logs and proxies.
"""

import json
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, status

from app.application.notifications import Audience, Notification
from app.domain.enums import Role
from app.infrastructure.security import InvalidTokenError, decode_token

router = APIRouter()
log = logging.getLogger(__name__)
_SUBPROTOCOL = "bearer"


@router.websocket("/ws")
async def realtime(ws: WebSocket) -> None:
    c = ws.app.state.container
    protocols = [p.strip() for p in ws.headers.get("sec-websocket-protocol", "").split(",")]
    token = protocols[1] if len(protocols) == 2 and protocols[0] == _SUBPROTOCOL else None
    try:
        actor = decode_token(token or "", c.settings.jwt_secret.get_secret_value())
    except InvalidTokenError:
        await ws.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    await ws.accept(subprotocol=_SUBPROTOCOL)
    came_online = await c.connections.connect(ws, actor)
    log.info("ws connected user=%s role=%s", actor.user_id, actor.role)
    if came_online and actor.role is Role.TECHNICIAN:
        c.hub.publish(Notification("technician.presence", Audience.dispatchers(),
                                   {"technician_id": actor.user_id, "online": True}))
    await ws.send_text(json.dumps({"type": "connected", "data": {"user_id": actor.user_id}}))

    try:
        while True:
            msg = await ws.receive_text()
            if msg == "ping":  # app-level keepalive from the client (in addition to protocol pings)
                await ws.send_text('{"type":"pong"}')
    except WebSocketDisconnect:
        pass
    finally:
        went_offline = c.connections.disconnect(ws, actor)
        log.info("ws disconnected user=%s", actor.user_id)
        if went_offline and actor.role is Role.TECHNICIAN:
            c.hub.publish(Notification("technician.presence", Audience.dispatchers(),
                                       {"technician_id": actor.user_id, "online": False}))
