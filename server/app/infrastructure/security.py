"""Password hashing and JWT issue/verify.

argon2id: memory-hard, the current OWASP first choice for password storage.
JWT (HS256, short-lived): stateless, so the API and the WebSocket endpoint can verify a user
without a session store. Trade-off: no instant revocation - mitigated by a short expiry;
production would move to an IdP (OIDC) with refresh tokens.
"""

from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

from app.domain.enums import Role
from app.domain.models import Actor

_hasher = PasswordHasher()
_ALGORITHM = "HS256"


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def issue_token(*, user_id: int, role: Role, name: str, secret: str, expires_minutes: int) -> str:
    now = datetime.now(UTC)
    claims = {
        "sub": str(user_id),
        "role": role.value,
        "name": name,
        "iat": now,
        "exp": now + timedelta(minutes=expires_minutes),
    }
    return jwt.encode(claims, secret, algorithm=_ALGORITHM)


class InvalidTokenError(Exception):
    pass


def decode_token(token: str, secret: str) -> Actor:
    try:
        claims = jwt.decode(token, secret, algorithms=[_ALGORITHM], options={"require": ["sub", "role", "exp"]})
        return Actor(user_id=int(claims["sub"]), role=Role(claims["role"]))
    except (jwt.PyJWTError, ValueError, KeyError) as e:
        raise InvalidTokenError(str(e)) from e
