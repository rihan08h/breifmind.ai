"""Authentication, RBAC, and project membership routes."""
from __future__ import annotations

import os
import sqlite3
import uuid
from typing import Optional

import jwt
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field

from .database import get_connection
from .repository import now_iso
from .security import (
    SlidingWindowRateLimiter,
    UserRole,
    create_token,
    decode_token,
    hash_password,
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
    role: UserRole = 'pm'


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=160)
    password: str = Field(..., min_length=1, max_length=128)


class RefreshRequest(BaseModel):
    refresh_token: str = Field(..., min_length=10)


class UserProfile(BaseModel):
    id: str
    email: str
    name: str
    role: UserRole
    created_at: str


class AuthTokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = 'bearer'
    user: UserProfile


def _rate_check(request: Request) -> None:
    client_ip = request.client.host if request.client else 'unknown'
    if not _auth_limiter.allow(client_ip):
        raise HTTPException(status_code=429, detail='Too many authentication attempts. Try again shortly.')


def get_optional_user(
    authorization: Optional[str] = Header(default=None),
    db: sqlite3.Connection = Depends(_get_db),
) -> Optional[UserProfile]:
    if not authorization or not authorization.lower().startswith('bearer '):
        return None
    token = authorization.split(' ', 1)[1].strip()
    try:
        payload = decode_token(token, expected_type='access')
    except jwt.PyJWTError as exc:
        raise HTTPException(status_code=401, detail='Invalid or expired access token.') from exc
    row = db.execute(
        'SELECT id, email, name, role, created_at FROM users WHERE id = ?',
        (payload['sub'],),
    ).fetchone()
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


@router.post('/register', response_model=AuthTokenResponse)
def register_user(
    payload: RegisterRequest,
    request: Request,
    db: sqlite3.Connection = Depends(_get_db),
):
    _rate_check(request)
    email = payload.email.strip().lower()
    if '@' not in email or '.' not in email.split('@', 1)[-1]:
        raise HTTPException(status_code=400, detail='Enter a valid email address.')

    existing = db.execute('SELECT id FROM users WHERE email = ?', (email,)).fetchone()
    if existing:
        raise HTTPException(status_code=409, detail='An account with this email already exists.')

    user_id = f'usr-{uuid.uuid4().hex[:12]}'
    created_at = now_iso()
    try:
        pw_hash = hash_password(payload.password)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    db.execute(
        'INSERT INTO users (id, email, name, role, password_hash, created_at) VALUES (?, ?, ?, ?, ?, ?)',
        (user_id, email, payload.name.strip(), payload.role, pw_hash, created_at),
    )
    db.commit()

    profile = UserProfile(
        id=user_id,
        email=email,
        name=payload.name.strip(),
        role=payload.role,
        created_at=created_at,
    )
    return AuthTokenResponse(
        access_token=create_token(user_id=user_id, email=email, role=payload.role, token_type='access'),
        refresh_token=create_token(user_id=user_id, email=email, role=payload.role, token_type='refresh'),
        user=profile,
    )


@router.post('/login', response_model=AuthTokenResponse)
def login_user(
    payload: LoginRequest,
    request: Request,
    db: sqlite3.Connection = Depends(_get_db),
):
    _rate_check(request)
    email = payload.email.strip().lower()
    row = db.execute(
        'SELECT id, email, name, role, password_hash, created_at FROM users WHERE email = ?',
        (email,),
    ).fetchone()
    if not row or not verify_password(payload.password, row['password_hash']):
        raise HTTPException(status_code=401, detail='Invalid email or password.')

    profile = UserProfile(
        id=row['id'],
        email=row['email'],
        name=row['name'],
        role=row['role'],
        created_at=row['created_at'],
    )
    return AuthTokenResponse(
        access_token=create_token(user_id=profile.id, email=profile.email, role=profile.role, token_type='access'),
        refresh_token=create_token(user_id=profile.id, email=profile.email, role=profile.role, token_type='refresh'),
        user=profile,
    )


@router.post('/refresh', response_model=AuthTokenResponse)
def refresh_tokens(
    payload: RefreshRequest,
    db: sqlite3.Connection = Depends(_get_db),
):
    try:
        decoded = decode_token(payload.refresh_token, expected_type='refresh')
    except jwt.PyJWTError as exc:
        raise HTTPException(status_code=401, detail='Invalid or expired refresh token.') from exc

    row = db.execute(
        'SELECT id, email, name, role, created_at FROM users WHERE id = ?',
        (decoded['sub'],),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=401, detail='User not found.')
    profile = UserProfile(**dict(row))
    return AuthTokenResponse(
        access_token=create_token(user_id=profile.id, email=profile.email, role=profile.role, token_type='access'),
        refresh_token=create_token(user_id=profile.id, email=profile.email, role=profile.role, token_type='refresh'),
        user=profile,
    )


@router.get('/me', response_model=UserProfile)
def read_me(user: UserProfile = Depends(get_current_user)):
    return user
