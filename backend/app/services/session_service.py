"""Server-side sessions: issue, resolve and revoke session tokens.

A session token is a signed JWT whose ``jti`` names an ``auth_sessions`` row. The row is
the source of truth: revoking it (logout) or deactivating the user ends the session at
once, even though the JWT itself has not expired.
"""

import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional, Tuple
from urllib.parse import urlsplit

from fastapi import HTTPException, Request, Response, status
from sqlalchemy import delete, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import create_access_token, decode_access_token
from app.models import AuthSession, User

SESSION_COOKIE = "codelens_session"
CSRF_HEADER = "X-Requested-With"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def issue_session(db: AsyncSession, user: User) -> str:
    """Create a session row for ``user`` and return its token. Commits."""
    now = _now()
    # Housekeeping: forget this user's expired or revoked sessions.
    await db.execute(delete(AuthSession).where(
        AuthSession.user_id == user.id,
        or_(AuthSession.expires_at < now, AuthSession.revoked_at.is_not(None))))
    lifetime = timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    session = AuthSession(id=uuid.uuid4(), user_id=user.id, created_at=now, expires_at=now + lifetime)
    db.add(session)
    await db.commit()
    return create_access_token(subject=str(user.id), expires_delta=lifetime, session_id=str(session.id))


async def resolve_session(db: AsyncSession, token: str) -> Optional[Tuple[User, AuthSession]]:
    """The active user and session for ``token``, or ``None`` if it is not valid now."""
    payload = decode_access_token(token)  # checks signature and ``exp``
    if not payload:
        return None
    try:
        session_id = uuid.UUID(str(payload.get("jti")))
        user_id = uuid.UUID(str(payload.get("sub")))
    except (TypeError, ValueError):
        return None  # includes pre-session tokens without a ``jti``
    row = (await db.execute(
        select(User, AuthSession).join(AuthSession, AuthSession.user_id == User.id)
        .where(AuthSession.id == session_id, User.id == user_id)
    )).first()
    if row is None:
        return None
    user, session = row
    if session.revoked_at is not None or session.expires_at <= _now() or not user.is_active:
        return None
    return user, session


async def revoke_session(db: AsyncSession, session_id: uuid.UUID) -> None:
    await db.execute(update(AuthSession).where(AuthSession.id == session_id, AuthSession.revoked_at.is_(None))
                     .values(revoked_at=_now()))
    await db.commit()


def _origin(url: str) -> Optional[str]:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}".lower() if parts.scheme and parts.netloc else None


def trusted_origins() -> set:
    origins = {o.rstrip("/").lower() for o in settings.BACKEND_CORS_ORIGINS}
    origins |= {o for o in (_origin(settings.FRONTEND_URL), _origin(settings.BACKEND_URL)) if o}
    return origins


def enforce_csrf(request: Request) -> None:
    """Cookie-authenticated, state-changing requests must come from CodeLens itself.

    Browsers attach cookies to cross-site requests, but cannot add a custom header to a
    cross-origin request without a CORS preflight, which only trusted origins pass. The
    Origin check is defence in depth (SameSite=Lax already withholds the cookie from
    cross-site POSTs).
    """
    if request.method in SAFE_METHODS:
        return
    origin = request.headers.get("origin")
    if not request.headers.get(CSRF_HEADER) or (origin and origin.rstrip("/").lower() not in trusted_origins()):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="Request blocked: missing or untrusted CSRF protection headers.")


def set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        SESSION_COOKIE, token, max_age=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60, httponly=True,
        secure=settings.BACKEND_URL.startswith("https://"), samesite="lax", path="/",
        domain=settings.SESSION_COOKIE_DOMAIN or None,
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/", domain=settings.SESSION_COOKIE_DOMAIN or None,
                           httponly=True, secure=settings.BACKEND_URL.startswith("https://"), samesite="lax")
