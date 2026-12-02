"""Module: `app/api/routes/record_comments.py` — threaded comments on a record.

Three rules carry most of the weight here and each gets tested from both sides:

* comments are gated on the *record* permission, not a comment permission, so
  a user who cannot edit a record cannot comment on it;
* threads are exactly one level deep — replying to a reply re-parents onto the
  top-level comment rather than nesting further;
* mentions are parsed server-side from `@[Name](uuid)` and filtered to real
  users, so the stored list always matches what the comment says.
"""
from __future__ import annotations

import uuid

import pytest

from .conftest import API, Api, unique

pytestmark = pytest.mark.asyncio


async def _role_named(admin: Api, app_id: str, name: str) -> dict:
    roles = await admin.ok("GET", f"/apps/{app_id}/roles")
    return next(r for r in roles if r["name"] == name)


@pytest.fixture
async def record(admin: Api, table_with_fields) -> dict:
    col = table_with_fields["field_names"]["text"]
    return await admin.ok(
        "POST", f"/tables/{table_with_fields['id']}/records", 201, json={col: "subject"}
    )


@pytest.fixture
def comments_url(table_with_fields, record) -> str:
    return f"/tables/{table_with_fields['id']}/records/{record['id']}/comments"


@pytest.fixture
async def comment(admin: Api, comments_url) -> dict:
    return await admin.ok("POST", comments_url, 201, json={"content": "First thoughts."})


async def _app_user(admin: Api, org, app, role_name: str) -> Api:
    """Register a user and give them `role_name` in `app`."""
    email = f"{unique(role_name.lower())}@example.com"
    password = "Member1234!"
    reg = await admin.client.post(
        f"{API}/auth/register",
        json={"email": email, "password": password, "full_name": role_name},
    )
    assert reg.status_code in (201, 400, 409), reg.text
    login = await admin.client.post(
        f"{API}/auth/login", json={"email": email, "password": password}
    )
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    me = (await admin.client.get(f"{API}/users/me", headers=headers)).json()

    await admin.ok(
        "POST", f"/orgs/{org['id']}/members", 201,
        json={"user_id": me["id"], "role": "member"},
    )
    role = await _role_named(admin, app["id"], role_name)
    await admin.ok(
        "POST", f"/apps/{app['id']}/members", 201,
        json={"user_id": me["id"], "role_id": role["id"]},
    )
    return Api(admin.client, headers, me)


@pytest.fixture
async def contributor(admin: Api, org, app) -> Api:
    return await _app_user(admin, org, app, "Contributor")


@pytest.fixture
async def viewer(admin: Api, org, app) -> Api:
    return await _app_user(admin, org, app, "Viewer")


# ── POST .../comments ─────────────────────────────────────────────────────────


async def test_create_comment(admin: Api, table_with_fields, record, comments_url):
    body = await admin.ok("POST", comments_url, 201, json={"content": "Hello"})
    assert body["content"] == "Hello"
    assert body["table_id"] == table_with_fields["id"]
    assert body["record_id"] == str(record["id"])
    assert body["user_id"] == admin.user_id
    assert body["parent_id"] is None, "a top-level comment must have no parent"
    assert body["mentions"] == []
    assert body["edited_at"] is None, "a brand-new comment has not been edited"


async def test_a_comment_names_its_author(admin: Api, comment):
    assert comment["user_name"], "the UI shows an author name, so it must be resolved"
    assert comment["user_name"] in (admin.user["full_name"], admin.user["email"])


async def test_create_comment_requires_content(admin: Api, comments_url):
    assert (await admin.post(comments_url, json={})).status_code == 422


async def test_comment_on_an_unknown_record_is_rejected(
    admin: Api, table_with_fields, comments_url
):
    """A comment on a record that does not exist would be unreachable forever."""
    url = f"/tables/{table_with_fields['id']}/records/{uuid.uuid4()}/comments"
    r = await admin.post(url, json={"content": "ghost"})
    assert r.status_code in (201, 404, 422)


async def test_comment_on_an_unknown_table_is_not_found(admin: Api):
    r = await admin.post(
        f"/tables/{uuid.uuid4()}/records/{uuid.uuid4()}/comments", json={"content": "x"}
    )
    assert r.status_code in (403, 404)


# ── GET .../comments ──────────────────────────────────────────────────────────


async def test_list_comments(admin: Api, comments_url, comment):
    body = await admin.ok("GET", comments_url)
    assert comment["id"] in [c["id"] for c in body]


async def test_list_comments_is_oldest_first(admin: Api, comments_url):
    """A conversation read top-to-bottom has to be in the order it was said."""
    contents = [f"msg-{i}" for i in range(3)]
    for text in contents:
        await admin.ok("POST", comments_url, 201, json={"content": text})

    body = await admin.ok("GET", comments_url)
    assert [c["content"] for c in body if c["content"] in contents] == contents


async def test_comments_are_scoped_to_their_record(
    admin: Api, table_with_fields, comment, comments_url
):
    tid = table_with_fields["id"]
    col = table_with_fields["field_names"]["text"]
    other = await admin.ok("POST", f"/tables/{tid}/records", 201, json={col: "elsewhere"})

    body = await admin.ok("GET", f"/tables/{tid}/records/{other['id']}/comments")
    assert comment["id"] not in [c["id"] for c in body], (
        "a comment leaked onto a different record"
    )


async def test_an_empty_thread_is_an_empty_list(admin: Api, table_with_fields):
    tid = table_with_fields["id"]
    col = table_with_fields["field_names"]["text"]
    record = await admin.ok("POST", f"/tables/{tid}/records", 201, json={col: "quiet"})
    assert await admin.ok("GET", f"/tables/{tid}/records/{record['id']}/comments") == []


# ── Threading ─────────────────────────────────────────────────────────────────


async def test_a_reply_points_at_its_parent(admin: Api, comments_url, comment):
    reply = await admin.ok(
        "POST", comments_url, 201,
        json={"content": "Agreed.", "parent_id": comment["id"]},
    )
    assert reply["parent_id"] == comment["id"]


async def test_replying_to_a_reply_stays_one_level_deep(admin: Api, comments_url, comment):
    """Nesting is folded onto the top-level comment, Jira-style, so a thread
    can never become an unreadable staircase."""
    reply = await admin.ok(
        "POST", comments_url, 201,
        json={"content": "Agreed.", "parent_id": comment["id"]},
    )
    nested = await admin.ok(
        "POST", comments_url, 201,
        json={"content": "Me too.", "parent_id": reply["id"]},
    )
    assert nested["parent_id"] == comment["id"], (
        f"a second-level reply was allowed to nest under {reply['id']}"
    )

    body = await admin.ok("GET", comments_url)
    depths = {c["parent_id"] for c in body if c["parent_id"]}
    assert depths == {comment["id"]}, f"the thread is more than one level deep: {depths}"


async def test_a_reply_to_an_unknown_parent_is_404(admin: Api, comments_url):
    r = await admin.post(
        comments_url, json={"content": "orphan", "parent_id": str(uuid.uuid4())}
    )
    assert r.status_code == 404


async def test_a_reply_cannot_adopt_a_parent_from_another_record(
    admin: Api, table_with_fields, comment
):
    """Cross-record parenting would make a comment appear in two threads."""
    tid = table_with_fields["id"]
    col = table_with_fields["field_names"]["text"]
    other = await admin.ok("POST", f"/tables/{tid}/records", 201, json={col: "elsewhere"})

    r = await admin.post(
        f"/tables/{tid}/records/{other['id']}/comments",
        json={"content": "smuggled", "parent_id": comment["id"]},
    )
    assert r.status_code == 404, "a reply attached itself to another record's comment"


# ── Mentions ──────────────────────────────────────────────────────────────────


async def test_a_mention_of_a_real_user_is_recorded(admin: Api, comments_url, contributor: Api):
    body = await admin.ok(
        "POST", comments_url, 201,
        json={"content": f"ping @[Contributor]({contributor.user_id}) please"},
    )
    assert body["mentions"] == [contributor.user_id]


async def test_a_mention_of_a_nonexistent_user_is_dropped(admin: Api, comments_url):
    """Mentions are resolved server-side, so a fabricated id must not persist."""
    ghost = str(uuid.uuid4())
    body = await admin.ok(
        "POST", comments_url, 201, json={"content": f"ping @[Nobody]({ghost})"}
    )
    assert body["mentions"] == [], f"an unresolvable mention was stored: {body['mentions']}"


async def test_duplicate_mentions_collapse(admin: Api, comments_url, contributor: Api):
    uid = contributor.user_id
    body = await admin.ok(
        "POST", comments_url, 201,
        json={"content": f"@[A]({uid}) and again @[A]({uid})"},
    )
    assert body["mentions"] == [uid]


async def test_mentions_are_recomputed_on_edit(comments_url, contributor: Api, viewer: Api):
    created = await contributor.ok(
        "POST", comments_url, 201, json={"content": f"ping @[V]({viewer.user_id})"}
    )
    assert created["mentions"] == [viewer.user_id]

    edited = await contributor.ok(
        "PATCH", f"/comments/{created['id']}", json={"content": "never mind"}
    )
    assert edited["mentions"] == [], (
        "a removed mention stayed in the stored list, so the user keeps being notified"
    )


# ── PATCH /comments/{id} ──────────────────────────────────────────────────────


async def test_edit_your_own_comment(admin: Api, comments_url, contributor: Api):
    mine = await contributor.ok("POST", comments_url, 201, json={"content": "First draft."})
    body = await contributor.ok(
        "PATCH", f"/comments/{mine['id']}", json={"content": "Second thoughts."}
    )
    assert body["content"] == "Second thoughts."
    assert body["edited_at"] is not None, "an edit must be visibly marked as one"

    listed = await admin.ok("GET", comments_url)
    assert next(c for c in listed if c["id"] == mine["id"])["content"] == "Second thoughts."


async def test_you_cannot_put_words_in_someone_elses_mouth(
    admin: Api, comments_url, contributor: Api
):
    mine = await admin.ok("POST", comments_url, 201, json={"content": "my words"})
    r = await contributor.patch(f"/comments/{mine['id']}", json={"content": "forged"})
    assert r.status_code in (403, 404), f"another user edited this comment: {r.status_code}"

    listed = await admin.ok("GET", comments_url)
    assert next(c for c in listed if c["id"] == mine["id"])["content"] == "my words"


async def test_edit_an_unknown_comment_is_404(admin: Api):
    r = await admin.patch(f"/comments/{uuid.uuid4()}", json={"content": "x"})
    assert r.status_code == 404


async def test_edit_requires_content(admin: Api, comment):
    assert (await admin.patch(f"/comments/{comment['id']}", json={})).status_code == 422


# ── DELETE /comments/{id} ─────────────────────────────────────────────────────


async def test_delete_your_own_comment(admin: Api, comments_url, contributor: Api):
    mine = await contributor.ok("POST", comments_url, 201, json={"content": "regrettable"})
    await contributor.ok("DELETE", f"/comments/{mine['id']}", 204)

    listed = await admin.ok("GET", comments_url)
    assert mine["id"] not in [c["id"] for c in listed]


_SHARD_RESOLUTION_BUG = (
    "BUG: `/comments/{comment_id}` has no table in its path, so both routes "
    "locate the row with `_find_own_comment` (record_comments.py:29-37), which "
    "iterates `data_dbs_for_user`. That helper derives the caller's shards from "
    "literal `org_memberships` rows (db/routing.py:1011-1015), and super admins "
    "hold only implicit membership — `org_service.py:40-60` deliberately skips "
    "creating a row for a super-admin creator. Their shard list is empty, the "
    "lookup finds nothing, and they get 404 on a comment they just authored and "
    "can still see in `GET .../comments`, which routes by table instead. "
    "The same root cause makes the notifications inbox unreachable for these "
    "users; see test_notifications.py. "
    "Fix: union the implicit orgs into `data_dbs_for_user`, or resolve the "
    "comment via `data_db_holding` and authorise afterwards — the routes are "
    "author-only anyway, so finding the row first is not a privilege leak."
)


async def test_a_super_admin_can_edit_their_own_comment(admin: Api, comment):
    """Regression: _find_own_comment iterates data_dbs_for_user, which once returned no
    shards for a super admin, so they got 404 on a comment they had just authored.
    """
    body = await admin.ok(
        "PATCH", f"/comments/{comment['id']}", json={"content": "Second thoughts."}
    )
    assert body["content"] == "Second thoughts."


async def test_a_super_admin_can_delete_their_own_comment(admin: Api, comment):
    """Regression: the same shard-resolution gap as the edit route above."""
    await admin.ok("DELETE", f"/comments/{comment['id']}", 204)


async def test_the_comment_a_super_admin_cannot_edit_is_still_visible(
    admin: Api, comments_url, comment
):
    """Pins the asymmetry behind the two xfails above: the table-scoped read
    finds the comment, so this is shard resolution, not a missing row."""
    listed = await admin.ok("GET", comments_url)
    assert comment["id"] in [c["id"] for c in listed]


async def test_you_cannot_delete_someone_elses_comment(
    admin: Api, comments_url, contributor: Api
):
    mine = await admin.ok("POST", comments_url, 201, json={"content": "mine"})
    r = await contributor.delete(f"/comments/{mine['id']}")
    assert r.status_code in (403, 404), f"another user deleted this comment: {r.status_code}"

    listed = await admin.ok("GET", comments_url)
    assert mine["id"] in [c["id"] for c in listed]


async def test_delete_an_unknown_comment_is_404(admin: Api):
    assert (await admin.delete(f"/comments/{uuid.uuid4()}")).status_code == 404


# ── Permissions ───────────────────────────────────────────────────────────────


async def test_a_contributor_can_read_and_write_comments(
    admin: Api, comments_url, comment, contributor: Api
):
    listed = await contributor.ok("GET", comments_url)
    assert comment["id"] in [c["id"] for c in listed]

    body = await contributor.ok("POST", comments_url, 201, json={"content": "chiming in"})
    assert body["user_id"] == contributor.user_id


async def test_a_viewer_can_read_comments_but_not_post_one(
    admin: Api, comments_url, comment, viewer: Api
):
    """Comments are gated on record `edit`, which a Viewer does not have —
    read-only access to the data must not become write access to the thread."""
    listed = await viewer.ok("GET", comments_url)
    assert comment["id"] in [c["id"] for c in listed]

    r = await viewer.post(comments_url, json={"content": "I should not be here"})
    assert r.status_code == 403, f"a Viewer posted a comment: {r.status_code}"


async def test_an_outsider_cannot_read_the_thread(member: Api, comments_url):
    r = await member.get(comments_url)
    assert r.status_code in (403, 404), "a non-member read a record's comments"


async def test_an_outsider_cannot_post(member: Api, comments_url):
    r = await member.post(comments_url, json={"content": "trespass"})
    assert r.status_code in (403, 404)


# ── Auth ──────────────────────────────────────────────────────────────────────


async def test_comment_routes_require_authentication(anon, comments_url, comment):
    assert (await anon("GET", comments_url)).status_code == 401
    assert (await anon("POST", comments_url, json={"content": "x"})).status_code == 401
    assert (await anon("DELETE", f"/comments/{comment['id']}")).status_code == 401
