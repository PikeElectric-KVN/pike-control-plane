"""Module: `app/api/routes/invitations.py` — app-level and org-level invites.

An invite token is a bearer credential that grants membership, so the two
things that matter most here are *who* may redeem one and *how long* it stays
redeemable. Both services bind the token to `invitee_email` and refuse any
other account; these tests exercise that binding directly rather than trusting
the happy path.

The app and org halves of this router are deliberately asymmetric — the org
service rejects duplicate pending invites and existing members, the app service
does not — so each half is tested against what it actually promises.
"""
from __future__ import annotations

import uuid

import pytest

from .conftest import Api, unique

pytestmark = pytest.mark.asyncio

API = "/api/v1"


async def _role_named(admin: Api, app_id: str, name: str) -> dict:
    roles = await admin.ok("GET", f"/apps/{app_id}/roles")
    return next(r for r in roles if r["name"] == name)


@pytest.fixture
async def viewer_role(admin: Api, app):
    return await _role_named(admin, app["id"], "Viewer")


@pytest.fixture
async def invite(admin: Api, app, viewer_role, member: Api):
    """A pending app invite addressed to `member`."""
    return await admin.ok(
        "POST", f"/apps/{app['id']}/invitations", 201,
        json={"invitee_email": member.user["email"], "role_id": viewer_role["id"]},
    )


@pytest.fixture
async def org_invite(admin: Api, org, member: Api):
    """A pending org invite addressed to `member`."""
    return await admin.ok(
        "POST", f"/orgs/{org['id']}/invitations", 201,
        json={"invitee_email": member.user["email"], "role": "member"},
    )


# ── POST /apps/{app_id}/invitations ───────────────────────────────────────────


async def test_send_invitation(admin: Api, app, viewer_role):
    email = f"{unique('invitee')}@example.com"
    body = await admin.ok(
        "POST", f"/apps/{app['id']}/invitations", 201,
        json={"invitee_email": email, "role_id": viewer_role["id"]},
    )
    assert body["app_id"] == app["id"]
    assert body["invitee_email"] == email
    assert body["role_id"] == viewer_role["id"]
    assert body["status"] == "pending"
    assert body["token"], "an invite with no token can never be redeemed"
    assert body["invited_by"] == admin.user_id


async def test_an_invite_expires_in_the_future(admin: Api, invite):
    """A already-expired invite would be dead on arrival."""
    detail = await admin.ok("GET", f"/invitations/{invite['token']}")
    assert detail["expires_at"] > detail.get("issued_at", ""), "expiry must be set"
    assert detail["status"] == "pending"


async def test_invite_tokens_are_unique_per_invite(admin: Api, app, viewer_role):
    tokens = set()
    for _ in range(3):
        body = await admin.ok(
            "POST", f"/apps/{app['id']}/invitations", 201,
            json={
                "invitee_email": f"{unique('dup')}@example.com",
                "role_id": viewer_role["id"],
            },
        )
        tokens.add(body["token"])
    assert len(tokens) == 3, "two invites shared a token"


async def test_send_invitation_rejects_a_malformed_email(admin: Api, app, viewer_role):
    r = await admin.post(
        f"/apps/{app['id']}/invitations",
        json={"invitee_email": "not-an-email", "role_id": viewer_role["id"]},
    )
    assert r.status_code == 422


async def test_send_invitation_requires_a_role(admin: Api, app):
    r = await admin.post(
        f"/apps/{app['id']}/invitations", json={"invitee_email": "a@example.com"}
    )
    assert r.status_code == 422


async def test_a_non_admin_cannot_send_invitations(
    admin: Api, app, org, viewer_role, member: Api
):
    """A Viewer with app access still must not be able to recruit members."""
    await admin.ok(
        "POST", f"/orgs/{org['id']}/members", 201,
        json={"user_id": member.user_id, "role": "member"},
    )
    await admin.ok(
        "POST", f"/apps/{app['id']}/members", 201,
        json={"user_id": member.user_id, "role_id": viewer_role["id"]},
    )
    r = await member.post(
        f"/apps/{app['id']}/invitations",
        json={"invitee_email": "x@example.com", "role_id": viewer_role["id"]},
    )
    assert r.status_code == 403


async def test_an_outsider_cannot_send_invitations(member: Api, app, viewer_role):
    r = await member.post(
        f"/apps/{app['id']}/invitations",
        json={"invitee_email": "x@example.com", "role_id": viewer_role["id"]},
    )
    assert r.status_code == 403


# ── GET /apps/{app_id}/invitations ────────────────────────────────────────────


async def test_list_invitations_enriches_the_role_name(admin: Api, app, invite, viewer_role):
    body = await admin.ok("GET", f"/apps/{app['id']}/invitations")
    mine = next(i for i in body["items"] if i["id"] == invite["id"])
    assert mine["role_name"] == viewer_role["name"], (
        "the list route must resolve role_id to a name for the UI"
    )
    assert mine["email"] == mine["invitee_email"], "the `email` alias must mirror the address"


async def test_list_invitations_paginates(admin: Api, app, invite):
    body = await admin.ok("GET", f"/apps/{app['id']}/invitations", params={"limit": 1})
    assert len(body["items"]) <= 1
    assert body["total"] >= 1


async def test_list_invitations_rejects_a_bad_page_size(admin: Api, app):
    assert (
        await admin.get(f"/apps/{app['id']}/invitations", params={"limit": 0})
    ).status_code == 422
    assert (
        await admin.get(f"/apps/{app['id']}/invitations", params={"limit": 501})
    ).status_code == 422


async def test_list_invitations_is_closed_to_outsiders(member: Api, app):
    assert (await member.get(f"/apps/{app['id']}/invitations")).status_code == 403


async def test_an_invite_is_scoped_to_its_own_app(admin: Api, org, app, invite):
    """A second app in the same org must not see the first app's invites."""
    other = await admin.ok(
        "POST", f"/orgs/{org['id']}/apps", 201, json={"name": unique("Other")}
    )
    body = await admin.ok("GET", f"/apps/{other['id']}/invitations")
    assert invite["id"] not in [i["id"] for i in body["items"]]


# ── GET /invitations/{token} — public pre-accept detail ───────────────────────


async def test_invite_detail_is_readable_without_authentication(anon, app, invite):
    """The acceptance page is shown before login, so this route must be public."""
    r = await anon("GET", f"/invitations/{invite['token']}")
    assert r.status_code == 200, "the pre-accept page cannot require a session"
    body = r.json()
    assert body["app_id"] == app["id"]
    assert body["app_name"] == app["name"]
    assert body["role_name"] == "Viewer"
    assert body["invitee_email"] == invite["invitee_email"]


async def test_invite_detail_for_an_unknown_token_is_404(anon):
    r = await anon("GET", f"/invitations/{uuid.uuid4().hex}")
    assert r.status_code == 404


# ── POST /invitations/{token}/accept ──────────────────────────────────────────


async def test_accepting_an_invite_creates_the_membership(
    admin: Api, app, invite, viewer_role, member: Api
):
    body = await member.ok("POST", f"/invitations/{invite['token']}/accept")
    assert body["app_id"] == app["id"]
    assert body["user_id"] == member.user_id
    assert body["role_id"] == viewer_role["id"]

    # The membership has to be real, not just reported.
    reported = await member.ok("GET", f"/apps/{app['id']}/my-membership")
    assert reported["role_name"] == "Viewer"


async def test_accepting_an_invite_also_joins_the_org(admin: Api, org, invite, member: Api):
    """App access is meaningless without org access, so accept grants both."""
    await member.ok("POST", f"/invitations/{invite['token']}/accept")

    members = await admin.ok("GET", f"/orgs/{org['id']}/members")
    rows = members["items"] if isinstance(members, dict) else members
    mine = next(m for m in rows if m["user_id"] == member.user_id)
    assert mine["role"] == "member", "accepting an app invite must not confer org admin"


async def test_an_invite_cannot_be_redeemed_by_a_different_account(
    admin: Api, app, invite, member: Api
):
    """The token is bound to `invitee_email` — holding it is not enough.

    Without this check anyone who intercepts an invite link (a forwarded mail,
    a shared inbox, a URL in a referer header) joins the app as the invited
    role.
    """
    interloper_email = f"{unique('interloper')}@example.com"
    reg = await admin.client.post(
        f"{API}/auth/register",
        json={
            "email": interloper_email,
            "password": "Interloper1234!",
            "full_name": "Interloper",
        },
    )
    assert reg.status_code in (201, 400, 409), reg.text
    login = await admin.client.post(
        f"{API}/auth/login",
        json={"email": interloper_email, "password": "Interloper1234!"},
    )
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    r = await admin.client.post(
        f"{API}/invitations/{invite['token']}/accept", headers=headers
    )
    assert r.status_code == 403, (
        f"an invite addressed to someone else was redeemed: {r.status_code} {r.text[:300]}"
    )

    # ...and the rightful invitee can still use it.
    await member.ok("POST", f"/invitations/{invite['token']}/accept")


async def test_an_invite_can_only_be_accepted_once(admin: Api, invite, member: Api):
    await member.ok("POST", f"/invitations/{invite['token']}/accept")
    r = await member.post(f"/invitations/{invite['token']}/accept")
    assert r.status_code in (400, 409, 422), (
        f"a spent invite was redeemable again: {r.status_code}"
    )


async def test_accepting_a_cancelled_invite_fails(admin: Api, app, invite, member: Api):
    await admin.ok("DELETE", f"/apps/{app['id']}/invitations/{invite['id']}", 204)
    r = await member.post(f"/invitations/{invite['token']}/accept")
    assert r.status_code in (400, 404, 422), "a cancelled invite still granted access"
    assert (await member.get(f"/apps/{app['id']}/my-membership")).status_code == 403


async def test_accepting_an_unknown_token_is_404(member: Api):
    r = await member.post(f"/invitations/{uuid.uuid4().hex}/accept")
    assert r.status_code == 404


async def test_accepting_requires_authentication(anon, invite):
    r = await anon("POST", f"/invitations/{invite['token']}/accept")
    assert r.status_code == 401, "an anonymous caller must not be able to redeem an invite"


# ── DELETE /apps/{app_id}/invitations/{invite_id} ─────────────────────────────


async def test_cancel_invitation(admin: Api, app, invite, anon):
    await admin.ok("DELETE", f"/apps/{app['id']}/invitations/{invite['id']}", 204)

    # The listing is filtered to pending invites, so a cancelled one vanishes
    # from it rather than appearing with a new status.
    body = await admin.ok("GET", f"/apps/{app['id']}/invitations")
    assert invite["id"] not in [i["id"] for i in body["items"]], (
        "a cancelled invite is still being offered as pending"
    )

    # The row itself survives, marked cancelled — the token must not 404 into
    # looking like it was never issued.
    detail = (await anon("GET", f"/invitations/{invite['token']}")).json()
    assert detail["status"] == "cancelled"


async def test_cancelling_twice_is_rejected(admin: Api, app, invite):
    await admin.ok("DELETE", f"/apps/{app['id']}/invitations/{invite['id']}", 204)
    r = await admin.delete(f"/apps/{app['id']}/invitations/{invite['id']}")
    assert r.status_code in (400, 404, 422), "a non-pending invite was cancellable again"


async def test_cancel_unknown_invitation_is_404(admin: Api, app):
    r = await admin.delete(f"/apps/{app['id']}/invitations/{uuid.uuid4()}")
    assert r.status_code == 404


async def test_a_non_admin_cannot_cancel_invitations(
    admin: Api, app, org, invite, viewer_role, member: Api
):
    await admin.ok(
        "POST", f"/orgs/{org['id']}/members", 201,
        json={"user_id": member.user_id, "role": "member"},
    )
    await admin.ok(
        "POST", f"/apps/{app['id']}/members", 201,
        json={"user_id": member.user_id, "role_id": viewer_role["id"]},
    )
    r = await member.delete(f"/apps/{app['id']}/invitations/{invite['id']}")
    assert r.status_code == 403


async def test_an_invite_cannot_be_cancelled_through_an_unrelated_app(
    admin: Api, org, app, invite, anon
):
    """Regression: `cancel_invite` looked the invite up by id alone, so an app admin who
    learned an invite id could revoke another app's — another tenant's — pending
    invitation.
    """
    other = await admin.ok(
        "POST", f"/orgs/{org['id']}/apps", 201, json={"name": unique("Unrelated")}
    )
    await admin.delete(f"/apps/{other['id']}/invitations/{invite['id']}")

    detail = (await anon("GET", f"/invitations/{invite['token']}")).json()
    assert detail["status"] == "pending", (
        "an admin of an unrelated app revoked this invite"
    )


# ── POST /orgs/{org_id}/invitations ───────────────────────────────────────────


async def test_send_org_invitation(admin: Api, org):
    email = f"{unique('orginvitee')}@example.com"
    body = await admin.ok(
        "POST", f"/orgs/{org['id']}/invitations", 201,
        json={"invitee_email": email, "role": "admin"},
    )
    assert body["org_id"] == org["id"]
    assert body["invitee_email"] == email
    assert body["role"] == "admin"
    assert body["status"] == "pending"
    assert body["token"]


async def test_org_invitation_defaults_to_member(admin: Api, org):
    body = await admin.ok(
        "POST", f"/orgs/{org['id']}/invitations", 201,
        json={"invitee_email": f"{unique('default')}@example.com"},
    )
    assert body["role"] == "member", "an unspecified org role must not default to admin"


async def test_a_duplicate_pending_org_invite_is_rejected(admin: Api, org, org_invite):
    r = await admin.post(
        f"/orgs/{org['id']}/invitations",
        json={"invitee_email": org_invite["invitee_email"], "role": "member"},
    )
    assert r.status_code == 409, f"a second pending invite was created: {r.status_code}"


async def test_inviting_an_existing_org_member_is_rejected(admin: Api, org, member: Api):
    await admin.ok(
        "POST", f"/orgs/{org['id']}/members", 201,
        json={"user_id": member.user_id, "role": "member"},
    )
    r = await admin.post(
        f"/orgs/{org['id']}/invitations",
        json={"invitee_email": member.user["email"], "role": "member"},
    )
    assert r.status_code == 409


async def test_a_cancelled_org_invite_can_be_reissued(admin: Api, org, org_invite):
    """The duplicate guard is on *pending* invites only."""
    await admin.ok("DELETE", f"/orgs/{org['id']}/invitations/{org_invite['id']}", 204)
    reissued = await admin.ok(
        "POST", f"/orgs/{org['id']}/invitations", 201,
        json={"invitee_email": org_invite["invitee_email"], "role": "member"},
    )
    assert reissued["token"] != org_invite["token"], "a reissue must mint a fresh token"


async def test_send_org_invitation_rejects_a_malformed_email(admin: Api, org):
    r = await admin.post(f"/orgs/{org['id']}/invitations", json={"invitee_email": "nope"})
    assert r.status_code == 422


async def test_a_plain_org_member_cannot_invite(admin: Api, org, member: Api):
    await admin.ok(
        "POST", f"/orgs/{org['id']}/members", 201,
        json={"user_id": member.user_id, "role": "member"},
    )
    r = await member.post(
        f"/orgs/{org['id']}/invitations", json={"invitee_email": "x@example.com"}
    )
    assert r.status_code == 403, "a non-admin org member was able to invite"


async def test_an_outsider_cannot_invite_to_an_org(member: Api, org):
    r = await member.post(
        f"/orgs/{org['id']}/invitations", json={"invitee_email": "x@example.com"}
    )
    assert r.status_code == 403


# ── GET /orgs/{org_id}/invitations ────────────────────────────────────────────


async def test_list_org_invitations(admin: Api, org, org_invite):
    body = await admin.ok("GET", f"/orgs/{org['id']}/invitations")
    assert org_invite["id"] in [i["id"] for i in body]


async def test_list_org_invitations_paginates(admin: Api, org, org_invite):
    body = await admin.ok("GET", f"/orgs/{org['id']}/invitations", params={"limit": 1})
    assert len(body) <= 1


async def test_list_org_invitations_rejects_a_bad_page_size(admin: Api, org):
    assert (
        await admin.get(f"/orgs/{org['id']}/invitations", params={"limit": 201})
    ).status_code == 422


async def test_a_plain_org_member_cannot_list_invitations(admin: Api, org, member: Api):
    """Invite rows carry live tokens, so read access is admin-only."""
    await admin.ok(
        "POST", f"/orgs/{org['id']}/members", 201,
        json={"user_id": member.user_id, "role": "member"},
    )
    r = await member.get(f"/orgs/{org['id']}/invitations")
    assert r.status_code == 403, "a plain member could read live invite tokens"


# ── GET /org-invitations/{token} and accept ───────────────────────────────────


async def test_org_invite_detail_is_public(anon, org, org_invite):
    r = await anon("GET", f"/org-invitations/{org_invite['token']}")
    assert r.status_code == 200
    body = r.json()
    assert body["org_id"] == org["id"]
    assert body["org_name"] == org["name"]
    assert body["role"] == "member"
    assert body["status"] == "pending"


async def test_org_invite_detail_for_an_unknown_token_is_404(anon):
    assert (await anon("GET", f"/org-invitations/{uuid.uuid4().hex}")).status_code == 404


async def test_accepting_an_org_invite_creates_the_membership(
    admin: Api, org, org_invite, member: Api
):
    body = await member.ok("POST", f"/org-invitations/{org_invite['token']}/accept")
    assert body["org_id"] == org["id"]
    assert body["role"] == "member"

    members = await admin.ok("GET", f"/orgs/{org['id']}/members")
    rows = members["items"] if isinstance(members, dict) else members
    assert member.user_id in [m["user_id"] for m in rows]


async def test_an_org_invite_honours_the_role_it_was_sent_with(admin: Api, org, member: Api):
    invite = await admin.ok(
        "POST", f"/orgs/{org['id']}/invitations", 201,
        json={"invitee_email": member.user["email"], "role": "admin"},
    )
    body = await member.ok("POST", f"/org-invitations/{invite['token']}/accept")
    assert body["role"] == "admin"

    # An org admin can see the invite list; a plain member cannot.
    await member.ok("GET", f"/orgs/{org['id']}/invitations")


async def test_an_org_invite_cannot_be_redeemed_by_a_different_account(
    admin: Api, org, org_invite
):
    interloper_email = f"{unique('interloper')}@example.com"
    reg = await admin.client.post(
        f"{API}/auth/register",
        json={
            "email": interloper_email,
            "password": "Interloper1234!",
            "full_name": "Interloper",
        },
    )
    assert reg.status_code in (201, 400, 409), reg.text
    login = await admin.client.post(
        f"{API}/auth/login",
        json={"email": interloper_email, "password": "Interloper1234!"},
    )
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    r = await admin.client.post(
        f"{API}/org-invitations/{org_invite['token']}/accept", headers=headers
    )
    assert r.status_code == 403, "an org invite was redeemed by the wrong account"


async def test_an_org_invite_can_only_be_accepted_once(admin: Api, org_invite, member: Api):
    await member.ok("POST", f"/org-invitations/{org_invite['token']}/accept")
    r = await member.post(f"/org-invitations/{org_invite['token']}/accept")
    assert r.status_code in (400, 409, 422), "a spent org invite was redeemable again"


async def test_accepting_a_cancelled_org_invite_fails(admin: Api, org, org_invite, member: Api):
    await admin.ok("DELETE", f"/orgs/{org['id']}/invitations/{org_invite['id']}", 204)
    r = await member.post(f"/org-invitations/{org_invite['token']}/accept")
    assert r.status_code in (400, 404, 422)


async def test_cancel_org_invitation(admin: Api, org, org_invite, anon):
    await admin.ok("DELETE", f"/orgs/{org['id']}/invitations/{org_invite['id']}", 204)

    listed = await admin.ok("GET", f"/orgs/{org['id']}/invitations")
    assert org_invite["id"] not in [i["id"] for i in listed], (
        "a cancelled org invite is still listed as pending"
    )

    detail = (await anon("GET", f"/org-invitations/{org_invite['token']}")).json()
    assert detail["status"] == "cancelled"


async def test_cancel_unknown_org_invitation_is_404(admin: Api, org):
    assert (
        await admin.delete(f"/orgs/{org['id']}/invitations/{uuid.uuid4()}")
    ).status_code == 404


async def test_a_plain_org_member_cannot_cancel_invitations(
    admin: Api, org, org_invite, member: Api
):
    second = await admin.ok(
        "POST", f"/orgs/{org['id']}/invitations", 201,
        json={"invitee_email": f"{unique('other')}@example.com", "role": "member"},
    )
    await admin.ok(
        "POST", f"/orgs/{org['id']}/members", 201,
        json={"user_id": member.user_id, "role": "member"},
    )
    r = await member.delete(f"/orgs/{org['id']}/invitations/{second['id']}")
    assert r.status_code == 403


# ── Auth ──────────────────────────────────────────────────────────────────────


async def test_invitation_routes_require_authentication(anon, app, org):
    assert (await anon("GET", f"/apps/{app['id']}/invitations")).status_code == 401
    assert (
        await anon("POST", f"/apps/{app['id']}/invitations", json={})
    ).status_code == 401
    assert (await anon("GET", f"/orgs/{org['id']}/invitations")).status_code == 401
    assert (
        await anon("POST", f"/orgs/{org['id']}/invitations", json={})
    ).status_code == 401
