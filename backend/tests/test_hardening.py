"""Regression tests for issues fixed during post-Phase-8 production hardening."""

import pytest

from app.core.config import settings
from app.schemas.indexing import StartIndexingRequest
from app.services.github_service import GitHubServiceError, github_service, is_git_sha

SHA = "a" * 40


def test_git_sha_check_rejects_a_trailing_newline():
    # re.match with "$" used to accept "<sha>\n", which then went into GitHub API URLs.
    assert is_git_sha(SHA) and is_git_sha("b" * 64)
    for bad in (SHA + "\n", SHA + "\n/../../x", " " + SHA, SHA.upper(), "a" * 39, None, 123):
        assert not is_git_sha(bad), bad


@pytest.mark.parametrize("ref", ["main\n", "feature/x\n", "main\n../../etc"])
def test_branch_ref_rejects_a_trailing_newline(ref):
    with pytest.raises(ValueError):
        StartIndexingRequest(ref=ref)
    assert StartIndexingRequest(ref="feature/x").ref == "feature/x"


def test_unreadable_private_key_file_gives_an_actionable_error(tmp_path, monkeypatch):
    key = tmp_path / "github-app.pem"
    key.write_text("-----BEGIN PRIVATE KEY-----\nnot-a-real-key\n-----END PRIVATE KEY-----\n")
    monkeypatch.setattr(settings, "GITHUB_PRIVATE_KEY", None)
    monkeypatch.setattr(settings, "GITHUB_PRIVATE_KEY_PATH", str(key))
    monkeypatch.setattr(settings, "GITHUB_APP_ID", "12345")

    real_open = open

    def denied(path, *args, **kwargs):
        if str(path) == str(key):
            raise PermissionError(13, "Permission denied")
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr("builtins.open", denied)
    with pytest.raises(GitHubServiceError) as exc:
        github_service.create_app_jwt()
    message = str(exc.value)
    assert "cannot be read" in message and "PermissionError" in message
    assert "not-a-real-key" not in message


@pytest.mark.asyncio
async def test_cors_preflight_only_allows_trusted_origins_methods_and_headers(client):
    trusted = settings.BACKEND_CORS_ORIGINS[0]
    ok = await client.options("/api/v1/repositories", headers={
        "Origin": trusted, "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type,x-requested-with"})
    assert ok.status_code == 200 and ok.headers["access-control-allow-origin"] == trusted
    assert ok.headers["access-control-allow-credentials"] == "true"

    evil = await client.options("/api/v1/repositories", headers={
        "Origin": "https://evil.example", "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "x-requested-with"})
    assert evil.status_code == 400 and "access-control-allow-origin" not in evil.headers

    odd_header = await client.options("/api/v1/repositories", headers={
        "Origin": trusted, "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "x-custom-admin"})
    assert odd_header.status_code == 400

    put = await client.options("/api/v1/repositories", headers={
        "Origin": trusted, "Access-Control-Request-Method": "PUT"})
    assert put.status_code == 400


def test_api_docs_are_not_published_in_production():
    import subprocess
    import sys

    # A fresh interpreter, because the FastAPI app is configured at import time.
    code = (
        "from app.main import app\n"
        "print(app.openapi_url, app.docs_url, app.redoc_url)\n"
    )
    env = {
        "ENVIRONMENT": "production", "SECRET_KEY": "s" * 48, "DEBUG": "false", "DATABASE_ECHO": "false",
        "GITHUB_WEBHOOK_SECRET": "w", "GITHUB_APP_ID": "1", "GITHUB_CLIENT_ID": "c", "GITHUB_CLIENT_SECRET": "x",
        "GITHUB_PRIVATE_KEY": "k", "FRONTEND_URL": "https://codelens.example.test",
        "BACKEND_URL": "https://codelens.example.test",
        "BACKEND_CORS_ORIGINS": '["https://codelens.example.test"]',
        "DATABASE_URL": "sqlite:///./unused_test.db", "ASYNC_DATABASE_URL": "sqlite+aiosqlite:///./unused_test.db",
    }
    import os
    from pathlib import Path

    backend = Path(__file__).resolve().parents[1]
    result = subprocess.run([sys.executable, "-c", code], cwd=backend, capture_output=True, text=True,
                            env={**{k: v for k, v in os.environ.items() if k in ("PATH", "SYSTEMROOT")}, **env},
                            timeout=120)
    assert result.returncode == 0, result.stderr[-2000:]
    assert result.stdout.split() == ["None", "None", "None"]
