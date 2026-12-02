"""Web Push (RFC 8030) delivery with VAPID (RFC 8292) server identification.

The server never talks to the browser directly: it POSTs an encrypted payload (RFC 8291, aes128gcm)
to the push service URL in the subscription (Google FCM for Chrome, Mozilla autopush for Firefox...).
The push service wakes the browser's service worker, which shows the OS notification.
"""

import json
import logging

from pywebpush import WebPushException, webpush

from app.application.ports import PushSubscription

log = logging.getLogger(__name__)


class WebPushSender:
    def __init__(self, *, private_key: str, subject: str, ttl_seconds: int = 3600):
        self._private_key = private_key
        self._claims = {"sub": subject}
        self._ttl = ttl_seconds  # push service keeps the message this long if the device is offline

    def send(self, sub: PushSubscription, payload: dict) -> bool:
        try:
            webpush(
                subscription_info={"endpoint": sub.endpoint, "keys": {"p256dh": sub.p256dh, "auth": sub.auth}},
                data=json.dumps(payload),
                vapid_private_key=self._private_key,
                vapid_claims=dict(self._claims),  # pywebpush mutates the dict (adds aud/exp)
                ttl=self._ttl,
                headers={"Urgency": "high"},
                timeout=10,
            )
            return True
        except WebPushException as e:
            status = e.response.status_code if e.response is not None else None
            if status in (404, 410):  # subscription expired or user revoked permission
                log.info("push subscription gone (%s): %s", status, sub.endpoint[:60])
                return False
            log.warning("push failed (%s): %s", status, e)
            return True  # transient - keep the subscription


class NullPushSender:
    """Used when VAPID keys are not configured (e.g. tests): push is skipped, realtime still works."""

    def send(self, sub: PushSubscription, payload: dict) -> bool:
        log.debug("push disabled, skipping %s", payload.get("notification", {}).get("title"))
        return True
