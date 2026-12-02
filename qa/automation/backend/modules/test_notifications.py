"""Module: `app/api/routes/notifications.py` — the in-app inbox.

There is no API that creates a notification, so nothing here can be set up by
POSTing a fixture: every notification in these tests is produced the way the
product produces them, by running a workflow whose action is
`send_notification`. That makes this file a check on the whole chain —
engine → `data_db_for_app` → inbox — rather than on five CRUD handlers.

Why the inbox owner is never the super admin
--------------------------------------------
Every route fans out over `data_dbs_for_user`, which derives the caller's
shards from their literal `org_memberships` rows. Super admins hold only
*implicit* membership and have no such row, so their inbox is structurally
empty no matter what was addressed to them. The suite therefore uses an
identity with a real membership, and pins the super-admin case separately.
"""
from __future__ import annotations

import uuid

import pytest

from .conftest import API, Api, unique

pytestmark = pytest.mark.asyncio


def _notify_graph(title: str, message: str, user_id: str) -> dict:
    """A one-action graph that notifies exactly one user."""
    return {
        "nodes": [
            {
                "id": "n1",
                "node_type": "action",
                "label": "Notify",
                "action_type": "send_notification",
                "action_config": {
                    "title": title,
                    "message": message,
                    "recipient_type": "specific_user",
                    "recipient_user_id": user_id,
                },
                "position_x": 0.0,
                "position_y": 0.0,
            }
        ],
        "flow_graph": {"nodes": [{"id": "n1"}], "edges": []},
    }


async def _notify(
    admin: Api, app_id: str, title: str, message: str, user_id: str, record: dict | None = None
) -> None:
    """Run a workflow that drops one notification into `user_id`'s inbox."""
    workflow = await admin.ok(
        "POST", f"/apps/{app_id}/workflows", 201,
        json={"name": unique("Notifier"), "trigger_type": "manual"},
    )
    await admin.ok(
        "PUT", f"/workflows/{workflow['id']}/graph",
        json=_notify_graph(title, message, user_id),
    )
    result = await admin.ok(
        "POST", f"/workflows/{workflow['id']}/run", json={"record": record or {}}
    )
    assert result["status"] == "success", f"the notifying workflow failed: {result}"


async def _join_org(admin: Api, org_id: str, user_id: str, role: str = "member") -> None:
    await admin.ok(
        "POST", f"/orgs/{org_id}/members", 201, json={"user_id": user_id, "role": role}
    )


@pytest.fixture
async def recipient(admin: Api, org, member: Api) -> Api:
    """An ordinary user with a real org membership — i.e. a reachable inbox."""
    await _join_org(admin, org["id"], member.user_id)
    return member


@pytest.fixture
async def bystander(admin: Api, org) -> Api:
    """A second real org member, for the "not your inbox" half of each rule."""
    email = f"{unique('bystander')}@example.com"
    password = "Bystander1234!"
    reg = await admin.client.post(
        f"{API}/auth/register",
        json={"email": email, "password": password, "full_name": "Bystander"},
    )
    assert reg.status_code in (201, 400, 409), reg.text
    login = await admin.client.post(
        f"{API}/auth/login", json={"email": email, "password": password}
    )
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    me = (await admin.client.get(f"{API}/users/me", headers=headers)).json()

    await _join_org(admin, org["id"], me["id"])
    return Api(admin.client, headers, me)


@pytest.fixture
async def notification(admin: Api, app, recipient: Api) -> dict:
    """One unread notification addressed to `recipient`."""
    title = unique("Heads up")
    await _notify(admin, app["id"], title, "Something happened.", recipient.user_id)

    inbox = await recipient.ok("GET", "/notifications", params={"limit": 200})
    match = next((n for n in inbox if n["title"] == title), None)
    assert match is not None, f"the workflow ran but no notification arrived: {inbox[:3]}"
    return match


# ── GET /notifications ────────────────────────────────────────────────────────


async def test_a_workflow_notification_reaches_the_inbox(app, recipient: Api, notification):
    assert notification["user_id"] == recipient.user_id
    assert notification["app_id"] == app["id"], (
        "a notification must carry the app it came from, or the UI cannot link back"
    )
    assert notification["message"] == "Something happened."
    assert notification["is_read"] is False, "a new notification must arrive unread"
    assert notification["created_at"], "an undated notification cannot be ordered"


async def test_tokens_in_the_title_are_rendered(
    admin: Api, app, recipient: Api, table_with_fields
):
    """`title` and `message` support `{{field}}` tokens from the triggering record."""
    col = table_with_fields["field_names"]["text"]
    marker = unique("rendered")
    await _notify(
        admin, app["id"], "Re: {{" + col + "}}", "body", recipient.user_id,
        record={col: marker},
    )

    inbox = await recipient.ok("GET", "/notifications", params={"limit": 200})
    assert any(n["title"] == f"Re: {marker}" for n in inbox), (
        f"the token was not substituted: {[n['title'] for n in inbox[:5]]}"
    )


async def test_an_inbox_only_shows_its_own_owner(bystander: Api, notification):
    """`notification` was addressed to `recipient`; `bystander` must not see it."""
    inbox = await bystander.ok("GET", "/notifications", params={"limit": 200})
    assert notification["id"] not in [n["id"] for n in inbox], (
        "one user's notification appeared in another user's inbox"
    )
    assert all(n["user_id"] == bystander.user_id for n in inbox)


async def test_a_notification_is_addressed_to_the_named_recipient(
    admin: Api, app, recipient: Api, bystander: Api
):
    title = unique("For the recipient")
    await _notify(admin, app["id"], title, "yours", recipient.user_id)

    inbox = await recipient.ok("GET", "/notifications", params={"limit": 200})
    assert any(n["title"] == title for n in inbox), (
        "recipient_user_id did not route the notification to that user"
    )

    other = await bystander.ok("GET", "/notifications", params={"limit": 200})
    assert not any(n["title"] == title for n in other), (
        "a notification addressed to one user was broadcast to another"
    )


async def test_list_respects_limit(admin: Api, app, recipient: Api):
    for _ in range(3):
        await _notify(admin, app["id"], unique("n"), "m", recipient.user_id)
    assert len(await recipient.ok("GET", "/notifications", params={"limit": 2})) <= 2


async def test_list_is_newest_first(admin: Api, app, recipient: Api):
    """The merge across shards has to re-sort; a per-shard sort is not enough."""
    for _ in range(3):
        await _notify(admin, app["id"], unique("ordered"), "m", recipient.user_id)

    inbox = await recipient.ok("GET", "/notifications", params={"limit": 50})
    stamps = [n["created_at"] for n in inbox]
    assert stamps == sorted(stamps, reverse=True), f"inbox is not newest-first: {stamps[:5]}"


async def test_unread_only_excludes_read_notifications(recipient: Api, notification):
    await recipient.ok("POST", f"/notifications/{notification['id']}/read")

    unread = await recipient.ok(
        "GET", "/notifications", params={"unread_only": True, "limit": 200}
    )
    assert notification["id"] not in [n["id"] for n in unread]
    assert all(n["is_read"] is False for n in unread), (
        "unread_only returned notifications that are marked read"
    )


async def test_list_rejects_a_bad_limit(recipient: Api):
    assert (await recipient.get("/notifications", params={"limit": 0})).status_code == 422
    assert (await recipient.get("/notifications", params={"limit": 201})).status_code == 422


# ── GET /notifications/unread-count ───────────────────────────────────────────


async def test_unread_count_tracks_the_inbox(recipient: Api, notification):
    before = (await recipient.ok("GET", "/notifications/unread-count"))["count"]
    assert before >= 1, "an unread notification exists but the count says otherwise"

    await recipient.ok("POST", f"/notifications/{notification['id']}/read")
    after = (await recipient.ok("GET", "/notifications/unread-count"))["count"]
    assert after == before - 1, f"the count did not follow the read ({before} -> {after})"


async def test_unread_count_is_per_user(bystander: Api, notification):
    count = (await bystander.ok("GET", "/notifications/unread-count"))["count"]
    assert count == 0, "another user's unread notifications were counted"


# ── POST /notifications/{id}/read ─────────────────────────────────────────────


async def test_mark_read(recipient: Api, notification):
    await recipient.ok("POST", f"/notifications/{notification['id']}/read")
    inbox = await recipient.ok("GET", "/notifications", params={"limit": 200})
    updated = next(n for n in inbox if n["id"] == notification["id"])
    assert updated["is_read"] is True


async def test_marking_read_twice_is_harmless(recipient: Api, notification):
    await recipient.ok("POST", f"/notifications/{notification['id']}/read")
    await recipient.ok("POST", f"/notifications/{notification['id']}/read")
    inbox = await recipient.ok("GET", "/notifications", params={"limit": 200})
    assert next(n for n in inbox if n["id"] == notification["id"])["is_read"] is True


async def test_another_user_cannot_mark_your_notification_read(
    recipient: Api, bystander: Api, notification
):
    """The UPDATE is scoped by user_id, so a foreign call is a silent no-op."""
    await bystander.ok("POST", f"/notifications/{notification['id']}/read")

    inbox = await recipient.ok("GET", "/notifications", params={"limit": 200})
    still = next(n for n in inbox if n["id"] == notification["id"])
    assert still["is_read"] is False, "another user marked this notification read"


async def test_marking_an_unknown_id_read_is_a_no_op(recipient: Api):
    body = await recipient.ok("POST", f"/notifications/{uuid.uuid4()}/read")
    assert body == {"ok": True}


# ── POST /notifications/read-all ──────────────────────────────────────────────


async def test_read_all_clears_the_unread_count(admin: Api, app, recipient: Api):
    for _ in range(3):
        await _notify(admin, app["id"], unique("bulk"), "m", recipient.user_id)
    assert (await recipient.ok("GET", "/notifications/unread-count"))["count"] >= 3

    await recipient.ok("POST", "/notifications/read-all")
    assert (await recipient.ok("GET", "/notifications/unread-count"))["count"] == 0


async def test_read_all_does_not_touch_another_users_inbox(
    admin: Api, app, recipient: Api, bystander: Api, notification
):
    await _notify(admin, app["id"], unique("theirs"), "m", bystander.user_id)
    assert (await bystander.ok("GET", "/notifications/unread-count"))["count"] >= 1

    await recipient.ok("POST", "/notifications/read-all")

    assert (await bystander.ok("GET", "/notifications/unread-count"))["count"] >= 1, (
        "one user's read-all cleared another user's unread notifications"
    )


# ── DELETE /notifications/{id} ────────────────────────────────────────────────


async def test_delete_notification(recipient: Api, notification):
    await recipient.ok("DELETE", f"/notifications/{notification['id']}", 204)
    inbox = await recipient.ok("GET", "/notifications", params={"limit": 200})
    assert notification["id"] not in [n["id"] for n in inbox]


async def test_another_user_cannot_delete_your_notification(
    recipient: Api, bystander: Api, notification
):
    await bystander.delete(f"/notifications/{notification['id']}")

    inbox = await recipient.ok("GET", "/notifications", params={"limit": 200})
    assert notification["id"] in [n["id"] for n in inbox], (
        "another user deleted this notification"
    )


async def test_deleting_an_unknown_id_is_harmless(recipient: Api):
    r = await recipient.delete(f"/notifications/{uuid.uuid4()}")
    assert r.status_code == 204, "an unknown id should be a no-op, not an error"


# ── Delivery to implicit members ──────────────────────────────────────────────


async def test_a_super_admin_can_see_a_notification_addressed_to_them(admin: Api, app):
    """Regression: data_dbs_for_user once listed only literal org_memberships rows, so a
    super admin's inbox was empty while the rows sat on a shard, written and
    unreachable.
    """
    title = unique("For the super admin")
    await _notify(admin, app["id"], title, "yours", admin.user_id)

    inbox = await admin.ok("GET", "/notifications", params={"limit": 200})
    assert any(n["title"] == title for n in inbox), (
        f"the notification was written but is unreachable: {inbox[:3]}"
    )


# ── Auth ──────────────────────────────────────────────────────────────────────


async def test_notification_routes_require_authentication(anon):
    assert (await anon("GET", "/notifications")).status_code == 401
    assert (await anon("GET", "/notifications/unread-count")).status_code == 401
    assert (await anon("POST", "/notifications/read-all")).status_code == 401
    assert (await anon("DELETE", f"/notifications/{uuid.uuid4()}")).status_code == 401
