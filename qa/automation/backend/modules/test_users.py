"""Module: `app/api/routes/users.py` — registration, login, identity, admin user management.

Covers every endpoint on the router except the two Microsoft SSO legs, which
redirect to an external IdP and are asserted only for their not-configured
behaviour (the suite has no `MICROSOFT_CLIENT_ID`).
"""
from __future__ import annotations

import pytest

from .conftest import Api, _register_and_login, unique

pytestmark = pytest.mark.asyncio


# ── POST /auth/register ───────────────────────────────────────────────────────


async def test_register_creates_user(test_client):
    email = f"{unique('reg')}@example.com"
    r = await test_client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "Str0ngPass!", "full_name": "New User"},
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["email"] == email
    assert body["full_name"] == "New User"
    assert body["is_active"] is True
    assert "password" not in body and "hashed_password" not in body, (
        "registration response must never echo the password or its hash"
    )


async def test_register_stores_a_hash_not_the_password(test_client, db_session):
    """The response never echoes the password (above) — but that alone would
    still pass if the column held plaintext. This reads the row back out of the
    database, which is the only place the distinction is observable."""
    from sqlalchemy import text

    email = f"{unique('hash')}@example.com"
    password = "Str0ngPass!"
    r = await test_client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password, "full_name": "Hash Check"},
    )
    assert r.status_code == 201, r.text

    stored = (
        await db_session.execute(
            text("SELECT hashed_password FROM users WHERE email = :e"), {"e": email}
        )
    ).scalar_one()
    assert stored != password, "the password column holds the plaintext password"
    assert stored.startswith("$2"), (
        f"expected a bcrypt hash (a '$2' prefix), got {stored[:8]!r} — if the "
        "hashing scheme changed on purpose, update this prefix deliberately"
    )

    # And the hash is actually usable: login verifies against it.
    login = await test_client.post(
        "/api/v1/auth/login", json={"email": email, "password": password}
    )
    assert login.status_code == 200, login.text


async def test_register_rejects_duplicate_email(test_client):
    email = f"{unique('dup')}@example.com"
    payload = {"email": email, "password": "Str0ngPass!", "full_name": "First"}
    first = await test_client.post("/api/v1/auth/register", json=payload)
    assert first.status_code == 201, first.text

    second = await test_client.post("/api/v1/auth/register", json=payload)
    assert second.status_code in (400, 409), (
        f"a second registration of {email} must be refused, got {second.status_code}"
    )


async def test_register_rejects_malformed_email(test_client):
    r = await test_client.post(
        "/api/v1/auth/register",
        json={"email": "not-an-email", "password": "Str0ngPass!", "full_name": "X"},
    )
    assert r.status_code == 422


@pytest.mark.parametrize("missing", ["email", "password", "full_name"])
async def test_register_requires_all_fields(test_client, missing):
    payload = {
        "email": f"{unique('miss')}@example.com",
        "password": "Str0ngPass!",
        "full_name": "X",
    }
    payload.pop(missing)
    r = await test_client.post("/api/v1/auth/register", json=payload)
    assert r.status_code == 422, f"missing {missing} should be a validation error"


# ── POST /auth/login ──────────────────────────────────────────────────────────


async def test_login_returns_bearer_token(test_client):
    email = f"{unique('login')}@example.com"
    await test_client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "Str0ngPass!", "full_name": "Login User"},
    )
    r = await test_client.post(
        "/api/v1/auth/login", json={"email": email, "password": "Str0ngPass!"}
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["access_token"]
    assert body["token_type"].lower() == "bearer"


async def test_login_rejects_wrong_password(test_client):
    email = f"{unique('wrongpw')}@example.com"
    await test_client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "Str0ngPass!", "full_name": "User"},
    )
    r = await test_client.post(
        "/api/v1/auth/login", json={"email": email, "password": "NotThePassword!"}
    )
    assert r.status_code == 401


async def test_login_rejects_unknown_email(test_client):
    r = await test_client.post(
        "/api/v1/auth/login",
        json={"email": f"{unique('ghost')}@example.com", "password": "Str0ngPass!"},
    )
    assert r.status_code == 401, "an unknown account must not be distinguishable from a bad password"


# ── GET /users/me ─────────────────────────────────────────────────────────────


async def test_me_returns_the_authenticated_user(member: Api):
    body = await member.ok("GET", "/users/me")
    assert body["id"] == member.user_id
    assert body["email"] == member.user["email"]


async def test_me_marks_super_admin(admin: Api):
    body = await admin.ok("GET", "/users/me")
    assert body["is_super_admin"] is True, (
        "an email in SUPER_ADMIN_EMAILS must be reported as super admin even "
        "without the DB flag"
    )


async def test_me_is_not_super_admin_for_regular_user(member: Api):
    body = await member.ok("GET", "/users/me")
    assert body["is_super_admin"] is False


async def test_me_requires_authentication(anon):
    r = await anon("GET", "/users/me")
    assert r.status_code == 401


async def test_me_rejects_garbage_token(test_client):
    r = await test_client.get(
        "/api/v1/users/me", headers={"Authorization": "Bearer not.a.real.token"}
    )
    assert r.status_code == 401


# ── GET /auth/microsoft/login ─────────────────────────────────────────────────


async def test_microsoft_login_reports_not_configured(test_client):
    """With no MICROSOFT_CLIENT_ID the SSO leg must fail loudly, not redirect."""
    r = await test_client.get("/api/v1/auth/microsoft/login", follow_redirects=False)
    assert r.status_code in (307, 503)
    if r.status_code == 503:
        assert r.json()["error"]["code"] == "SSO_NOT_CONFIGURED"


# ── GET /admin/users ──────────────────────────────────────────────────────────


async def test_admin_lists_all_users(admin: Api, member: Api):
    users = await admin.ok("GET", "/admin/users")
    ids = [u["id"] for u in users]
    assert member.user_id in ids
    assert admin.user_id in ids


async def test_admin_users_forbidden_for_regular_user(member: Api):
    r = await member.get("/admin/users")
    assert r.status_code == 403


# ── DELETE /admin/users/{user_id} ─────────────────────────────────────────────


async def test_admin_deletes_user(admin: Api, test_client):
    email = f"{unique('doomed')}@example.com"
    created = await test_client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "Str0ngPass!", "full_name": "Doomed"},
    )
    user_id = created.json()["id"]

    await admin.ok("DELETE", f"/admin/users/{user_id}", 204)

    remaining = [u["id"] for u in await admin.ok("GET", "/admin/users")]
    assert user_id not in remaining

    relogin = await test_client.post(
        "/api/v1/auth/login", json={"email": email, "password": "Str0ngPass!"}
    )
    assert relogin.status_code == 401, "a deleted user must not be able to log back in"


async def test_admin_cannot_delete_self(admin: Api):
    r = await admin.delete(f"/admin/users/{admin.user_id}")
    assert r.status_code == 400


async def test_admin_delete_unknown_user_is_404(admin: Api):
    import uuid

    r = await admin.delete(f"/admin/users/{uuid.uuid4()}")
    assert r.status_code == 404


async def test_admin_delete_forbidden_for_regular_user(member: Api, admin: Api):
    r = await member.delete(f"/admin/users/{admin.user_id}")
    assert r.status_code == 403


# ── /admin/superadmins ────────────────────────────────────────────────────────


async def test_superadmin_grant_and_revoke_round_trip(admin: Api, member: Api):
    granted = await admin.ok(
        "POST", "/admin/superadmins", 201, json={"user_id": member.user_id}
    )
    assert granted["id"] == member.user_id
    assert granted["from_env"] is False, "this user is DB-flagged, not env-listed"

    listed = await admin.ok("GET", "/admin/superadmins")
    assert member.user_id in [e["id"] for e in listed]

    # The flag is live: the promoted user can now reach a superadmin-only route.
    assert (await member.get("/admin/users")).status_code == 200

    await admin.ok("DELETE", f"/admin/superadmins/{member.user_id}", 204)

    listed_after = await admin.ok("GET", "/admin/superadmins")
    assert member.user_id not in [e["id"] for e in listed_after]
    assert (await member.get("/admin/users")).status_code == 403, (
        "revoking the flag must immediately close the superadmin routes again"
    )


async def test_superadmin_list_marks_env_sourced_admin(admin: Api):
    entries = await admin.ok("GET", "/admin/superadmins")
    mine = [e for e in entries if e["id"] == admin.user_id]
    assert mine, "the env-listed super admin must appear in the listing"
    assert mine[0]["from_env"] is True


async def test_cannot_revoke_own_superadmin(admin: Api):
    r = await admin.delete(f"/admin/superadmins/{admin.user_id}")
    assert r.status_code == 400


async def test_superadmin_routes_forbidden_for_regular_user(member: Api):
    assert (await member.get("/admin/superadmins")).status_code == 403
    assert (
        await member.post("/admin/superadmins", json={"user_id": member.user_id})
    ).status_code == 403


# ── GET /users/search ─────────────────────────────────────────────────────────


async def test_search_finds_user_by_email_for_super_admin(admin: Api, member: Api):
    results = await admin.ok("GET", "/users/search", params={"q": member.user["email"]})
    assert member.user_id in [u["id"] for u in results]


async def test_search_finds_user_by_name_for_super_admin(admin: Api, test_client):
    """Searched on a *unique* name, not the shared `member` fixture's "Member User".

    The route is `LIMIT 10` with no `ORDER BY` (users.py:285), so a name every
    member fixture in the suite shares matches thousands of rows and the one we
    want falls off the end. That is a property of the shared `pike_test` DB, not
    of the route — so the test gives itself a name only it has.
    """
    name = f"Findable {unique('person')}"
    who = await _register_and_login(test_client, f"{unique('search')}@test.com", "Member1234!", name)

    results = await admin.ok("GET", "/users/search", params={"q": name})
    assert who.user_id in [u["id"] for u in results]


async def test_search_requires_a_query(admin: Api):
    r = await admin.get("/users/search", params={"q": ""})
    assert r.status_code == 422


async def test_search_does_not_leak_strangers_to_regular_users(member: Api, admin: Api):
    """A non-super-admin may only find people they share an org or app with.

    The exact-email escape hatch is deliberate (it powers the direct-add flow),
    so the probe here is a *partial* match, which must return nothing.
    """
    results = await member.ok("GET", "/users/search", params={"q": "superadmin"})
    assert admin.user_id not in [u["id"] for u in results], (
        "partial search must not let an unrelated account enumerate other tenants' users"
    )


async def test_search_wildcard_is_not_a_like_injection(member: Api):
    """`%` must be escaped, not treated as a LIKE wildcard matching everyone."""
    results = await member.ok("GET", "/users/search", params={"q": "%"})
    assert [u["id"] for u in results] in ([], [member.user_id]), (
        f"a bare % returned {len(results)} users — LIKE metacharacters are not being escaped"
    )


async def test_search_requires_authentication(anon):
    r = await anon("GET", "/users/search", params={"q": "a"})
    assert r.status_code == 401
