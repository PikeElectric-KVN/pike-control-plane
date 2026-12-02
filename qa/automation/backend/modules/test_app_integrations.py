"""Module: `app/api/routes/app_integrations.py` — per-app third-party keys.

Four routes over one table of encrypted secrets: list the cards, read one,
set/rotate one, delete one. Three things shape the suite.

**The secret goes in and never comes back out.** The router's own docstring
makes that the contract, so the tests check it from both ends — nothing in any
response body carries the plaintext, and the row on disk is ciphertext that
only `decrypt_secret` can undo. A test that only read the API back could not
tell encryption from a `SELECT` the serializer happens to omit.

**Reading and writing are gated differently.** All four routes carry
`require_app_config_access`, which only rejects `portal_only` members — so a
*Viewer* can list the cards and see the Azure endpoint, the SendGrid sender and
the blob container. Only `PUT` and `DELETE` add `_require_admin`. That split is
pinned below rather than assumed, because it is the kind of thing that reads
like an oversight until you notice the UI needs the cards to render.

**The metadata blob is validated per type, and that is where the edges are.**
`_validate_metadata` hand-checks for a *missing* blob and raises a readable
`ValidationError`, then hands the blob to a Pydantic model for everything else.
A *malformed* blob therefore leaves by a different door than a missing one, and
`maps` — a supported type the generic route advertises — is validated against
the Anthropic schema because it has no branch of its own.
"""
from __future__ import annotations

import uuid
from datetime import datetime

import pytest
from sqlalchemy import text

from .conftest import Api, app_user

pytestmark = pytest.mark.asyncio

#: The cards `GET /apps/{id}/integrations` always renders, in order. Hard-coded
#: rather than imported from `app.models.app_integration`: the list *is* the
#: contract the settings UI draws, so the test must break when it changes.
SUPPORTED = ["sendgrid", "anthropic", "azure_openai", "azure_blob", "maps"]

SENDER = {"sender_email": "noreply@example.com", "sender_name": "Pike QA"}

AZURE_OPENAI_META = {
    "endpoint": "https://qa.openai.azure.com",
    "embedding_model": "text-embedding-3-small",
    "api_version": "2024-02-01",
}


def _error(response) -> dict:
    body = response.json()
    assert "error" in body, f"not a handled application error: {body}"
    return body["error"]


def _detail(response) -> object:
    body = response.json()
    assert "detail" in body, f"not a FastAPI error: {body}"
    return body["detail"]


def _secret() -> str:
    """A key no other test could have written, so 'is it stored?' is decidable."""
    return f"SG.{uuid.uuid4().hex}"


def _card(cards: list[dict], integration_type: str) -> dict:
    return next(c for c in cards if c["integration_type"] == integration_type)


async def _stored_cipher(app_id: str, integration_type: str) -> str | None:
    from ..conftest import TestSessionLocal

    async with TestSessionLocal() as session:
        return (
            await session.execute(
                text(
                    "SELECT encrypted_value FROM app_integrations "
                    "WHERE app_id = :app_id AND integration_type = :t"
                ),
                {"app_id": app_id, "t": integration_type},
            )
        ).scalar_one_or_none()


@pytest.fixture
def url(app) -> str:
    return f"/apps/{app['id']}/integrations"


@pytest.fixture
async def configured(admin: Api, url) -> dict:
    """A SendGrid integration already set, and the key that was used to set it."""
    value = _secret()
    body = await admin.ok("PUT", f"{url}/sendgrid", json={"value": value, "metadata": SENDER})
    return {"value": value, "body": body}


@pytest.fixture
async def app_admin(admin: Api, org, app) -> Api:
    """A member holding the app's built-in **Admin** role.

    Not an org owner or admin, so `is_app_admin` has to reach the role to say
    yes — which is what distinguishes this identity from `admin`, who would
    pass the same gate as an implicit admin even with no app membership at all.
    """
    return await app_user(admin, org, app, "Admin")


@pytest.fixture
async def contributor(admin: Api, org, app) -> Api:
    return await app_user(admin, org, app, "Contributor")


@pytest.fixture
async def viewer(admin: Api, org, app) -> Api:
    return await app_user(admin, org, app, "Viewer")


@pytest.fixture
async def portal_admin(admin: Api, org, app, member: Api) -> Api:
    """Holds the app's Admin role but is flagged `portal_only`.

    Separates the two gates: they would pass `_require_admin` outright, so
    anything they are refused is refused by the surface dependency alone.
    """
    await admin.ok("POST", f"/orgs/{org['id']}/members", 201,
                   json={"user_id": member.user_id, "role": "member"})
    roles = await admin.ok("GET", f"/apps/{app['id']}/roles")
    admin_role = next(r for r in roles if r["name"] == "Admin")
    await admin.ok("POST", f"/apps/{app['id']}/members", 201,
                   json={"user_id": member.user_id, "role_id": admin_role["id"],
                         "portal_only": True})
    return member


# ── GET /apps/{app_id}/integrations ───────────────────────────────────────────


async def test_an_app_with_nothing_configured_still_lists_every_supported_type(
    admin: Api, url
):
    """The list is a catalogue, not a record of what exists.

    `list_for_app` walks `SUPPORTED_TYPES` rather than the rows, so the settings
    screen can render one card per integration — including the ones nobody has
    wired up — without a second endpoint telling it what the choices are.
    """
    cards = await admin.ok("GET", url)
    assert [c["integration_type"] for c in cards] == SUPPORTED
    for card in cards:
        assert card["configured"] is False
        assert card["metadata"] is None
        assert card["created_at"] is None
        assert card["updated_at"] is None


async def test_configuring_one_integration_marks_only_that_card(admin: Api, url, configured):
    cards = await admin.ok("GET", url)
    assert [c["integration_type"] for c in cards] == SUPPORTED
    assert _card(cards, "sendgrid")["configured"] is True
    assert _card(cards, "sendgrid")["metadata"] == SENDER
    assert [c["configured"] for c in cards if c["integration_type"] != "sendgrid"] == [False] * 4


async def test_integrations_do_not_leak_between_apps_in_one_org(
    admin: Api, org, app, url, configured
):
    sibling = await admin.ok("POST", f"/orgs/{org['id']}/apps", 201,
                             json={"name": f"Sibling {uuid.uuid4().hex[:8]}"})
    cards = await admin.ok("GET", f"/apps/{sibling['id']}/integrations")
    assert _card(cards, "sendgrid")["configured"] is False


async def test_listing_requires_authentication(anon, url):
    r = await anon("GET", url)
    assert r.status_code == 401


# ── The secret ────────────────────────────────────────────────────────────────


async def test_no_read_returns_the_key(admin: Api, url, configured):
    """Checked against the raw text of both reads, not against named fields.

    A key that leaked through some field the assertion did not think to name
    would still be a leak, so the test asks the only question that matters: does
    this string appear anywhere in what the server sent?
    """
    for path in (url, f"{url}/sendgrid"):
        r = await admin.get(path)
        assert r.status_code == 200
        assert configured["value"] not in r.text


async def test_the_write_response_does_not_echo_the_key_back(configured):
    assert configured["value"] not in str(configured["body"])
    assert configured["body"]["configured"] is True
    assert configured["body"]["metadata"] == SENDER


async def test_the_key_is_stored_encrypted_at_rest(app, configured):
    """Encrypted, not merely hidden by the serializer."""
    from app.core.encryption import decrypt_secret

    cipher = await _stored_cipher(app["id"], "sendgrid")
    assert cipher is not None
    assert configured["value"] not in cipher
    assert decrypt_secret(cipher) == configured["value"]


async def test_rotating_a_key_replaces_it_in_place(admin: Api, app, url, configured):
    """Rotation is an upsert on (app_id, integration_type), so the card keeps
    its identity — `created_at` is when the integration was first wired up, not
    when the current key was issued."""
    from app.core.encryption import decrypt_secret

    rotated = _secret()
    second = await admin.ok("PUT", f"{url}/sendgrid",
                            json={"value": rotated, "metadata": SENDER})

    assert second["created_at"] == configured["body"]["created_at"]
    assert datetime.fromisoformat(second["updated_at"]) > datetime.fromisoformat(
        configured["body"]["updated_at"]
    )
    assert decrypt_secret(await _stored_cipher(app["id"], "sendgrid")) == rotated
    cards = await admin.ok("GET", url)
    assert len([c for c in cards if c["integration_type"] == "sendgrid"]) == 1


# ── GET /apps/{app_id}/integrations/{type} ────────────────────────────────────


async def test_reading_a_supported_type_nobody_configured_is_a_200(admin: Api, url):
    """Not a 404 — and the route's own "Integration not found" branch is dead.

    `get_integration` looks its answer up in `list_for_app`, which always emits
    one entry per supported type, so the `if not match` arm
    (app_integrations.py:89) can never be reached for a type that got past the
    check above it. The only 404 this route can return is for an *unsupported*
    type. Stated here so the dead branch is a known one.
    """
    card = await admin.ok("GET", f"{url}/anthropic")
    assert card == {"integration_type": "anthropic", "configured": False,
                    "metadata": None, "created_at": None, "updated_at": None}


async def test_reading_an_unsupported_type_is_a_404(admin: Api, url):
    r = await admin.get(f"{url}/openai")
    assert r.status_code == 404
    assert "not supported" in _error(r)["message"]


async def test_a_type_in_the_check_constraint_is_not_thereby_supported(admin: Api, url):
    """`openai` is still listed in `ck_app_integrations_type` but was dropped
    from `SUPPORTED_TYPES`. The API is the narrower of the two: the constraint
    would accept a row the routes refuse to create."""
    r = await admin.put(f"{url}/openai", json={"value": "sk-test"})
    assert r.status_code == 422
    assert "not supported" in _error(r)["message"]


# ── PUT: metadata validation, per type ────────────────────────────────────────


async def test_sendgrid_requires_a_sender(admin: Api, url):
    r = await admin.put(f"{url}/sendgrid", json={"value": _secret()})
    assert r.status_code == 422
    assert _error(r)["message"] == "SendGrid integration requires sender_email and sender_name"


async def test_metadata_is_normalised_to_the_schema_rather_than_stored_verbatim(
    admin: Api, url
):
    """Whatever the caller sends is round-tripped through the type's model, so
    unknown keys are dropped instead of accumulating in the JSON column."""
    body = await admin.ok("PUT", f"{url}/sendgrid", json={
        "value": _secret(),
        "metadata": {**SENDER, "reply_to": "someone@example.com", "sender_name": "Pike QA"},
    })
    assert body["metadata"] == SENDER


async def test_azure_openai_requires_its_endpoint_and_deployment(admin: Api, url):
    r = await admin.put(f"{url}/azure_openai", json={"value": _secret()})
    assert r.status_code == 422
    assert _error(r)["message"] == (
        "Azure OpenAI integration requires endpoint, embedding_model (deployment), "
        "and api_version"
    )


async def test_azure_openai_fills_in_the_document_intelligence_defaults(admin: Api, url):
    body = await admin.ok("PUT", f"{url}/azure_openai",
                          json={"value": _secret(), "metadata": AZURE_OPENAI_META})
    assert body["metadata"] == {
        **AZURE_OPENAI_META,
        "document_intelligence": False,
        "document_intelligence_endpoint": None,
    }


@pytest.mark.parametrize("metadata", [None, {}, {"container": ""}], ids=["absent", "empty", "blank"])
async def test_azure_blob_requires_a_container(admin: Api, url, metadata):
    """All three say the same thing. `_validate_metadata` checks the key's
    *truthiness*, not its presence, so an empty container name is refused by the
    hand-written branch and never reaches the model's `min_length`."""
    r = await admin.put(f"{url}/azure_blob", json={"value": "DefaultEndpointsProtocol=https;…",
                                                   "metadata": metadata})
    assert r.status_code == 422
    assert _error(r)["message"] == "Azure Blob integration requires a container name"


async def test_anthropic_is_the_one_type_that_needs_no_metadata(admin: Api, url):
    """Its blob is all defaults, so the direct-API case — which is the common
    one — is a one-field request."""
    body = await admin.ok("PUT", f"{url}/anthropic", json={"value": "sk-ant-test"})
    assert body["metadata"]["provider"] == "anthropic"
    assert body["metadata"]["endpoint"] is None
    assert body["metadata"]["deployment_fast"] is None


async def test_an_azure_anthropic_deployment_carries_its_resource(admin: Api, url):
    body = await admin.ok("PUT", f"{url}/anthropic", json={
        "value": "sk-ant-test",
        "metadata": {"provider": "azure_anthropic", "endpoint": "https://qa.services.ai.azure.com",
                     "deployment": "claude-sonnet", "deployments": ["claude-sonnet", "claude-haiku"]},
    })
    assert body["metadata"]["provider"] == "azure_anthropic"
    assert body["metadata"]["deployments"] == ["claude-sonnet", "claude-haiku"]
    # `azure_anthropic` versions through a header, so unlike `azure` it needs no
    # api_version — the model's validator asks for a different set per provider.
    assert body["metadata"]["api_version"] is None


async def test_an_empty_value_is_refused_by_the_request_schema(admin: Api, url):
    r = await admin.put(f"{url}/anthropic", json={"value": ""})
    assert r.status_code == 422
    assert _detail(r)


async def test_a_whitespace_only_value_is_refused_by_the_service(admin: Api, url):
    """`min_length=1` lets `"   "` through, so the service re-checks. Worth
    pinning because a key stored as whitespace would read as *configured* while
    every call using it failed.

    Both refusals land on 422, but by different doors: the schema failure above
    carries FastAPI's `detail` list, this one the application's `error` body.
    """
    r = await admin.put(f"{url}/anthropic", json={"value": "   "})
    assert r.status_code == 422
    assert _error(r)["message"] == "Integration value must not be empty"


@pytest.mark.parametrize(
    ("integration_type", "metadata"),
    [
        ("sendgrid", {"sender_email": "not-an-email", "sender_name": "Pike QA"}),
        ("azure_openai", {"endpoint": "https://qa.openai.azure.com",
                          "embedding_model": "text-embedding-3-small"}),
        ("anthropic", {"provider": "azure", "deployment": "gpt-4o"}),
    ],
    ids=["bad-sender-email", "missing-api-version", "azure-without-endpoint"],
)
async def test_malformed_metadata_is_a_422_not_a_crash(admin: Api, url, integration_type, metadata):
    """Regression: present-but-malformed metadata once reached a Pydantic model unguarded,
    so a typo'd field was a 500 while omitting the blob entirely was a clean 422.
    """
    r = await admin.put(f"{url}/{integration_type}", json={"value": _secret(), "metadata": metadata})
    assert r.status_code == 422


async def test_the_generic_route_can_write_the_maps_type_it_advertises(admin: Api, app, url):
    """Regression: 'maps' is in SUPPORTED_TYPES but once had no branch of its own, so a
    basemap config was validated against the Anthropic schema.
    """
    # `verify: False` — a verifying save fetches a real tile from the provider,
    # and nothing in this suite may touch the network.
    await admin.ok("PUT", f"/apps/{app['id']}/map-tiles/settings",
                   json={"provider": "osm", "verify": False})
    await admin.ok("PUT", f"{url}/maps",
                   json={"value": "-", "metadata": {"provider": "osm"}})
    settings = await admin.ok("GET", f"/apps/{app['id']}/map-tiles/settings")
    assert settings["provider"] == "osm"


# ── DELETE ────────────────────────────────────────────────────────────────────


async def test_deleting_an_integration_returns_the_card_to_unconfigured(
    admin: Api, app, url, configured
):
    await admin.ok("DELETE", f"{url}/sendgrid", 204)
    assert _card(await admin.ok("GET", url), "sendgrid")["configured"] is False
    assert await _stored_cipher(app["id"], "sendgrid") is None


async def test_deleting_an_integration_nobody_configured_is_a_404(admin: Api, url):
    r = await admin.delete(f"{url}/anthropic")
    assert r.status_code == 404
    assert _error(r)["message"] == "Integration not found"


async def test_deleting_an_unsupported_type_is_a_404(admin: Api, url):
    r = await admin.delete(f"{url}/openai")
    assert r.status_code == 404
    assert "not supported" in _error(r)["message"]


# ── Access control ────────────────────────────────────────────────────────────


@pytest.mark.parametrize("role", ["Viewer", "Contributor"])
async def test_anyone_on_the_builder_surface_may_read_the_cards(
    admin: Api, org, app, url, configured, role
):
    """Including the metadata — the Azure endpoint, the SendGrid sender, the
    blob container. Only the keys are privileged; the reads are gated by
    `require_app_config_access`, which is a surface check, not an admin one."""
    user = await app_user(admin, org, app, role)
    cards = await user.ok("GET", url)
    assert _card(cards, "sendgrid")["metadata"] == SENDER
    assert configured["value"] not in str(cards)


async def test_a_portal_only_member_cannot_read_the_cards(portal_admin: Api, url):
    """Even holding the Admin role: integrations are builder configuration, and
    the portal surface has no settings screen to render them on."""
    r = await portal_admin.get(url)
    assert r.status_code == 403
    assert "Portal-only" in _error(r)["message"]


async def test_a_stranger_cannot_read_the_cards(member: Api, url):
    r = await member.get(url)
    assert r.status_code == 403


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
async def test_writing_takes_more_than_reading(contributor: Api, url, configured, method):
    """A Contributor passes the surface gate on every route in this module and
    is stopped by `_require_admin` on exactly the two that change something."""
    r = await contributor.request(method, f"{url}/sendgrid",
                                  json={"value": _secret(), "metadata": SENDER})
    assert r.status_code == 403
    assert _error(r)["message"] == "Only app admins can manage integrations"


async def test_a_viewer_cannot_write(viewer: Api, url):
    r = await viewer.put(f"{url}/sendgrid", json={"value": _secret(), "metadata": SENDER})
    assert r.status_code == 403
    assert _error(r)["message"] == "Only app admins can manage integrations"


async def test_the_apps_own_admin_may_write(app_admin: Api, app, url):
    """Not an org owner — the built-in Admin role is what carries them."""
    from app.core.encryption import decrypt_secret

    value = _secret()
    body = await app_admin.ok("PUT", f"{url}/sendgrid", json={"value": value, "metadata": SENDER})
    assert body["configured"] is True
    assert decrypt_secret(await _stored_cipher(app["id"], "sendgrid")) == value
    await app_admin.ok("DELETE", f"{url}/sendgrid", 204)


async def test_the_surface_gate_runs_before_the_admin_gate(portal_admin: Api, url):
    """`require_app_config_access` is a dependency and `_require_admin` is the
    first line of the body, so a portal-only Admin — who would pass the second
    — never reaches it. The message they get names the surface, not the role."""
    r = await portal_admin.put(f"{url}/sendgrid", json={"value": _secret(), "metadata": SENDER})
    assert r.status_code == 403
    assert "Portal-only" in _error(r)["message"]


async def test_the_admin_gate_runs_before_the_type_check(contributor: Api, url):
    """A non-admin asking about a type that does not exist is told they may not
    ask, not that it does not exist — the route checks who is calling before it
    checks what they named."""
    r = await contributor.delete(f"{url}/openai")
    assert r.status_code == 403
    assert _error(r)["message"] == "Only app admins can manage integrations"


async def test_a_stranger_cannot_write(member: Api, url):
    r = await member.put(f"{url}/sendgrid", json={"value": _secret(), "metadata": SENDER})
    assert r.status_code == 403
