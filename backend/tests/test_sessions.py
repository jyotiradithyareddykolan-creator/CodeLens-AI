"""Server-side sessions, the HttpOnly session cookie and CSRF protection."""

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.security import create_access_token
from app.models import AuthSession, User
from app.services.session_service import SESSION_COOKIE, issue_session
from tests.helpers import make_user_with_installation

CSRF = {"X-Requested-With": "XMLHttpRequest"}


async def signed_in(db_session, github_id=1):
    user, _, headers = await make_user_with_installation(db_session, github_id, f"user{github_id}", github_id * 10)
    token = headers["Authorization"].split(" ", 1)[1]
    return user, token, headers


def cookie(token):
    return {SESSION_COOKIE: token}


async def me(client, **kwargs):
    return (await client.get("/api/v1/auth/me", **kwargs)).json()["authenticated"]


@pytest.mark.asyncio
async def test_missing_invalid_and_tampered_tokens_are_rejected(client, db_session):
    _, token, _ = await signed_in(db_session)
    assert await me(client) is False
    assert (await client.get("/api/v1/repositories")).status_code == 401
    tampered = token[:-4] + ("AAAA" if not token.endswith("AAAA") else "BBBB")
    for bad in ("not-a-jwt", tampered, ""):
        assert (await client.get("/api/v1/repositories", headers={"Authorization": f"Bearer {bad}"})).status_code == 401
        assert (await client.get("/api/v1/repositories", cookies=cookie(bad) if bad else None)).status_code == 401


@pytest.mark.asyncio
async def test_tokens_without_a_live_session_are_rejected(client, db_session):
    user, token, headers = await signed_in(db_session)
    assert (await client.get("/api/v1/repositories", headers=headers)).status_code == 200
    # A correctly signed token from before server-side sessions (no jti) ...
    legacy = create_access_token(subject=str(user.id))
    # ... one naming a session that does not exist ...
    unknown = create_access_token(subject=str(user.id), session_id=str(uuid.uuid4()))
    # ... and one presenting someone else's session id under this user's id.
    other, other_token, _ = await signed_in(db_session, github_id=2)
    other_session = (await db_session.execute(select(AuthSession.id).where(AuthSession.user_id == other.id))).scalar()
    mixed = create_access_token(subject=str(user.id), session_id=str(other_session))
    for bad in (legacy, unknown, mixed):
        assert (await client.get("/api/v1/repositories", headers={"Authorization": f"Bearer {bad}"})).status_code == 401


@pytest.mark.asyncio
async def test_expired_sessions_and_expired_tokens_are_rejected(client, db_session):
    user, token, headers = await signed_in(db_session)
    session = (await db_session.execute(select(AuthSession).where(AuthSession.user_id == user.id))).scalar_one()
    session.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    await db_session.commit()
    assert (await client.get("/api/v1/repositories", headers=headers)).status_code == 401
    expired_jwt = create_access_token(subject=str(user.id), expires_delta=timedelta(seconds=-5),
                                      session_id=str(uuid.uuid4()))
    assert (await client.get("/api/v1/repositories", headers={"Authorization": f"Bearer {expired_jwt}"})).status_code == 401


@pytest.mark.asyncio
async def test_logout_revokes_the_session_for_cookie_and_bearer_use(client, db_session):
    _, token, headers = await signed_in(db_session)
    assert await me(client, cookies=cookie(token)) is True

    response = await client.post("/api/v1/auth/logout", cookies=cookie(token), headers=CSRF)
    assert response.status_code == 200
    cleared = response.headers["set-cookie"]
    assert cleared.startswith(f"{SESSION_COOKIE}=") and ("Max-Age=0" in cleared or 'expires=' in cleared.lower())

    # The very same token is now useless, however it is presented.
    assert await me(client, cookies=cookie(token)) is False
    assert (await client.get("/api/v1/repositories", headers=headers)).status_code == 401
    # Logging out again (already signed out) is harmless.
    assert (await client.post("/api/v1/auth/logout", headers=CSRF)).status_code == 200


@pytest.mark.asyncio
async def test_logout_only_ends_the_current_session(client, db_session):
    user, first, first_headers = await signed_in(db_session)
    second = await issue_session(db_session, await db_session.get(User, user.id))
    assert (await client.post("/api/v1/auth/logout", headers=first_headers)).status_code == 200
    assert (await client.get("/api/v1/repositories", headers=first_headers)).status_code == 401
    assert (await client.get("/api/v1/repositories", headers={"Authorization": f"Bearer {second}"})).status_code == 200


@pytest.mark.asyncio
async def test_cookie_authenticated_writes_need_the_csrf_header_and_a_trusted_origin(client, db_session):
    _, token, _ = await signed_in(db_session)
    # Reads need no header.
    assert (await client.get("/api/v1/repositories", cookies=cookie(token))).status_code == 200
    # A cross-site form post carries the cookie but cannot add a custom header.
    blocked = await client.post("/api/v1/auth/logout", cookies=cookie(token))
    assert blocked.status_code == 403
    # An untrusted Origin is refused even with the header.
    evil = await client.post("/api/v1/auth/logout", cookies=cookie(token),
                             headers={**CSRF, "Origin": "https://evil.example"})
    assert evil.status_code == 403
    assert await me(client, cookies=cookie(token)) is True  # nothing happened
    # The CodeLens frontend's own request goes through.
    ok = await client.post("/api/v1/auth/logout", cookies=cookie(token),
                           headers={**CSRF, "Origin": settings.FRONTEND_URL})
    assert ok.status_code == 200


@pytest.mark.asyncio
async def test_bearer_requests_are_not_subject_to_the_cookie_csrf_check(client, db_session):
    # Browsers never attach an Authorization header on their own, so it cannot be forged cross-site.
    _, _, headers = await signed_in(db_session)
    assert (await client.post("/api/v1/auth/logout", headers=headers)).status_code == 200


@pytest.mark.asyncio
async def test_signing_in_again_prunes_old_revoked_and_expired_sessions(client, db_session):
    user, _, headers = await signed_in(db_session)
    await client.post("/api/v1/auth/logout", headers=headers)
    stale = AuthSession(user_id=user.id, created_at=datetime.now(timezone.utc) - timedelta(days=30),
                        expires_at=datetime.now(timezone.utc) - timedelta(days=1))
    db_session.add(stale)
    await db_session.commit()
    await issue_session(db_session, await db_session.get(User, user.id))
    rows = (await db_session.execute(select(AuthSession).where(AuthSession.user_id == user.id))).scalars().all()
    assert len(rows) == 1 and rows[0].revoked_at is None
