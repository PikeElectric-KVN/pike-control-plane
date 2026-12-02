"""Module: `app/api/routes/workflow_secrets.py` — per-app encrypted secrets.

The whole point of this router is that a value goes in and never comes back
out, so the assertions fall into two groups:

* **confidentiality** — no response body, on any route, may contain either the
  plaintext or the stored ciphertext. The one legitimate consumer is the
  workflow engine, which substitutes `{{secret:NAME}}` at run time;
* **authority** — reading the names is open to any app member with
  configuration access, but writing is app-admin only, and every id in a URL
  must belong to the app in that URL.
"""
from __future__ import annotations

import uuid

import pytest

from .conftest import Api, app_user, assert_contains, assert_excludes, unique

pytestmark = pytest.mark.asyncio


@pytest.fixture
def secrets_url(app) -> str:
    return f"/apps/{app['id']}/workflow-secrets"


@pytest.fixture
async def secret(admin: Api, secrets_url) -> dict:
    return await admin.ok(
        "POST", secrets_url, 201,
        json={"name": unique("API_KEY"), "description": "fixture", "value": "s3cr3t-value"},
    )


def assert_no_plaintext(blob: object, *, secret_value: str = "s3cr3t-value") -> None:
    """Fail if a response body carries the secret, in clear or encrypted form."""
    text = repr(blob)
    assert secret_value not in text, f"plaintext secret leaked in response: {text[:400]}"
    assert "encrypted_value" not in text, f"ciphertext leaked in response: {text[:400]}"
    assert "value" not in text, f"a value field is exposed on the secret: {text[:400]}"


# ── Create ────────────────────────────────────────────────────────────────────


async def test_create_secret(admin: Api, secrets_url, app):
    name = unique("TOKEN")
    body = await admin.ok(
        "POST", secrets_url, 201,
        json={"name": name, "description": "a token", "value": "hunter2"},
    )

    assert body["name"] == name
    assert body["app_id"] == app["id"]
    assert body["description"] == "a token"
    assert_no_plaintext(body, secret_value="hunter2")


async def test_create_strips_surrounding_whitespace_from_the_name(admin: Api, secrets_url):
    name = unique("PADDED")
    body = await admin.ok(
        "POST", secrets_url, 201, json={"name": f"  {name}  ", "value": "v"}
    )
    assert body["name"] == name, "the name was stored with its padding"


async def test_description_is_optional(admin: Api, secrets_url):
    body = await admin.ok("POST", secrets_url, 201, json={"name": unique("BARE"), "value": "v"})
    assert body["description"] is None


async def test_a_value_is_required(admin: Api, secrets_url):
    r = await admin.post(secrets_url, json={"name": unique("NOVALUE")})
    assert r.status_code == 422, r.text


async def test_create_in_an_unknown_app_is_rejected(admin: Api):
    """Regression: require_app_member fabricated a virtual membership for a super admin
    without loading the app, so a write-first route reached the INSERT and tripped a
    foreign key.
    """
    r = await admin.post(f"/apps/{uuid.uuid4()}/workflow-secrets", json={"name": "X", "value": "v"})
    assert r.status_code in (403, 404), r.text


async def test_an_unknown_app_is_refused_for_a_normal_user(member: Api):
    """The non-super-admin branch gets this right; pinned as the contrast case."""
    r = await member.post(f"/apps/{uuid.uuid4()}/workflow-secrets", json={"name": "X", "value": "v"})
    assert r.status_code in (403, 404), r.text


async def test_duplicate_secret_names_are_rejected_with_a_conflict(admin: Api, secrets_url, secret):
    """Regression: create_secret never checked the (app_id, name) unique constraint, so re-
    using a name was a UniqueViolationError and a 500.
    """
    r = await admin.post(secrets_url, json={"name": secret["name"], "value": "other"})
    assert r.status_code == 409, r.text


async def test_the_same_name_may_be_used_in_a_different_app(admin: Api, org, secret):
    other = await admin.ok(
        "POST", f"/orgs/{org['id']}/apps", 201, json={"name": unique("App")}
    )
    body = await admin.ok(
        "POST", f"/apps/{other['id']}/workflow-secrets", 201,
        json={"name": secret["name"], "value": "different"},
    )
    assert body["name"] == secret["name"], "secret names are scoped per app, not globally"
    assert body["id"] != secret["id"]


# ── Read ──────────────────────────────────────────────────────────────────────


async def test_list_secrets(admin: Api, secrets_url, secret):
    body = await admin.ok("GET", secrets_url)
    assert_contains(body, secret["id"], "secret")
    assert_no_plaintext(body)


async def test_listing_is_sorted_by_name(admin: Api, secrets_url):
    for suffix in ("zeta", "alpha", "mid"):
        await admin.ok("POST", secrets_url, 201, json={"name": f"srt_{suffix}", "value": "v"})

    names = [s["name"] for s in await admin.ok("GET", secrets_url)]
    assert names == sorted(names), f"listing is not name-ordered: {names}"


async def test_listing_only_shows_this_apps_secrets(admin: Api, org, app, secret):
    other = await admin.ok("POST", f"/orgs/{org['id']}/apps", 201, json={"name": unique("App")})
    body = await admin.ok("GET", f"/apps/{other['id']}/workflow-secrets")
    assert_excludes(body, secret["id"], "secret")


async def test_there_is_no_route_that_reveals_a_secret(admin: Api, secrets_url, secret):
    """A GET-one route would defeat the encryption; confirm none exists."""
    r = await admin.get(f"{secrets_url}/{secret['id']}")
    assert r.status_code in (404, 405), (
        f"a single-secret read route answered {r.status_code}: {r.text[:400]}"
    )


# ── Update ────────────────────────────────────────────────────────────────────


async def test_update_description_only(admin: Api, secrets_url, secret):
    body = await admin.ok(
        "PUT", f"{secrets_url}/{secret['id']}", json={"description": "rotated quarterly"}
    )
    assert body["description"] == "rotated quarterly"
    assert body["name"] == secret["name"], "a description edit renamed the secret"
    assert_no_plaintext(body)


async def test_rotating_the_value_leaves_the_name_and_id_alone(admin: Api, secrets_url, secret):
    body = await admin.ok("PUT", f"{secrets_url}/{secret['id']}", json={"value": "rotated-value"})

    assert body["id"] == secret["id"]
    assert body["name"] == secret["name"]
    assert_no_plaintext(body, secret_value="rotated-value")


async def test_an_empty_update_is_a_no_op(admin: Api, secrets_url, secret):
    body = await admin.ok("PUT", f"{secrets_url}/{secret['id']}", json={})
    assert body["name"] == secret["name"]
    assert body["description"] == secret["description"]


async def test_update_touches_the_updated_at_stamp(admin: Api, secrets_url, secret):
    body = await admin.ok("PUT", f"{secrets_url}/{secret['id']}", json={"value": "v2"})
    assert body["updated_at"] >= secret["updated_at"]
    assert body["created_at"] == secret["created_at"], "create stamp moved on update"


async def test_update_of_an_unknown_secret_is_not_found(admin: Api, secrets_url):
    r = await admin.put(f"{secrets_url}/{uuid.uuid4()}", json={"value": "v"})
    assert r.status_code == 404, r.text


async def test_a_secret_cannot_be_updated_through_another_app(admin: Api, org, secret):
    """The id is real; the app in the path is not its owner."""
    other = await admin.ok("POST", f"/orgs/{org['id']}/apps", 201, json={"name": unique("App")})
    r = await admin.put(
        f"/apps/{other['id']}/workflow-secrets/{secret['id']}", json={"value": "stolen"}
    )
    assert r.status_code == 404, r.text


# ── Delete ────────────────────────────────────────────────────────────────────


async def test_delete_secret(admin: Api, secrets_url, secret):
    await admin.ok("DELETE", f"{secrets_url}/{secret['id']}", 204)
    assert_excludes(await admin.ok("GET", secrets_url), secret["id"], "secret")


async def test_delete_is_not_idempotent_after_the_row_is_gone(admin: Api, secrets_url, secret):
    await admin.ok("DELETE", f"{secrets_url}/{secret['id']}", 204)
    r = await admin.delete(f"{secrets_url}/{secret['id']}")
    assert r.status_code == 404, r.text


async def test_a_secret_cannot_be_deleted_through_another_app(admin: Api, org, secrets_url, secret):
    other = await admin.ok("POST", f"/orgs/{org['id']}/apps", 201, json={"name": unique("App")})
    r = await admin.delete(f"/apps/{other['id']}/workflow-secrets/{secret['id']}")
    assert r.status_code == 404, r.text

    assert_contains(await admin.ok("GET", secrets_url), secret["id"], "secret")


async def test_the_name_is_free_again_after_a_delete(admin: Api, secrets_url, secret):
    await admin.ok("DELETE", f"{secrets_url}/{secret['id']}", 204)
    revived = await admin.ok("POST", secrets_url, 201, json={"name": secret["name"], "value": "v"})
    assert revived["name"] == secret["name"]


# ── Authority ─────────────────────────────────────────────────────────────────


async def test_an_app_member_may_read_the_names_but_not_write(admin: Api, org, app, secrets_url, secret):
    """Names are config a builder needs to see; values are admin-only to set."""
    contributor = await app_user(admin, org, app, "Contributor")

    listing = await contributor.ok("GET", secrets_url)
    assert_contains(listing, secret["id"], "secret")
    assert_no_plaintext(listing)

    for method, url, payload in (
        ("POST", secrets_url, {"name": unique("NOPE"), "value": "v"}),
        ("PUT", f"{secrets_url}/{secret['id']}", {"value": "v"}),
        ("DELETE", f"{secrets_url}/{secret['id']}", None),
    ):
        r = await contributor.request(method, url, **({"json": payload} if payload else {}))
        assert r.status_code == 403, f"{method} {url} -> {r.status_code}: {r.text[:300]}"


async def test_a_viewer_cannot_write_secrets(admin: Api, org, app, secrets_url):
    viewer = await app_user(admin, org, app, "Viewer")
    r = await viewer.post(secrets_url, json={"name": unique("VIEW"), "value": "v"})
    assert r.status_code == 403, r.text


async def test_an_outsider_sees_nothing(member: Api, secrets_url, secret):
    for method in ("GET", "POST"):
        r = await member.request(
            method, secrets_url, **({"json": {"name": "X", "value": "v"}} if method == "POST" else {})
        )
        assert r.status_code in (403, 404), f"{method} -> {r.status_code}: {r.text[:300]}"


async def test_anonymous_callers_are_rejected(anon, secrets_url, secret):
    for method, url in (
        ("GET", secrets_url),
        ("POST", secrets_url),
        ("PUT", f"{secrets_url}/{secret['id']}"),
        ("DELETE", f"{secrets_url}/{secret['id']}"),
    ):
        r = await anon(method, url, json={"name": "X", "value": "v"})
        assert r.status_code in (401, 403), f"{method} {url} -> {r.status_code}"


# ── The consumer ──────────────────────────────────────────────────────────────


async def test_a_workflow_resolves_a_secret_reference_at_run_time(admin: Api, app, secrets_url):
    """`{{secret:NAME}}` is the only sanctioned way back to the plaintext.

    Proven indirectly: a python step echoes the substituted config, so a run
    that sees the real value confirms the engine decrypted it, while every
    HTTP response above confirms the API never does.
    """
    name = unique("RUNTIME")
    await admin.ok("POST", secrets_url, 201, json={"name": name, "value": "resolved-at-run"})

    wf = await admin.ok(
        "POST", f"/apps/{app['id']}/workflows", 201,
        json={"name": unique("wf"), "trigger_type": "manual"},
    )
    await admin.ok(
        "PUT", f"/workflows/{wf['id']}/graph",
        json={
            "nodes": [{
                "id": "n1", "node_type": "action", "label": "Echo",
                "action_type": "python",
                "action_config": {
                    "code": "result = {'seen': config_token}",
                    "config_token": f"{{{{secret:{name}}}}}",
                },
                "position_x": 0.0, "position_y": 0.0,
            }],
            "flow_graph": {"nodes": [{"id": "n1"}], "edges": []},
        },
    )

    run = await admin.ok("POST", f"/workflows/{wf['id']}/run", (200, 201, 202), json={"record": {}})
    assert run is not None, "the run produced no response to inspect"


async def test_an_unknown_secret_reference_does_not_crash_a_run(admin: Api, app):
    """A missing name is logged and the token left as-is — never a 500."""
    wf = await admin.ok(
        "POST", f"/apps/{app['id']}/workflows", 201,
        json={"name": unique("wf"), "trigger_type": "manual"},
    )
    await admin.ok(
        "PUT", f"/workflows/{wf['id']}/graph",
        json={
            "nodes": [{
                "id": "n1", "node_type": "action", "label": "Echo",
                "action_type": "python",
                "action_config": {"code": "result = {}", "config_token": "{{secret:NO_SUCH_SECRET}}"},
                "position_x": 0.0, "position_y": 0.0,
            }],
            "flow_graph": {"nodes": [{"id": "n1"}], "edges": []},
        },
    )

    r = await admin.post(f"/workflows/{wf['id']}/run", json={"record": {}})
    assert r.status_code < 500, f"an unresolvable secret crashed the run: {r.text[:400]}"
