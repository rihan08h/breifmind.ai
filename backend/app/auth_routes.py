"""Authentication, RBAC, and project membership routes."""
from __future__ import annotations

import os
import sqlite3
import uuid
import hashlib
import hmac
from datetime import datetime, timedelta, timezone
from typing import Optional

import jwt
from fastapi import APIRouter, Cookie, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field

from .database import get_connection, release_read
from .latency import record
from time import perf_counter
from .repository import now_iso
from .security import (
    SlidingWindowRateLimiter,
    UserRole,
    create_token,
    decode_token,
    hash_password,
    REFRESH_TOKEN_TTL_DAYS,
    verify_password,
)

router = APIRouter(prefix='/api/auth', tags=['auth'])
_auth_limiter = SlidingWindowRateLimiter(max_requests=30, window_seconds=60)


def _get_db():
    db = get_connection()
    try:
        yield db
    finally:
        db.close()


class RegisterRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=160)
    name: str = Field(..., min_length=1, max_length=120)
    password: str = Field(..., min_length=8, max_length=128)


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=160)
    password: str = Field(..., min_length=1, max_length=128)


class UserProfile(BaseModel):
    id: str
    email: str
    name: str
    role: UserRole
    created_at: str


class AuthTokenResponse(BaseModel):
    access_token: str
    token_type: str = 'bearer'
    user: UserProfile


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode('utf-8')).hexdigest()


def _issue_session(db: sqlite3.Connection, profile: UserProfile) -> tuple[str, str]:
    session_id = f'ses-{uuid.uuid4().hex}'
    refresh_id = uuid.uuid4().hex
    access_token = create_token(
        user_id=profile.id,
        email=profile.email,
        role=profile.role,
        token_type='access',
        session_id=session_id,
    )
    refresh_token = create_token(
        user_id=profile.id,
        email=profile.email,
        role=profile.role,
        token_type='refresh',
        session_id=session_id,
        token_id=refresh_id,
    )
    now = datetime.now(timezone.utc)
    expires_at = (now + timedelta(days=REFRESH_TOKEN_TTL_DAYS)).isoformat()
    db.execute(
        """
        INSERT INTO auth_sessions
            (id, user_id, refresh_token_hash, expires_at, created_at, revoked_at, rotated_at)
        VALUES (?, ?, ?, ?, ?, NULL, NULL)
        """,
        (session_id, profile.id, _token_hash(refresh_token), expires_at, now.isoformat()),
    )
    db.commit()
    return access_token, refresh_token


def _set_refresh_cookie(response: Response, refresh_token: str) -> None:
    production = os.getenv('ENVIRONMENT', '').strip().lower() == 'production'
    response.set_cookie(
        key='briefmind_refresh',
        value=refresh_token,
        httponly=True,
        secure=production,
        samesite='none' if production else 'lax',
        path='/api/auth',
        max_age=REFRESH_TOKEN_TTL_DAYS * 24 * 60 * 60,
    )


def _clear_refresh_cookie(response: Response) -> None:
    production = os.getenv('ENVIRONMENT', '').strip().lower() == 'production'
    response.delete_cookie(
        key='briefmind_refresh',
        path='/api/auth',
        secure=production,
        httponly=True,
        samesite='none' if production else 'lax',
    )


def _rate_check(request: Request) -> None:
    client_ip = request.client.host if request.client else 'unknown'
    if not _auth_limiter.allow(client_ip):
        raise HTTPException(status_code=429, detail='Too many authentication attempts. Try again shortly.')


def get_optional_user(
    authorization: Optional[str] = Header(default=None),
    db: sqlite3.Connection = Depends(_get_db),
) -> Optional[UserProfile]:
    started = perf_counter()
    if not authorization or not authorization.lower().startswith('bearer '):
        return None
    token = authorization.split(' ', 1)[1].strip()
    try:
        payload = decode_token(token, expected_type='access')
    except jwt.PyJWTError as exc:
        raise HTTPException(status_code=401, detail='Invalid or expired access token.') from exc
    session_id = payload.get('sid')
    if not isinstance(session_id, str):
        raise HTTPException(status_code=401, detail='Invalid or expired access token.')
    row = db.execute(
        """
        SELECT u.id, u.email, u.name, u.role, u.created_at
        FROM users u
        JOIN auth_sessions s ON s.user_id = u.id
        WHERE u.id = ? AND s.id = ? AND s.revoked_at IS NULL
          AND s.expires_at > ?
        """,
        (payload['sub'], session_id, datetime.now(timezone.utc).isoformat()),
    ).fetchone()
    release_read(db)
    record('auth', started)
    if not row:
        raise HTTPException(status_code=401, detail='User account no longer exists.')
    return UserProfile(**dict(row))


def get_current_user(
    user: Optional[UserProfile] = Depends(get_optional_user),
) -> UserProfile:
    if user is None:
        raise HTTPException(status_code=401, detail='Authentication required.')
    return user


def enforce_auth_if_enabled(
    user: Optional[UserProfile] = Depends(get_optional_user),
) -> Optional[UserProfile]:
    required = os.getenv('AUTH_REQUIRED', 'false').strip().lower() in ('1', 'true', 'yes')
    if required and user is None:
        raise HTTPException(status_code=401, detail='Authentication required (AUTH_REQUIRED=true).')
    return user


@router.get('/config')
def auth_configuration():
    return {
        'auth_required': os.getenv('AUTH_REQUIRED', 'false').strip().lower()
        in ('1', 'true', 'yes'),
        'guest_enabled': os.getenv('BRIEFMIND_ALLOW_GUEST_ACCESS', 'true').strip().lower()
        not in ('0', 'false', 'no'),
    }


@router.post('/register', response_model=AuthTokenResponse)
def register_user(
    payload: RegisterRequest,
    request: Request,
    response: Response,
    db: sqlite3.Connection = Depends(_get_db),
):
    _rate_check(request)
    email = payload.email.strip().lower()
    if '@' not in email or '.' not in email.split('@', 1)[-1]:
        raise HTTPException(status_code=400, detail='Enter a valid email address.')

    existing = db.execute('SELECT id FROM users WHERE email = ?', (email,)).fetchone()
    release_read(db)  # do not hold a pooled connection during bcrypt
    if existing:
        raise HTTPException(status_code=400, detail='Unable to create an account with those details.')

    user_id = f'usr-{uuid.uuid4().hex[:12]}'
    created_at = now_iso()
    role: UserRole = 'pm'
    try:
        pw_hash = hash_password(payload.password)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        db.execute(
            'INSERT INTO users (id, email, name, role, password_hash, created_at) VALUES (?, ?, ?, ?, ?, ?)',
            (user_id, email, payload.name.strip(), role, pw_hash, created_at),
        )
        profile = UserProfile(
            id=user_id,
            email=email,
            name=payload.name.strip(),
            role=role,
            created_at=created_at,
        )
        # Single atomic commit for user creation + initial auth session (saves a DB round-trip
        # and guarantees no orphaned user row without a session or duplicate rows on retries).
        access_token, refresh_token = _issue_session(db, profile)
    except Exception as exc:
        try:
            db.rollback()
        except Exception:
            pass
        exc_name = type(exc).__name__
        if isinstance(exc, sqlite3.IntegrityError) or 'UniqueViolation' in exc_name or 'IntegrityError' in exc_name:
            raise HTTPException(status_code=400, detail='Unable to create an account with those details.') from exc
        raise
    _set_refresh_cookie(response, refresh_token)
    return AuthTokenResponse(
        access_token=access_token,
        user=profile,
    )


@router.post('/login', response_model=AuthTokenResponse)
def login_user(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: sqlite3.Connection = Depends(_get_db),
):
    _rate_check(request)
    email = payload.email.strip().lower()
    row = db.execute(
        'SELECT id, email, name, role, password_hash, created_at FROM users WHERE email = ?',
        (email,),
    ).fetchone()
    # Return the pooled DB connection while bcrypt runs (CPU-bound, can take ~1s
    # on small instances) so concurrent requests are not starved of connections.
    release_read(db)
    if not row or not verify_password(payload.password, row['password_hash']):
        raise HTTPException(status_code=401, detail='Invalid email or password.')

    profile = UserProfile(
        id=row['id'],
        email=row['email'],
        name=row['name'],
        role=row['role'],
        created_at=row['created_at'],
    )
    access_token, refresh_token = _issue_session(db, profile)
    _set_refresh_cookie(response, refresh_token)
    return AuthTokenResponse(
        access_token=access_token,
        user=profile,
    )


@router.post('/guest', response_model=AuthTokenResponse)
def login_as_guest(
    request: Request,
    response: Response,
    db: sqlite3.Connection = Depends(_get_db),
):
    """Issue a unique, isolated guest account and JWT session so visitors can use the IDE without registering.

    Each guest gets a distinct owner ID, isolated projects, and isolated E2B/terminal quotas,
    while AUTH_REQUIRED=true and all ownership checks remain fully enforced.
    """
    if os.getenv('BRIEFMIND_ALLOW_GUEST_ACCESS', 'true').strip().lower() in ('0', 'false', 'no'):
        raise HTTPException(status_code=403, detail='Guest access is disabled on this server.')
    _rate_check(request)
    suffix = uuid.uuid4().hex[:10]
    user_id = f'usr-guest-{suffix}'
    email = f'guest-{suffix}@guest.briefmind.local'
    created_at = now_iso()
    role: UserRole = 'pm'
    # Non-bcrypt sentinel guarantees password login is rejected immediately without burning CPU.
    db.execute(
        'INSERT INTO users (id, email, name, role, password_hash, created_at) VALUES (?, ?, ?, ?, ?, ?)',
        (user_id, email, 'Guest', role, '!guest-session-no-password', created_at),
    )
    profile = UserProfile(
        id=user_id,
        email=email,
        name='Guest',
        role=role,
        created_at=created_at,
    )
    access_token, refresh_token = _issue_session(db, profile)
    _set_refresh_cookie(response, refresh_token)
    return AuthTokenResponse(
        access_token=access_token,
        user=profile,
    )


@router.post('/refresh', response_model=AuthTokenResponse)
def refresh_tokens(
    request: Request,
    response: Response,
    refresh_token: Optional[str] = Cookie(default=None, alias='briefmind_refresh'),
    db: sqlite3.Connection = Depends(_get_db),
):
    origin = request.headers.get('origin')
    allowed_origins = {
        value.strip()
        for value in os.getenv(
            'CORS_ORIGINS',
            'http://localhost:5173,http://127.0.0.1:5173',
        ).split(',')
        if value.strip()
    }
    if origin and origin not in allowed_origins:
        raise HTTPException(status_code=403, detail='Refresh request origin is not allowed.')
    if not refresh_token:
        raise HTTPException(status_code=401, detail='Invalid or expired refresh token.')
    try:
        decoded = decode_token(refresh_token, expected_type='refresh')
    except jwt.PyJWTError as exc:
        raise HTTPException(status_code=401, detail='Invalid or expired refresh token.') from exc

    session_id = decoded.get('sid')
    if not isinstance(session_id, str) or not isinstance(decoded.get('jti'), str):
        raise HTTPException(status_code=401, detail='Invalid or expired refresh token.')
    row = db.execute(
        """
        SELECT u.id, u.email, u.name, u.role, u.created_at, s.refresh_token_hash
        FROM users u
        JOIN auth_sessions s ON s.user_id = u.id
        WHERE u.id = ? AND s.id = ? AND s.revoked_at IS NULL
          AND s.expires_at > ?
        """,
        (decoded['sub'], session_id, datetime.now(timezone.utc).isoformat()),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=401, detail='Invalid or expired refresh token.')
    if not hmac.compare_digest(row['refresh_token_hash'], _token_hash(refresh_token)):
        raise HTTPException(status_code=401, detail='Invalid or expired refresh token.')
    profile = UserProfile(**dict(row))
    new_refresh_id = uuid.uuid4().hex
    new_refresh = create_token(
        user_id=profile.id,
        email=profile.email,
        role=profile.role,
        token_type='refresh',
        session_id=session_id,
        token_id=new_refresh_id,
    )
    new_access = create_token(
        user_id=profile.id,
        email=profile.email,
        role=profile.role,
        token_type='access',
        session_id=session_id,
    )
    updated = db.execute(
        """
        UPDATE auth_sessions
        SET refresh_token_hash = ?, rotated_at = ?
        WHERE id = ? AND refresh_token_hash = ? AND revoked_at IS NULL
        """,
        (
            _token_hash(new_refresh),
            datetime.now(timezone.utc).isoformat(),
            session_id,
            _token_hash(refresh_token),
        ),
    )
    if updated.rowcount != 1:
        db.rollback()
        raise HTTPException(status_code=401, detail='Invalid or expired refresh token.')
    db.commit()
    _set_refresh_cookie(response, new_refresh)
    return AuthTokenResponse(access_token=new_access, user=profile)


@router.post('/logout', status_code=204)
def logout_user(
    response: Response,
    user: UserProfile = Depends(get_current_user),
    authorization: Optional[str] = Header(default=None),
    db: sqlite3.Connection = Depends(_get_db),
):
    if authorization:
        try:
            payload = decode_token(authorization.split(' ', 1)[-1].strip(), expected_type='access')
        except jwt.PyJWTError:
            payload = {}
        session_id = payload.get('sid')
        if isinstance(session_id, str):
            db.execute(
                'UPDATE auth_sessions SET revoked_at = ? WHERE id = ? AND user_id = ? AND revoked_at IS NULL',
                (datetime.now(timezone.utc).isoformat(), session_id, user.id),
            )
            db.commit()
    response.status_code = 204
    _clear_refresh_cookie(response)
    try:
        from .terminal_manager import terminal_manager

        terminal_manager.close_user_sessions(user.id)
    except Exception:
        pass
    return response


@router.get('/me', response_model=UserProfile)
def read_me(user: UserProfile = Depends(get_current_user)):
    return user
