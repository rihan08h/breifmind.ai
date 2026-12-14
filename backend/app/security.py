"""JWT authentication, bcrypt password hashing, RBAC, and sliding-window rate limiting."""
from __future__ import annotations

import os
import secrets
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

import bcrypt
import jwt

UserRole = Literal['admin', 'pm', 'engineer', 'client']
VALID_ROLES: tuple[str, ...] = ('admin', 'pm', 'engineer', 'client')

_EPHEMERAL_FALLBACK_SECRET = secrets.token_urlsafe(32)
JWT_ALGORITHM = 'HS256'
ACCESS_TOKEN_TTL_MINUTES = int(os.getenv('JWT_ACCESS_TTL_MINUTES', '60'))
REFRESH_TOKEN_TTL_DAYS = int(os.getenv('JWT_REFRESH_TTL_DAYS', '7'))


def _jwt_secret() -> str:
    configured_secret = (os.getenv('JWT_SECRET_KEY') or '').strip()
    if configured_secret:
        return configured_secret
    if os.getenv('AUTH_REQUIRED', 'false').strip().lower() in ('1', 'true', 'yes'):
        raise RuntimeError('JWT_SECRET_KEY must be configured when authentication is required.')
    return _EPHEMERAL_FALLBACK_SECRET


def validate_security_configuration() -> None:
    if (
        os.getenv('AUTH_REQUIRED', 'false').strip().lower() in ('1', 'true', 'yes')
        and not (os.getenv('JWT_SECRET_KEY') or '').strip()
    ):
        raise RuntimeError('JWT_SECRET_KEY must be configured when authentication is required.')
    from .database import enforce_production_database_config
    enforce_production_database_config()


def hash_password(plain_password: str) -> str:
    if len(plain_password) < 8:
        raise ValueError('Password must be at least 8 characters long.')
    # Cost 10 is the OWASP minimum and ~4x faster than 12 on Render's shared CPU,
    # where cost 12 made each sign-up/sign-in spend seconds in bcrypt alone.
    # Existing hashes keep verifying with the cost embedded in them.
    rounds = max(10, min(14, int(os.getenv('BRIEFMIND_BCRYPT_ROUNDS', '10'))))
    hashed = bcrypt.hashpw(plain_password.encode('utf-8'), bcrypt.gensalt(rounds=rounds))
    return hashed.decode('utf-8')


def verify_password(plain_password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(plain_password.encode('utf-8'), password_hash.encode('utf-8'))
    except Exception:
        return False


def create_token(
    *,
    user_id: str,
    email: str,
    role: UserRole,
    token_type: Literal['access', 'refresh'] = 'access',
    session_id: str | None = None,
    token_id: str | None = None,
) -> str:
    now = datetime.now(timezone.utc)
    delta = (
        timedelta(minutes=ACCESS_TOKEN_TTL_MINUTES)
        if token_type == 'access'
        else timedelta(days=REFRESH_TOKEN_TTL_DAYS)
    )
    payload: dict[str, Any] = {
        'sub': user_id,
        'email': email,
        'role': role,
        'type': token_type,
        'iat': int(now.timestamp()),
        'exp': int((now + delta).timestamp()),
    }
    if session_id:
        payload['sid'] = session_id
    if token_id:
        payload['jti'] = token_id
    return jwt.encode(payload, _jwt_secret(), algorithm=JWT_ALGORITHM)


def decode_token(token: str, expected_type: Literal['access', 'refresh'] = 'access') -> dict[str, Any]:
    payload = jwt.decode(token, _jwt_secret(), algorithms=[JWT_ALGORITHM])
    if payload.get('type') != expected_type:
        raise jwt.InvalidTokenError(f'Expected {expected_type} token.')
    return payload


def create_preview_token(*, user_id: str, build_id: str, ttl_seconds: int = 300) -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {
            'sub': user_id,
            'type': 'preview',
            'build_id': build_id,
            'iat': int(now.timestamp()),
            'exp': int((now + timedelta(seconds=ttl_seconds)).timestamp()),
        },
        _jwt_secret(),
        algorithm=JWT_ALGORITHM,
    )


def decode_preview_token(token: str, build_id: str) -> dict[str, Any]:
    payload = jwt.decode(token, _jwt_secret(), algorithms=[JWT_ALGORITHM])
    if payload.get('type') != 'preview' or payload.get('build_id') != build_id:
        raise jwt.InvalidTokenError('Preview token is not valid for this build.')
    return payload


def create_terminal_token(
    *,
    user_id: str,
    build_id: str,
    session_id: str,
    ticket_id: str,
    ttl_seconds: int = 45,
) -> tuple[str, str]:
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(seconds=ttl_seconds)
    token = jwt.encode(
        {
            'sub': user_id,
            'type': 'terminal',
            'build_id': build_id,
            'sid': session_id,
            'jti': ticket_id,
            'iat': int(now.timestamp()),
            'exp': int(expires_at.timestamp()),
        },
        _jwt_secret(),
        algorithm=JWT_ALGORITHM,
    )
    return token, expires_at.isoformat()


def decode_terminal_token(token: str, build_id: str) -> dict[str, Any]:
    payload = jwt.decode(token, _jwt_secret(), algorithms=[JWT_ALGORITHM])
    if payload.get('type') != 'terminal' or payload.get('build_id') != build_id:
        raise jwt.InvalidTokenError('Terminal ticket is not valid for this build.')
    return payload


class SlidingWindowRateLimiter:
    def __init__(self, max_requests: int = 120, window_seconds: int = 60):
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        bucket = self._hits[key]
        while bucket and bucket[0] < cutoff:
            bucket.popleft()
        if len(bucket) >= self.max_requests:
            return False
        bucket.append(now)
        return True
