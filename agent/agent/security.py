"""Source authentication: HMAC-SHA256 request signing (the same scheme GitHub/Stripe webhooks use).

Each source has its own secret. The source sends:
    X-Timestamp: <unix seconds>
    X-Signature: sha256=<hex(HMAC(secret, f"{timestamp}." + raw_body))>

What this proves:
  * authenticity - only a holder of that source's secret can produce the signature
  * integrity    - any change to the body breaks the signature
  * freshness    - the timestamp is signed too, so a captured request cannot be replayed later than
                   the allowed clock skew; replays inside the window are harmless because the event id
                   is deterministic (source_id + external_id) and deduplicated in the outbox and server.

Alternatives considered: plain API key (no integrity, replayable), mTLS (strong, but needs a PKI and
per-device certificates - a good fit for hardware sensors, noted as the upgrade path), OAuth2 client
credentials (needs every source to integrate with an IdP).
"""

import hashlib
import hmac
import time

SIGNATURE_HEADER = "X-Signature"
TIMESTAMP_HEADER = "X-Timestamp"
_PREFIX = "sha256="


class SignatureError(Exception):
    pass


def sign(secret: str, timestamp: int, body: bytes) -> str:
    mac = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256)
    return _PREFIX + mac.hexdigest()


def verify(secret: str, timestamp_header: str | None, signature_header: str | None, body: bytes,
           *, max_skew_seconds: int, now: float | None = None) -> None:
    if not timestamp_header or not signature_header:
        raise SignatureError("missing signature headers")
    try:
        ts = int(timestamp_header)
    except ValueError:
        raise SignatureError("bad timestamp") from None
    if abs((now if now is not None else time.time()) - ts) > max_skew_seconds:
        raise SignatureError("timestamp outside allowed window")
    expected = sign(secret, ts, body)
    if not hmac.compare_digest(expected, signature_header):  # constant time
        raise SignatureError("signature mismatch")
