"""Module: `app/api/routes/org_integrations.py` — org-level third-party keys.

The same four routes as `app_integrations`, scoped to an organization instead
of an app, and today holding exactly one type: the SendGrid account that sends
org invitation emails, which have no app to borrow a key from.

What differs is the gate. There is no builder surface at org level, so reads
need only `require_org_member` and writes are checked against the *membership
role* — `owner` or `admin`. That makes one identity worth testing carefully:
`require_org_member` hands a user who was invited to an app but never to the
org a **virtual** membership with role `member`, so they can read org context.
This suite pins that it is read standing only.

The rest of the module is a near-copy of the app-level one, down to its
`_validate_metadata`. Where behaviour is shared, the tests say so and point at
the other file rather than restating the reasoning — including the one defect
both copies have.
"""
from __future__ import annotations

import uuid
from datetime import datetime

import pytest
from sqlalchemy import text

from .conftest import Api, unique

pytestmark = pytest.mark.asyncio

#: Org integrations support exactly one type. The list endpoint renders one
#: card per supported type, so this is also the whole response.
SUPPORTED = ["sendgrid"]

SENDER = {"sender_email": "invites@example.com", "sender_name": "Pike Org"}


def _error(response) -> dict:
    body = response.json()
    assert "error" in body, f"not a handled application error: {body}"
    return body["error"]


def _detail(response) -> object:
    body = response.json()
    assert "detail" in body, f"not a FastAPI error: {body}"
    return body["detail"]


def _secret() -> str:
    return f"SG.{uuid.uuid4().hex}"


async def _stored_cipher(org_id: str) -> str | None:
    from ..conftest import TestSessionLocal

    async with TestSessionLocal() as session:
        return (
            await session.execute(
                text(
                    "SELECT encrypted_value FROM org_integrations "
                    "WHERE org_id = :org_id AND integration_type = 'sendgrid'"
                ),
                {"org_id": org_id},
            )
        ).scalar_one_or_none()


async def _org_user(admin: Api, org, role: str) -> Api:
    """A fresh account holding `role` in `org` and nothing else."""
    from .conftest import _register_and_login

    user = await _register_and_login(
        admin.client, f"{unique(role)}@example.com", "OrgUser1234!", f"Org {role}"
    )
    await admin.ok("POST", f"/orgs/{org['id']}/members", 201,
                   json={"user_id": user.user_id, "role": role})
    return user


@pytest.fixture
def url(org) -> str:
    return f"/orgs/{org['id']}/integrations"


@pytest.fixture
async def configured(admin: Api, url) -> dict:
    value = _secret()
    body = await admin.ok("PUT", f"{url}/sendgrid", json={"value": value, "metadata": SENDER})
    return {"value": value, "body": body}


@pytest.fixture
async def org_member(admin: Api, org) -> Api:
    return await _org_user(admin, org, "member")


@pytest.fixture
async def app_only_invitee(admin: Api, org, app, member: Api) -> Api:
    """Invited to an app in the org, never to the org itself.

    `require_org_member` fabricates a membership for this user rather than
    refusing them, so every org route below sees a `member` that has no row.
    """
    roles = await admin.ok("GET", f"/apps/{app['id']}/roles")
    admin_role = next(r for r in roles if r["name"] == "Admin")
    await admin.ok("POST", f"/apps/{app['id']}/members", 201,
                   json={"user_id": member.user_id, "role_id": admin_role["id"]})
    return member


# ── GET /orgs/{org_id}/integrations ───────────────────────────────────────────


async def test_an_org_with_nothing_configured_still_lists_sendgrid(admin: Api, url):
    cards = await admin.ok("GET", url)
    assert [c["integration_type"] for c in cards] == SUPPORTED
    assert cards[0] == {"integration_type": "sendgrid", "configured": False,
                        "metadata": None, "created_at": None, "updated_at": None}


async def test_configuring_sendgrid_marks_the_card(admin: Api, url, configured):
    card = (await admin.ok("GET", url))[0]
    assert card["configured"] is True
    assert card["metadata"] == SENDER
    assert card["created_at"] and card["updated_at"]


async def test_integrations_do_not_leak_between_orgs(admin: Api, url, configured):
    slug = unique("other").replace("_", "-")
    other = await admin.ok("POST", "/orgs", 201, json={"name": f"Org {slug}", "slug": slug})
    assert (await admin.ok("GET", f"/orgs/{other['id']}/integrations"))[0]["configured"] is False


async def test_listing_requires_authentication(anon, url):
    assert (await anon("GET", url)).status_code == 401


async def test_the_routes_never_check_that_the_org_exists(admin: Api):
    """A super admin reading a made-up org gets cards, not a 404.

    `require_org_member` short-circuits on `is_super_admin` and fabricates a
    membership for whatever `org_id` is in the path, and the handlers then only
    ever filter rows by that id — nothing loads the org. Harmless here (an org
    that does not exist has no rows, so the answer is the empty catalogue), but
    recorded because it means "200" from these routes is not evidence the org
    is real.
    """
    cards = await admin.ok("GET", f"/orgs/{uuid.uuid4()}/integrations")
    assert [c["configured"] for c in cards] == [False]


# ── The secret ────────────────────────────────────────────────────────────────


async def test_no_read_returns_the_key(admin: Api, url, configured):
    for path in (url, f"{url}/sendgrid"):
        r = await admin.get(path)
        assert r.status_code == 200
        assert configured["value"] not in r.text


async def test_the_key_is_stored_encrypted_at_rest(org, configured):
    from app.core.encryption import decrypt_secret

    cipher = await _stored_cipher(org["id"])
    assert cipher is not None
    assert configured["value"] not in cipher
    assert decrypt_secret(cipher) == configured["value"]


async def test_rotating_a_key_replaces_it_in_place(admin: Api, org, url, configured):
    from app.core.encryption import decrypt_secret

    rotated = _secret()
    second = await admin.ok("PUT", f"{url}/sendgrid",
                            json={"value": rotated, "metadata": SENDER})

    assert second["created_at"] == configured["body"]["created_at"]
    assert datetime.fromisoformat(second["updated_at"]) > datetime.fromisoformat(
        configured["body"]["updated_at"]
    )
    assert decrypt_secret(await _stored_cipher(org["id"])) == rotated


# ── GET /orgs/{org_id}/integrations/{type} ────────────────────────────────────


async def test_reading_sendgrid_before_it_is_set_is_a_200(admin: Api, url):
    """As at app level, the "Integration not found" arm
    (org_integrations.py:66-67) is unreachable: the answer comes out of
    `list_for_org`, which always emits one entry per supported type."""
    card = await admin.ok("GET", f"{url}/sendgrid")
    assert card["configured"] is False


async def test_reading_an_unsupported_type_is_a_404(admin: Api, url):
    r = await admin.get(f"{url}/anthropic")
    assert r.status_code == 404
    assert "not supported" in _error(r)["message"]


async def test_app_level_types_are_not_org_level_types(admin: Api, url):
    """`anthropic`, `azure_openai`, `azure_blob` and `maps` are all configured
    per app. The two routers share a response model and nothing else, so the
    org router's own `SUPPORTED_TYPES` is the whole list."""
    for integration_type in ("anthropic", "azure_openai", "azure_blob", "maps"):
        assert (await admin.get(f"{url}/{integration_type}")).status_code == 404


# ── PUT ───────────────────────────────────────────────────────────────────────


async def test_writing_an_unsupported_type_is_a_422(admin: Api, url):
    """Not the 404 the reads give — the write treats an unknown type as bad
    input rather than a missing thing.

    The route's own check is also what makes `_validate_metadata`'s trailing
    `raise ValidationError(f"Unsupported integration type: ...")`
    (org_integrations.py:32) dead: nothing that fails it can get that far.
    """
    r = await admin.put(f"{url}/anthropic", json={"value": "sk-ant-test"})
    assert r.status_code == 422
    assert "not supported" in _error(r)["message"]


async def test_sendgrid_requires_a_sender(admin: Api, url):
    r = await admin.put(f"{url}/sendgrid", json={"value": _secret()})
    assert r.status_code == 422
    assert _error(r)["message"] == "SendGrid integration requires sender_email and sender_name"


async def test_metadata_is_normalised_to_the_schema(admin: Api, url):
    body = await admin.ok("PUT", f"{url}/sendgrid", json={
        "value": _secret(), "metadata": {**SENDER, "reply_to": "someone@example.com"},
    })
    assert body["metadata"] == SENDER


async def test_an_empty_value_is_refused_by_the_request_schema(admin: Api, url):
    r = await admin.put(f"{url}/sendgrid", json={"value": "", "metadata": SENDER})
    assert r.status_code == 422
    assert _detail(r)


async def test_a_whitespace_only_value_is_refused_by_the_service(admin: Api, url):
    r = await admin.put(f"{url}/sendgrid", json={"value": "   ", "metadata": SENDER})
    assert r.status_code == 422
    assert _error(r)["message"] == "Integration value must not be empty"


async def test_a_malformed_sender_address_is_a_422_not_a_crash(admin: Api, url):
    """Regression: the org-level copy of _validate_metadata had the same unguarded model
    construction as the app-level one; both now share coerce_metadata.
    """
    r = await admin.put(f"{url}/sendgrid", json={
        "value": _secret(), "metadata": {"sender_email": "not-an-email", "sender_name": "Pike"},
    })
    assert r.status_code == 422


# ── DELETE ────────────────────────────────────────────────────────────────────


async def test_deleting_returns_the_card_to_unconfigured(admin: Api, org, url, configured):
    await admin.ok("DELETE", f"{url}/sendgrid", 204)
    assert (await admin.ok("GET", url))[0]["configured"] is False
    assert await _stored_cipher(org["id"]) is None


async def test_deleting_what_was_never_configured_is_a_404(admin: Api, url):
    r = await admin.delete(f"{url}/sendgrid")
    assert r.status_code == 404
    assert _error(r)["message"] == "Integration not found"


async def test_deleting_an_unsupported_type_is_a_404(admin: Api, url):
    r = await admin.delete(f"{url}/anthropic")
    assert r.status_code == 404
    assert "not supported" in _error(r)["message"]


# ── Access control ────────────────────────────────────────────────────────────


async def test_an_ordinary_org_member_may_read_the_card(org_member: Api, url, configured):
    """Reads are gated on membership alone. The sender address and the fact an
    account is wired up are org context; only the key is privileged."""
    card = (await org_member.ok("GET", url))[0]
    assert card["configured"] is True
    assert card["metadata"] == SENDER
    assert configured["value"] not in str(card)


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
async def test_an_ordinary_org_member_may_not_write(org_member: Api, url, configured, method):
    r = await org_member.request(method, f"{url}/sendgrid",
                                 json={"value": _secret(), "metadata": SENDER})
    assert r.status_code == 403
    assert _error(r)["message"] == "Only org owners/admins can manage org integrations"


@pytest.mark.parametrize("role", ["owner", "admin"])
async def test_owners_and_admins_may_write(admin: Api, org, url, role):
    from app.core.encryption import decrypt_secret

    user = await _org_user(admin, org, role)
    value = _secret()
    body = await user.ok("PUT", f"{url}/sendgrid", json={"value": value, "metadata": SENDER})
    assert body["configured"] is True
    assert decrypt_secret(await _stored_cipher(org["id"])) == value
    await user.ok("DELETE", f"{url}/sendgrid", 204)


async def test_an_app_only_invitee_may_read_the_card(app_only_invitee: Api, url, configured):
    assert (await app_only_invitee.ok("GET", url))[0]["configured"] is True


async def test_an_app_only_invitee_may_not_write(app_only_invitee: Api, url, configured):
    """Their virtual membership is minted with role `member` whatever their app
    role is — this user is the app's **Admin** — so the write gate sees exactly
    what it would see for an ordinary org member. Standing in an app is not
    standing in the org that contains it.
    """
    r = await app_only_invitee.put(f"{url}/sendgrid",
                                   json={"value": _secret(), "metadata": SENDER})
    assert r.status_code == 403
    assert _error(r)["message"] == "Only org owners/admins can manage org integrations"


@pytest.mark.parametrize("method", ["GET", "PUT", "DELETE"])
async def test_a_stranger_is_refused_every_route(member: Api, org, url, configured, method):
    r = await member.request(method, f"{url}/sendgrid" if method != "GET" else url,
                             json={"value": _secret(), "metadata": SENDER})
    assert r.status_code == 403
    assert f"not a member of org {org['id']}" in _error(r)["message"]
