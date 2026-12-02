"""Module: `app/api/routes/ai_checkpoints.py` — undo history for AI edits.

A checkpoint snapshots the `{html, css, js}` of a dashboard or section before
the AI rewrites it, so the user can step back. Three properties define the
contract and each is easy to break:

* **private per user** — two people editing the same dashboard must not see or
  clobber each other's undo stack;
* **bounded at 20** — the FIFO eviction is the only thing stopping an
  afternoon of prompting from accumulating unbounded blobs;
* **scoped per resource** — checkpoints for one dashboard must not surface
  while editing another, which is why `resource_id` is a required query param
  rather than an optional filter.
"""
from __future__ import annotations

import uuid

import pytest

from .conftest import Api, app_user, assert_contains, assert_excludes, unique

pytestmark = pytest.mark.asyncio

MAX_CHECKPOINTS = 20


@pytest.fixture
def checkpoints_url(app) -> str:
    return f"/apps/{app['id']}/checkpoints"


@pytest.fixture
def resource_id() -> str:
    return str(uuid.uuid4())


def _content(marker: str = "v1") -> dict:
    return {"html": f"<p>{marker}</p>", "css": ".a{color:red}", "js": "console.log(1)"}


async def _save(api: Api, url: str, resource_id: str, label: str = "before AI edit") -> dict:
    return await api.ok("POST", url, 201, json={
        "resource_type": "dashboard", "resource_id": resource_id,
        "label": label, "content": _content(label),
    })


@pytest.fixture
async def checkpoint(admin: Api, checkpoints_url, resource_id) -> dict:
    return await _save(admin, checkpoints_url, resource_id)


# ── Saving and restoring ──────────────────────────────────────────────────────


async def test_create_checkpoint(admin: Api, checkpoint, app, resource_id):
    assert checkpoint["app_id"] == app["id"]
    assert checkpoint["user_id"] == admin.user_id
    assert checkpoint["resource_type"] == "dashboard"
    assert checkpoint["resource_id"] == resource_id
    assert checkpoint["label"] == "before AI edit"


async def test_the_snapshot_round_trips_intact(admin: Api, checkpoints_url, checkpoint, resource_id):
    """The whole value of a checkpoint is restoring exactly what was there."""
    listed = await admin.ok("GET", checkpoints_url, params={"resource_id": resource_id})
    found = next(c for c in listed if c["id"] == checkpoint["id"])
    assert found["content"] == _content("before AI edit")


async def test_list_checkpoints(admin: Api, checkpoints_url, checkpoint, resource_id):
    listed = await admin.ok("GET", checkpoints_url, params={"resource_id": resource_id})
    assert_contains(listed, checkpoint["id"], "checkpoint")


async def test_newest_first(admin: Api, checkpoints_url, resource_id):
    """Undo walks backwards from the most recent save."""
    labels = ["first", "second", "third"]
    for label in labels:
        await _save(admin, checkpoints_url, resource_id, label)

    listed = await admin.ok("GET", checkpoints_url, params={"resource_id": resource_id})
    assert [c["label"] for c in listed] == list(reversed(labels)), listed


async def test_a_resource_id_is_required(admin: Api, checkpoints_url):
    """Not optional: an unfiltered list would mix every dashboard's history."""
    r = await admin.get(checkpoints_url)
    assert r.status_code == 422, r.text


async def test_checkpoints_are_scoped_to_their_resource(admin: Api, checkpoints_url, checkpoint):
    other = await admin.ok("GET", checkpoints_url, params={"resource_id": str(uuid.uuid4())})
    assert_excludes(other, checkpoint["id"], "checkpoint")


async def test_checkpoints_are_scoped_to_their_app(admin: Api, org, checkpoint, resource_id):
    other_app = await admin.ok("POST", f"/orgs/{org['id']}/apps", 201, json={"name": unique("App")})
    listed = await admin.ok(
        "GET", f"/apps/{other_app['id']}/checkpoints", params={"resource_id": resource_id}
    )
    assert_excludes(listed, checkpoint["id"], "checkpoint")


async def test_an_empty_history_is_an_empty_list(admin: Api, checkpoints_url):
    assert await admin.ok(
        "GET", checkpoints_url, params={"resource_id": str(uuid.uuid4())}
    ) == []


# ── Privacy ───────────────────────────────────────────────────────────────────


async def test_a_checkpoint_is_private_to_the_user_who_made_it(
    admin: Api, org, app, checkpoints_url, checkpoint, resource_id
):
    """Two builders on the same dashboard keep separate undo stacks."""
    colleague = await app_user(admin, org, app, "Contributor")

    theirs = await colleague.ok("GET", checkpoints_url, params={"resource_id": resource_id})
    assert_excludes(theirs, checkpoint["id"], "checkpoint")

    own = await _save(colleague, checkpoints_url, resource_id, "their own")
    assert own["user_id"] == colleague.user_id

    mine = await admin.ok("GET", checkpoints_url, params={"resource_id": resource_id})
    assert_excludes(mine, own["id"], "checkpoint")
    assert_contains(mine, checkpoint["id"], "checkpoint")


async def test_one_user_cannot_delete_anothers_checkpoint(
    admin: Api, org, app, checkpoints_url, checkpoint, resource_id
):
    """The delete is a scoped DELETE, so it silently matches nothing."""
    colleague = await app_user(admin, org, app, "Contributor")

    await colleague.ok("DELETE", f"{checkpoints_url}/{checkpoint['id']}", 204)

    mine = await admin.ok("GET", checkpoints_url, params={"resource_id": resource_id})
    assert_contains(mine, checkpoint["id"], "checkpoint")


# ── The FIFO bound ────────────────────────────────────────────────────────────


async def test_history_is_capped_and_the_oldest_falls_off(admin: Api, checkpoints_url, resource_id):
    """Save one past the cap and confirm the first save is the one evicted."""
    saved = [
        await _save(admin, checkpoints_url, resource_id, f"save-{i:02d}")
        for i in range(MAX_CHECKPOINTS + 1)
    ]

    listed = await admin.ok("GET", checkpoints_url, params={"resource_id": resource_id})
    assert len(listed) == MAX_CHECKPOINTS, f"history is not capped at {MAX_CHECKPOINTS}"

    assert_excludes(listed, saved[0]["id"], "oldest checkpoint")
    assert_contains(listed, saved[-1]["id"], "newest checkpoint")


async def test_the_cap_is_per_resource_not_per_app(admin: Api, checkpoints_url, resource_id):
    """Filling one dashboard's history must not evict another's."""
    first = await _save(admin, checkpoints_url, resource_id, "keep me")

    busy = str(uuid.uuid4())
    for i in range(MAX_CHECKPOINTS + 1):
        await _save(admin, checkpoints_url, busy, f"busy-{i:02d}")

    listed = await admin.ok("GET", checkpoints_url, params={"resource_id": resource_id})
    assert_contains(listed, first["id"], "checkpoint")


# ── Delete ────────────────────────────────────────────────────────────────────


async def test_delete_checkpoint(admin: Api, checkpoints_url, checkpoint, resource_id):
    await admin.ok("DELETE", f"{checkpoints_url}/{checkpoint['id']}", 204)

    listed = await admin.ok("GET", checkpoints_url, params={"resource_id": resource_id})
    assert_excludes(listed, checkpoint["id"], "checkpoint")


async def test_deleting_an_unknown_checkpoint_is_quiet(admin: Api, checkpoints_url):
    """A scoped DELETE, so a miss is a no-op rather than a 404.

    Pinned deliberately: undo is a best-effort convenience and the UI fires
    this after a restore, where a 404 on an already-evicted row would surface
    an error the user can do nothing about.
    """
    await admin.ok("DELETE", f"{checkpoints_url}/{uuid.uuid4()}", 204)


async def test_a_checkpoint_cannot_be_deleted_through_another_app(
    admin: Api, org, checkpoints_url, checkpoint, resource_id
):
    other_app = await admin.ok("POST", f"/orgs/{org['id']}/apps", 201, json={"name": unique("App")})
    await admin.ok("DELETE", f"/apps/{other_app['id']}/checkpoints/{checkpoint['id']}", 204)

    listed = await admin.ok("GET", checkpoints_url, params={"resource_id": resource_id})
    assert_contains(listed, checkpoint["id"], "checkpoint")


# ── Authority ─────────────────────────────────────────────────────────────────


async def test_any_app_member_may_keep_checkpoints(admin: Api, org, app, checkpoints_url):
    """Gated on membership only — a Viewer using the AI assistant still needs
    an undo stack."""
    viewer = await app_user(admin, org, app, "Viewer")
    resource = str(uuid.uuid4())

    own = await _save(viewer, checkpoints_url, resource, "viewer save")
    assert_contains(
        await viewer.ok("GET", checkpoints_url, params={"resource_id": resource}),
        own["id"], "checkpoint",
    )


async def test_an_outsider_is_refused(member: Api, checkpoints_url, resource_id):
    r = await member.get(checkpoints_url, params={"resource_id": resource_id})
    assert r.status_code in (403, 404), r.text

    r = await member.post(checkpoints_url, json={
        "resource_type": "dashboard", "resource_id": resource_id,
        "label": "x", "content": {},
    })
    assert r.status_code in (403, 404), r.text


async def test_anonymous_callers_are_rejected(anon, checkpoints_url, checkpoint, resource_id):
    for method, url in (
        ("GET", f"{checkpoints_url}?resource_id={resource_id}"),
        ("POST", checkpoints_url),
        ("DELETE", f"{checkpoints_url}/{checkpoint['id']}"),
    ):
        r = await anon(method, url, json={
            "resource_type": "dashboard", "resource_id": resource_id,
            "label": "x", "content": {},
        })
        assert r.status_code in (401, 403), f"{method} {url} -> {r.status_code}"
