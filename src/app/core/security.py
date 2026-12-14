"""Password hashing (Argon2id) and JWT token creation/verification utilities."""

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from pwdlib import PasswordHash
from pydantic import BaseModel

from app.core.config import Settings
from app.core.exceptions import UnauthorizedError

_password_hasher = PasswordHash.recommended()


class TokenPayload(BaseModel):
    """Decoded JWT access token claims."""

    sub: uuid.UUID
    role: str
    jti: str
    exp: int
    iat: int
    token_type: str


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _password_hasher.hash(plain_password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against a stored Argon2id hash."""
    return _password_hasher.verify(plain_password, password_hash)


def generate_refresh_token() -> str:
    """Generate a high-entropy opaque refresh token."""
    return secrets.token_urlsafe(48)


def hash_refresh_token(raw_token: str) -> str:
    """Return the SHA-256 hex digest of a refresh token for database storage."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def create_access_token(
    *,
    user_id: uuid.UUID,
    role: str,
    settings: Settings,
) -> tuple[str, int]:
    """Sign a short-lived JWT access token and return (token, expires_in_seconds)."""
    now = datetime.now(UTC)
    expires_delta = timedelta(minutes=settings.access_token_expire_minutes)
    exp = now + expires_delta
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "role": role,
        "jti": uuid.uuid4().hex,
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
        "token_type": "access",
    }
    encoded = jwt.encode(
        payload,
        settings.jwt_secret_key.get_secret_value(),
        algorithm=settings.jwt_algorithm,
    )
    return encoded, int(expires_delta.total_seconds())


def decode_access_token(token: str, settings: Settings) -> TokenPayload:
    """Decode and validate a JWT access token, raising UnauthorizedError on failure."""
    try:
        raw_claims = jwt.decode(
            token,
            settings.jwt_secret_key.get_secret_value(),
            algorithms=[settings.jwt_algorithm],
            options={"require": ["sub", "role", "exp", "iat", "jti", "token_type"]},
        )
        parsed = TokenPayload.model_validate(raw_claims)
    except (jwt.PyJWTError, ValueError) as exc:
        raise UnauthorizedError("Invalid or expired authentication token.") from exc

    if parsed.token_type != "access":
        raise UnauthorizedError("Invalid authentication token type.")
    return parsed
