"""OWASP Top 10 smoke checks against the running FastAPI app.

This is a thin breadth-first sweep — auth bypass, IDOR, CORS, header injection,
unauthenticated access. Deeper checks (rate limiting, brute-force lockout, full
header analysis) belong in a dedicated dynamic scanner.
"""
from __future__ import annotations

import uuid

import pytest
from httpx import AsyncClient


pytestmark = [pytest.mark.security, pytest.mark.asyncio]


def _unique_email() -> str:
    return f"sec_{uuid.uuid4().hex[:8]}@test.com"


async def test_unauthenticated_request_returns_401(test_client: AsyncClient):
    """Every protected endpoint must require a bearer token."""
    r = await test_client.get("/api/v1/users/me")
    assert r.status_code == 401


async def test_malformed_jwt_is_rejected(test_client: AsyncClient):
    """A tampered JWT must produce 401, never a 500 or 200."""
    r = await test_client.get(
        "/api/v1/users/me",
        headers={"Authorization": "Bearer not.a.real.jwt"},
    )
    assert r.status_code == 401


async def test_jwt_with_alg_none_is_rejected(test_client: AsyncClient):
    """The `alg: none` attack must be rejected — historically a JWT library footgun."""
    # eyJhbGciOiJub25lIiwidHlwIjoiSldUIn0 = {"alg":"none","typ":"JWT"}
    # eyJzdWIiOiJhdHRhY2tlciJ9              = {"sub":"attacker"}
    none_token = "eyJhbGciOiJub25lIiwidHlwIjoiSldUIn0.eyJzdWIiOiJhdHRhY2tlciJ9."
    r = await test_client.get(
        "/api/v1/users/me",
        headers={"Authorization": f"Bearer {none_token}"},
    )
    assert r.status_code == 401


async def test_cross_user_resource_access_is_403(super_admin_client, test_client: AsyncClient):
    """A user who is not a member of an app must get 403, not 200, when fetching it."""
    client, admin_headers = super_admin_client

    org_resp = await client.post(
        "/api/v1/orgs",
        headers=admin_headers,
        json={"name": "Sec Org", "slug": f"sec-org-{uuid.uuid4().hex[:6]}"},
    )
    assert org_resp.status_code == 201
    org_id = org_resp.json()["id"]

    app_resp = await client.post(
        f"/api/v1/orgs/{org_id}/apps",
        headers=admin_headers,
        json={"name": "Sec Private App"},
    )
    assert app_resp.status_code == 201
    app_id = app_resp.json()["id"]

    outsider_email = _unique_email()
    await test_client.post(
        "/api/v1/auth/register",
        json={"email": outsider_email, "password": "Password123!", "full_name": "Outsider"},
    )
    login = await test_client.post(
        "/api/v1/auth/login",
        json={"email": outsider_email, "password": "Password123!"},
    )
    outsider_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    r = await test_client.get(f"/api/v1/apps/{app_id}", headers=outsider_headers)
    assert r.status_code == 403, "Cross-tenant access should be denied (IDOR check)"


async def test_password_is_never_echoed(test_client: AsyncClient):
    """Login and register responses must not contain the plaintext password."""
    email = _unique_email()
    pw = f"sentinel-{uuid.uuid4().hex}"
    r = await test_client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": pw, "full_name": "Echo Test"},
    )
    assert r.status_code in (201, 409)
    assert pw not in r.text

    r2 = await test_client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": pw},
    )
    assert r2.status_code == 200
    assert pw not in r2.text


async def test_register_does_not_leak_hashed_password(test_client: AsyncClient):
    """Auth responses must not include the bcrypt hash either."""
    email = _unique_email()
    r = await test_client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "Password123!", "full_name": "Leak Test"},
    )
    assert r.status_code in (201, 409)
    assert "$2b$" not in r.text  # bcrypt hash prefix
    assert "hashed_password" not in r.json()


async def test_header_injection_in_email_is_rejected(test_client: AsyncClient):
    """Email field must not accept CR/LF — would enable SMTP header injection downstream."""
    r = await test_client.post(
        "/api/v1/auth/register",
        json={
            "email": "victim@test.com\r\nBcc: attacker@evil.com",
            "password": "Password123!",
            "full_name": "Header Inj",
        },
    )
    assert r.status_code in (400, 422), (
        "Pydantic EmailStr should reject CRLF in email — failure here means "
        "the API accepts header-injection candidates."
    )


async def test_register_rejects_empty_password(test_client: AsyncClient):
    """Registration is the only path that sets a password, so it is the only
    place a length floor can be applied. Regression: there was none, and an
    empty string became an account nobody needed a password to enter."""
    r = await test_client.post(
        "/api/v1/auth/register",
        json={"email": _unique_email(), "password": "", "full_name": "Empty PW"},
    )
    assert r.status_code in (400, 422)
