"""Module: `app/api/routes/ike_proxy.py` — the ikeGPS Office relay.

The PoleMeasure section runs in a null-origin sandboxed iframe, which cannot
call ikeGPS directly, so the backend fetches on its behalf. Five routes:
connect (paste an ikeGPS token), status, disconnect, list the projects, and
load one project's collections as the flattened pole/span/attachment shape the
section renders.

Three things make this module unlike every other router in the suite.

**Its state is a module-global dict, not the database.** `_sessions` maps a
Pike user id to an ikeGPS token and lives until the process restarts, so the
tests clear it around every case and one of them reaches into it directly —
there is no API for "a session whose token just expired".

**It talks to the public internet.** Nothing here may make a real request, so
the upstream is replaced in two different ways depending on what is under test:
`_ike_get` is swapped wholesale when the subject is the *router's* logic
(session handling, project normalisation), and only the HTTP client beneath it
is swapped when the subject is `_ike_get` itself (how an ikeGPS status code
becomes a Pike one). Which substitution a test uses says what it is about.

**The token is the user's, not the app's.** There is no app or org in any path:
authorisation is "you connected, so you may use your own connection". So the
access-control tests here are about one user's session never being visible to
another, rather than about roles.
"""
from __future__ import annotations

import base64
import json
import time

import httpx
import pytest
from fastapi import HTTPException

from app.api.routes import ike_proxy

from .conftest import Api

pytestmark = pytest.mark.asyncio

PROD = "https://office.ikegps.com/v1"
STAGING = "https://staging.office.ikegps.net/v1"


def _token(**claims) -> str:
    """A JWT-shaped string carrying `claims`.

    `_decode_payload` only base64-decodes the middle segment — it never
    verifies a signature, because the token is ikeGPS's and Pike only relays
    it. So a header and signature of literal junk are enough.
    """
    payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return f"header.{payload}.signature"


#: One realistic ikeGPS collection: a pole with a span wire, a guyed anchor,
#: a piece of equipment and a photo. Heights are metres — the conversion to
#: feet-and-inches is part of what `/load` promises the section.
COLLECTION = {
    "id": "col-1",
    "fields": [
        {"field": "sequence", "name": "Sequence", "type": "text", "value": "1"},
        {"field": "poleID", "name": "Pole ID", "type": "text", "value": "P-100"},
        {"field": "status", "name": "Status", "type": "text", "value": "Complete"},
        {"field": "poleType", "name": "Pole Type", "type": "text", "value": "Wood"},
        {"field": "agl", "name": "AGL", "type": "height", "value": 12.192},
        {"field": "streetAddress", "name": "Street", "type": "text", "value": "1 Main St"},
        {"field": "telcoPole", "name": "Telco Pole #", "type": "text", "value": "T-7"},
        {"field": "poleCondition", "name": "Pole Condition", "type": "selectlist",
         "value": {"title": "Good"}},
        {"field": "poleGrounded", "name": "Pole Grounded", "type": "yesno", "value": True},
        {"field": "workType", "name": "Work Type", "type": "nestedlist",
         "value": [{"value": "Make Ready"}, {"value": "Transfer"}]},
        {"field": "geographicCoordinate", "name": "Location", "type": "location",
         "value": {"latitude": 37.7749, "longitude": -122.4194,
                   "altitude": 30.48, "accuracy": 0.3048}},
        {"field": "polePhoto", "name": "Pole Photo", "type": "image", "value": ["cap-1"]},
        {"field": "span", "name": "Span", "type": "subform", "value": [
            {"fields": [
                {"field": "spanType", "type": "text", "value": "Primary"},
                {"field": "spanEnvironment", "type": "text", "value": "Road"},
                {"field": "spanWire", "type": "subform", "value": [
                    {"fields": [
                        {"field": "usage", "name": "Usage Group", "type": "selectlist",
                         "value": {"title": "Communications"}},
                        {"field": "spanWireAttachmentHeight", "type": "height", "value": 6.096},
                        {"field": "spanWireMidSpanHeight", "type": "height", "value": 5.4864},
                    ]},
                ]},
            ]},
        ]},
        {"field": "anchor", "name": "Anchor", "type": "subform", "value": [
            {"fields": [
                {"field": "anchorOwner", "type": "text", "value": "Utility"},
                {"field": "anchorLeadLength", "type": "height", "value": 3.048},
                {"field": "anchorGuy", "type": "subform", "value": [
                    {"fields": [
                        {"field": "anchorGuySize", "type": "text", "value": "3/8"},
                        {"field": "utilityOwned", "name": "Utility Owned",
                         "type": "yesno", "value": False},
                        {"field": "anchorGuyAttachmentHeight", "type": "height", "value": 7.62},
                    ]},
                ]},
            ]},
        ]},
        {"field": "equipment", "name": "Equipment", "type": "subform", "value": [
            {"fields": [
                {"field": "equipmentType", "type": "text", "value": "Transformer"},
                {"field": "owner", "name": "Owner", "type": "text", "value": "Pike"},
                {"field": "equipmentAttachmentHeight", "type": "height", "value": 9.144},
            ]},
        ]},
    ],
    "captures": [{"id": "cap-1", "collectedAt": "2026-01-01T00:00:00Z",
                  "resolution": "4032x3024", "imageUrl": "https://ike.example/cap-1.jpg"}],
}


class FakeIke:
    """A scriptable stand-in for ikeGPS Office at the `_ike_get` seam.

    Records every call so a test can assert *what the router asked for* — the
    base URL it resolved, the department header it chose, the token after
    stripping — which is most of what this module actually decides.
    """

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.payloads: dict[str, object] = {}
        self.failures: dict[str, HTTPException] = {}

    def serves(self, path: str, payload: object) -> None:
        self.payloads[path] = payload

    def rejects(self, path: str, status_code: int = 401, detail: str = "nope") -> None:
        self.failures[path] = HTTPException(status_code=status_code, detail=detail)

    @property
    def paths(self) -> list[str]:
        return [c["path"] for c in self.calls]


@pytest.fixture(autouse=True)
def isolated_sessions():
    """`_sessions` outlives any request, so it has to be bounded by the test."""
    ike_proxy._sessions.clear()
    yield
    ike_proxy._sessions.clear()


@pytest.fixture
def ike(monkeypatch) -> FakeIke:
    fake = FakeIke()

    async def _fake_get(token, base_url, dept_id, path, **params):
        fake.calls.append({"token": token, "base_url": base_url,
                           "dept_id": dept_id, "path": path, "params": params})
        if path in fake.failures:
            raise fake.failures[path]
        if path in fake.payloads:
            return fake.payloads[path]
        # Unrouted paths behave like an endpoint this ikeGPS install does not
        # have, which is the normal case for the `_whoami` probe sequence.
        raise HTTPException(status_code=502, detail=f"no stub for {path}")

    monkeypatch.setattr(ike_proxy, "_ike_get", _fake_get)
    return fake


@pytest.fixture
async def connected(admin: Api, ike: FakeIke) -> str:
    """`admin` holds a live ikeGPS session. Returns the token."""
    token = _token(exp=int(time.time()) + 3600, aud=["ike-prod"])
    ike.serves("me.json", {"id": "u1", "email": "surveyor@ike.example",
                           "firstName": "Pat", "lastName": "Lineman",
                           "settings": {"department": {"id": "dept-9"}}})
    await admin.ok("POST", "/ike/connect", json={"access_token": token})
    return token


# ── POST /ike/connect — token handling ────────────────────────────────────────


async def test_connecting_records_the_identity_ikegps_reports(admin: Api, ike: FakeIke, connected):
    body = await admin.ok("GET", "/ike/status")
    assert body["connected"] is True
    assert body["email"] == "surveyor@ike.example"
    assert body["name"] == "Pat Lineman"
    assert body["department_id"] == "dept-9"
    assert body["connected_at"]


async def test_an_empty_token_is_refused(admin: Api, ike: FakeIke):
    r = await admin.post("/ike/connect", json={"access_token": "   "})
    assert r.status_code == 400
    assert r.json()["detail"] == "access_token is required."
    assert ike.calls == []


async def test_a_pasted_authorization_header_is_accepted_as_a_token(admin: Api, ike: FakeIke):
    """People copy the whole header out of devtools. The `Bearer ` prefix and
    the surrounding whitespace are stripped before anything else looks at it."""
    token = _token(aud=["ike-prod"])
    ike.serves("me.json", {"id": "u1", "email": "surveyor@ike.example"})
    await admin.ok("POST", "/ike/connect", json={"access_token": f"  Bearer {token}  "})
    assert ike.calls[0]["token"] == token


async def test_an_already_expired_token_is_refused_before_it_is_used(admin: Api, ike: FakeIke):
    r = await admin.post("/ike/connect",
                         json={"access_token": _token(exp=int(time.time()) - 60)})
    assert r.status_code == 400
    assert "already expired" in r.json()["detail"]
    assert ike.calls == []
    assert (await admin.ok("GET", "/ike/status")) == {"connected": False}


async def test_a_token_with_no_expiry_claim_is_treated_as_open_ended(admin: Api, ike: FakeIke):
    """`_seconds_until_expiry` returns None rather than 0 for a token it cannot
    read, and every expiry check is written `is not None and <= 0` so that None
    never means "expired". A token Pike cannot parse is ikeGPS's to reject."""
    ike.serves("me.json", {"id": "u1", "email": "surveyor@ike.example"})
    body = await admin.ok("POST", "/ike/connect", json={"access_token": _token(sub="u1")})
    assert body["connected"] is True
    assert body["expires_in_seconds"] is None


async def test_the_remaining_lifetime_is_reported_in_seconds(admin: Api, ike: FakeIke):
    ike.serves("me.json", {"id": "u1", "email": "surveyor@ike.example"})
    body = await admin.ok("POST", "/ike/connect",
                          json={"access_token": _token(exp=int(time.time()) + 3600)})
    assert 3500 < body["expires_in_seconds"] <= 3600


# ── POST /ike/connect — which ikeGPS, and which department ────────────────────


@pytest.mark.parametrize(
    ("aud", "expected"),
    [
        (["https://staging.office.ikegps.net"], STAGING),
        ("staging-api", STAGING),
        (["ike-prod"], PROD),
        ([], PROD),
    ],
    ids=["staging-list", "staging-bare-string", "prod", "no-audience"],
)
async def test_the_environment_is_read_off_the_token(admin: Api, ike: FakeIke, aud, expected):
    """Staging and production tokens are indistinguishable but not
    interchangeable, so the `aud` claim picks the host. A bare string audience
    is wrapped before the scan, because ikeGPS emits both shapes."""
    ike.serves("me.json", {"id": "u1", "email": "surveyor@ike.example"})
    body = await admin.ok("POST", "/ike/connect", json={"access_token": _token(aud=aud)})
    assert body["base_url"] == expected
    assert ike.calls[0]["base_url"] == expected


async def test_the_department_may_be_pinned_by_the_caller(admin: Api, ike: FakeIke):
    """An explicit department wins over the one on the ikeGPS profile, and is
    sent on the very first request rather than being adopted afterwards."""
    ike.serves("me.json", {"id": "u1", "email": "surveyor@ike.example",
                           "settings": {"department": {"id": "dept-from-profile"}}})
    body = await admin.ok("POST", "/ike/connect", json={
        "access_token": _token(), "department_id": "dept-chosen"})
    assert body["department_id"] == "dept-chosen"
    assert ike.calls[0]["dept_id"] == "dept-chosen"


async def test_a_sole_department_is_adopted_when_the_profile_is_unreadable(
    admin: Api, ike: FakeIke
):
    """Some ikeGPS installs serve none of the three profile endpoints. The
    fallback proves the token works by listing departments — and if there is
    exactly one, there is nothing to ask the user, so it is chosen for them."""
    ike.serves("department.json", {"results": [{"id": "dept-only"}]})
    body = await admin.ok("POST", "/ike/connect", json={"access_token": _token()})
    assert body["department_id"] == "dept-only"
    assert body["email"] is None
    assert ike.paths == ["me.json", "user.json", "user/current.json", "department.json"]


async def test_several_departments_leave_the_choice_open(admin: Api, ike: FakeIke):
    ike.serves("department.json", {"results": [{"id": "dept-a"}, {"id": "dept-b"}]})
    body = await admin.ok("POST", "/ike/connect", json={"access_token": _token()})
    assert body["connected"] is True
    assert body["department_id"] is None


async def test_a_token_ikegps_will_not_answer_for_is_not_stored(admin: Api, ike: FakeIke):
    """Both probes fail, so there is no evidence the token is usable. The
    message names the most common cause — pasting `id_token` instead of
    `access_token` — rather than repeating the upstream error."""
    ike.rejects("department.json", 401)
    r = await admin.post("/ike/connect", json={"access_token": _token()})
    assert r.status_code == 401
    assert "not id_token" in r.json()["detail"]
    assert (await admin.ok("GET", "/ike/status")) == {"connected": False}


@pytest.mark.parametrize("path", ["user.json", "user/current.json"])
async def test_the_profile_is_looked_for_at_three_well_known_paths(
    admin: Api, ike: FakeIke, path
):
    ike.serves(path, {"id": "u1", "email": "surveyor@ike.example"})
    body = await admin.ok("POST", "/ike/connect", json={"access_token": _token()})
    assert body["email"] == "surveyor@ike.example"
    assert ike.paths[-1] == path


async def test_a_profile_served_as_a_single_element_list_is_understood(
    admin: Api, ike: FakeIke
):
    ike.serves("me.json", [{"id": "u1", "email": "surveyor@ike.example"}])
    body = await admin.ok("POST", "/ike/connect", json={"access_token": _token()})
    assert body["email"] == "surveyor@ike.example"


async def test_a_profile_with_neither_id_nor_email_is_not_a_profile(admin: Api, ike: FakeIke):
    """An install that answers `me.json` with something unrecognisable must not
    be read as a successful identity lookup — it falls through to the
    department probe like any other failure."""
    ike.serves("me.json", {"message": "not found"})
    ike.serves("department.json", {"results": [{"id": "dept-only"}]})
    body = await admin.ok("POST", "/ike/connect", json={"access_token": _token()})
    assert body["department_id"] == "dept-only"
    assert "department.json" in ike.paths


async def test_the_relay_only_talks_to_ikegps(admin: Api, ike: FakeIke):
    """`base_url` chooses between two known ikeGPS installs; it is not a URL the caller may
    point the server at. Regression: it was taken as written and fetched, with the
    user's ikeGPS token in the Authorization header and the response relayed back —
    authenticated SSRF reaching cloud metadata and any container-internal service.
    """
    r = await admin.post("/ike/connect", json={
        "access_token": _token(), "base_url": "http://169.254.169.254/latest"})
    assert r.status_code in (400, 422)
    assert ike.calls == [], "the server fetched the caller's URL"


# ── GET /ike/status, POST /ike/disconnect ─────────────────────────────────────


async def test_status_before_connecting_says_only_that(admin: Api):
    assert (await admin.ok("GET", "/ike/status")) == {"connected": False}


async def test_no_route_ever_returns_the_ikegps_token(admin: Api, ike: FakeIke, connected):
    """The token is the one thing the session holds that the browser must not
    get back — the section pastes it once and the server keeps it."""
    for method, url in (("POST", "/ike/connect"), ("GET", "/ike/status")):
        r = await admin.request(method, url, json={"access_token": connected})
        assert connected not in r.text


async def test_disconnecting_drops_the_session(admin: Api, ike: FakeIke, connected):
    assert (await admin.ok("POST", "/ike/disconnect")) == {"connected": False}
    assert (await admin.ok("GET", "/ike/status")) == {"connected": False}
    r = await admin.get("/ike/projects")
    assert r.status_code == 401


async def test_disconnecting_when_never_connected_is_not_an_error(admin: Api):
    assert (await admin.ok("POST", "/ike/disconnect")) == {"connected": False}


async def test_one_users_session_is_invisible_to_another(
    admin: Api, member: Api, ike: FakeIke, connected
):
    """`_sessions` is keyed by Pike user id, and there is no app or org in any
    path — so this keying is the whole of the module's access control."""
    assert (await member.ok("GET", "/ike/status")) == {"connected": False}
    assert (await member.get("/ike/projects")).status_code == 401


async def test_a_session_whose_token_expired_is_swept_on_the_next_read(
    admin: Api, ike: FakeIke, connected
):
    """Written against `_sessions` directly because there is no way to age a
    token through the API, and the behaviour is worth pinning: expiry is
    noticed lazily, on use, not by a timer.

    It also explains the `expired` field `/status` advertises
    (ike_proxy.py:231), which can never be True — `_get_session` pops the
    session and returns None before the handler gets a chance to report on it,
    so an expired session reads as *disconnected* rather than as *expired*.
    """
    ike_proxy._sessions[admin.user_id]["access_token"] = _token(exp=int(time.time()) - 1)
    assert (await admin.ok("GET", "/ike/status")) == {"connected": False}
    assert admin.user_id not in ike_proxy._sessions


async def test_a_live_session_is_never_reported_as_expired(admin: Api, ike: FakeIke, connected):
    assert (await admin.ok("GET", "/ike/status"))["expired"] is False


# ── GET /ike/projects ─────────────────────────────────────────────────────────


async def test_listing_projects_without_a_session_says_how_to_get_one(admin: Api):
    r = await admin.get("/ike/projects")
    assert r.status_code == 401
    assert "paste your access token" in r.json()["detail"]


async def test_an_install_with_no_jobs_returns_an_empty_list(admin: Api, ike: FakeIke, connected):
    ike.serves("job.json", {"results": []})
    assert (await admin.ok("GET", "/ike/projects")) == {"n": 0, "projects": []}


async def test_the_session_supplies_the_host_and_department_for_every_call(
    admin: Api, ike: FakeIke, connected
):
    ike.serves("job.json", {"results": []})
    await admin.ok("GET", "/ike/projects")
    assert ike.calls[-1] == {"token": connected, "base_url": PROD,
                             "dept_id": "dept-9", "path": "job.json", "params": {}}


@pytest.mark.parametrize("key", ["results", "items", "jobs", "collections", "data"])
async def test_the_job_list_is_found_under_any_of_the_keys_ikegps_uses(
    admin: Api, ike: FakeIke, connected, key
):
    """ikeGPS wraps collections differently per endpoint and per version, so
    `_items` accepts any of the names it has been seen to use — and a bare list
    as well."""
    ike.serves("job.json", {key: [{"id": "j1", "name": "Job One"}]})
    assert (await admin.ok("GET", "/ike/projects"))["n"] == 1


async def test_a_bare_list_of_jobs_is_accepted(admin: Api, ike: FakeIke, connected):
    ike.serves("job.json", [{"id": "j1", "name": "Job One"}])
    assert (await admin.ok("GET", "/ike/projects"))["n"] == 1


async def test_an_unrecognised_envelope_yields_no_projects(admin: Api, ike: FakeIke, connected):
    ike.serves("job.json", {"payload": [{"id": "j1"}]})
    assert (await admin.ok("GET", "/ike/projects")) == {"n": 0, "projects": []}


async def test_each_job_is_flattened_to_the_fields_the_picker_shows(
    admin: Api, ike: FakeIke, connected
):
    ike.serves("job.json", {"results": [{
        "id": "j1", "name": "Main Street", "status": "open",
        "createdAt": "2026-01-01", "updatedAt": "2026-02-01", "collectionCount": 12,
    }]})
    project = (await admin.ok("GET", "/ike/projects"))["projects"][0]
    assert project == {"id": "j1", "name": "Main Street", "status": "open",
                       "created_at": "2026-01-01", "updated_at": "2026-02-01",
                       "n_collections": 12}


async def test_the_alternative_spellings_of_every_field_are_accepted(
    admin: Api, ike: FakeIke, connected
):
    """Different ikeGPS endpoints name the same thing `id`/`jobId`/`_id` and
    `name`/`jobName`/`title`. The fallbacks are tried in that order."""
    ike.serves("job.json", {"results": [
        {"jobId": "j1", "jobName": "By jobName", "state": "closed",
         "created": "2026-01-01", "updated": "2026-01-02", "count": 3},
        {"_id": "j2", "title": "By title"},
    ]})
    projects = {p["id"]: p for p in (await admin.ok("GET", "/ike/projects"))["projects"]}
    assert projects["j1"]["name"] == "By jobName"
    assert projects["j1"]["status"] == "closed"
    assert projects["j1"]["n_collections"] == 3
    assert projects["j2"]["name"] == "By title"
    assert projects["j2"]["status"] == ""


async def test_a_job_with_no_name_falls_back_to_its_id(admin: Api, ike: FakeIke, connected):
    ike.serves("job.json", {"results": [{"id": "j1"}]})
    assert (await admin.ok("GET", "/ike/projects"))["projects"][0]["name"] == "j1"


async def test_a_job_with_no_id_is_dropped(admin: Api, ike: FakeIke, connected):
    """It could not be loaded, so offering it would only produce a dead row in
    the picker."""
    ike.serves("job.json", {"results": [{"name": "Nameless"}, {"id": "j1", "name": "Real"}]})
    body = await admin.ok("GET", "/ike/projects")
    assert body["n"] == 1
    assert body["projects"][0]["id"] == "j1"


async def test_projects_are_listed_most_recently_updated_first(
    admin: Api, ike: FakeIke, connected
):
    ike.serves("job.json", {"results": [
        {"id": "old", "updatedAt": "2026-01-01"},
        {"id": "newest", "updatedAt": "2026-03-01"},
        {"id": "undated"},
        {"id": "middle", "updatedAt": "2026-02-01"},
    ]})
    order = [p["id"] for p in (await admin.ok("GET", "/ike/projects"))["projects"]]
    assert order == ["newest", "middle", "old", "undated"]


async def test_non_dict_entries_are_ignored(admin: Api, ike: FakeIke, connected):
    ike.serves("job.json", {"results": ["junk", None, {"id": "j1"}]})
    assert (await admin.ok("GET", "/ike/projects"))["n"] == 1


# ── POST /ike/projects/{job_id}/load ──────────────────────────────────────────


async def test_loading_without_a_session_is_refused(admin: Api):
    assert (await admin.post("/ike/projects/j1/load")).status_code == 401


async def test_loading_asks_for_the_collections_of_that_job_only(
    admin: Api, ike: FakeIke, connected
):
    ike.serves("collection.json", {"results": [COLLECTION]})
    await admin.ok("POST", "/ike/projects/j1/load")
    assert ike.calls[-1]["path"] == "collection.json"
    assert ike.calls[-1]["params"] == {"jobId": "j1"}


async def test_a_job_with_no_collections_is_a_404(admin: Api, ike: FakeIke, connected):
    ike.serves("collection.json", {"results": []})
    r = await admin.post("/ike/projects/j1/load")
    assert r.status_code == 404
    assert "no collections" in r.json()["detail"]


async def test_a_loaded_job_carries_its_provenance(admin: Api, ike: FakeIke, connected):
    ike.serves("collection.json", {"results": [COLLECTION]})
    body = await admin.ok("POST", "/ike/projects/j1/load")
    assert body["source"] == {"ike_job_id": "j1", "endpoint": "collection.json",
                              "n_collections": 1}


async def test_the_job_name_defaults_to_one_built_from_the_id(
    admin: Api, ike: FakeIke, connected
):
    ike.serves("collection.json", {"results": [COLLECTION]})
    body = await admin.ok("POST", "/ike/projects/j1/load")
    assert body["job_name"] == "IKE job j1"
    named = await admin.ok("POST", "/ike/projects/j1/load?job_name=Main%20Street")
    assert named["job_name"] == "Main Street"


async def test_a_collection_becomes_a_pole_in_the_sections_vocabulary(
    admin: Api, ike: FakeIke, connected
):
    """The conversion is the point of the route: ikeGPS's field/value documents
    become flat rows, metres become feet and inches, and the typed values
    (`yesno`, `selectlist`, `nestedlist`) become the strings a cell renders."""
    ike.serves("collection.json", {"results": [COLLECTION]})
    pole = (await admin.ok("POST", "/ike/projects/j1/load"))["poles"][0]

    assert pole["name"] == "1"
    assert pole["id"] == "P-100"
    assert pole["telco_pole"] == "T-7"
    assert pole["type"] == "Wood"
    assert pole["tip"] == "40'"
    assert pole["condition"] == "Good"
    assert pole["grounded"] == "Yes"
    assert pole["work_type"] == "Make Ready > Transfer"
    assert pole["street"] == "1 Main St"
    assert pole["altitude"] == "100'"
    assert pole["accuracy"] == "1'"
    assert (pole["lat"], pole["lon"]) == (37.7749, -122.4194)
    assert pole["_collection_id"] == "col-1"


async def test_spans_anchors_and_equipment_arrive_as_attachments(
    admin: Api, ike: FakeIke, connected
):
    ike.serves("collection.json", {"results": [COLLECTION]})
    body = await admin.ok("POST", "/ike/projects/j1/load")

    assert (body["n_poles"], body["n_spans"], body["n_anchors"]) == (1, 1, 1)
    assert body["spans"][0] == {"pole": "1", "type": "Primary",
                                "length_bearing": "", "environment": "Road"}

    wire, equipment = body["attachments"]
    assert wire["wire"] == "Communications"
    assert wire["span"] == "Primary"
    assert wire["attach_height"] == "20'"
    assert wire["attach_height_ft"] == 20.0
    assert wire["mid_span"] == "18'"
    # Equipment hangs off the pole, not off a span, so it carries no span name.
    assert equipment["usage"] == "Pike Transformer"
    assert equipment["span"] == ""
    assert equipment["attach_height_ft"] == 30.0

    anchor = body["anchors"][0]
    assert anchor["owner"] == "Utility"
    assert anchor["lead"] == "10'"
    assert anchor["guy"] == "3/8"
    assert anchor["utility_owned"] == "No"
    assert anchor["attach_height_ft"] == 25.0

    # Every attachment *and* anchor is also hung on its pole, so the section can
    # draw one pole without re-joining the flat lists itself.
    assert len(body["poles"][0]["attachments"]) == 3


async def test_photos_keep_the_role_of_the_field_that_captured_them(
    admin: Api, ike: FakeIke, connected
):
    ike.serves("collection.json", {"results": [COLLECTION]})
    body = await admin.ok("POST", "/ike/projects/j1/load")
    photo = body["poles"][0]["photos"][0]
    assert photo == {"id": "cap-1", "role": "Pole Photo",
                     "collected_at": "2026-01-01T00:00:00Z",
                     "resolution": "4032x3024", "has_full": True, "markers": []}
    assert body["n_photos"] == 1


async def test_poles_are_ordered_by_sequence_numerically(admin: Api, ike: FakeIke, connected):
    """Sequence is a string in ikeGPS, so "10" has to sort after "9"; anything
    that is not a number sorts after everything that is."""
    def _pole(sequence):
        return {"id": f"col-{sequence}",
                "fields": [{"field": "sequence", "type": "text", "value": sequence}]}

    ike.serves("collection.json", {"results": [
        _pole("10"), _pole("B"), _pole("9"), _pole("2"), _pole("A")]})
    body = await admin.ok("POST", "/ike/projects/j1/load")
    assert [p["name"] for p in body["poles"]] == ["2", "9", "10", "A", "B"]


async def test_two_collections_of_the_same_pole_share_one_attachment_list(
    admin: Api, ike: FakeIke, connected
):
    """Attachments are joined to poles by pole *name*, not by collection id.

    Two collections carrying the same sequence — the same pole surveyed twice,
    or two surveys that both left sequence blank — therefore produce two pole
    rows that each show the union of both sets of attachments. Recorded rather
    than pinned as a defect: a pole measured across two collections genuinely
    does have all of those attachments, and keying by collection id would
    scatter them. It matters only if sequences repeat by accident, so the
    behaviour is stated here to be deliberate.
    """
    def _collection(cid, usage):
        return {"id": cid, "fields": [
            {"field": "sequence", "type": "text", "value": "1"},
            {"field": "span", "type": "subform", "value": [{"fields": [
                {"field": "spanType", "type": "text", "value": "Primary"},
                {"field": "spanWire", "type": "subform", "value": [{"fields": [
                    {"field": "usage", "name": "Usage Group", "type": "text", "value": usage},
                ]}]},
            ]}]},
        ]}

    ike.serves("collection.json",
               {"results": [_collection("a", "Power"), _collection("b", "Comms")]})
    body = await admin.ok("POST", "/ike/projects/j1/load")
    assert body["n_poles"] == 2
    for pole in body["poles"]:
        assert [a["wire"] for a in pole["attachments"]] == ["Power", "Comms"]


# ── `_ike_get` itself: how an ikeGPS response becomes a Pike one ──────────────
#
# These replace the HTTP client rather than `_ike_get`, because the mapping from
# upstream status code to Pike status code *is* the subject. The session is
# written straight into the store: going through `/connect` would mean scripting
# the probe sequence as well, which is not what is being tested here.


@pytest.fixture
def upstream(monkeypatch):
    """Answer `_ike_get`'s outbound requests from a handler, in-process.

    `_ike_get` constructs its own `httpx.AsyncClient`, so the class it reaches
    for is what gets replaced. The patch is undone at the end of the test; it is
    narrow in time but global in reach, so nothing else in these tests may make
    an outbound call while it is in place.
    """
    box: dict = {"requests": []}

    def install(handler):
        def _handler(request: httpx.Request) -> httpx.Response:
            box["requests"].append(request)
            return handler(request)

        class _Client(httpx.AsyncClient):
            def __init__(self, *args, **kwargs):
                kwargs.pop("verify", None)
                kwargs.pop("timeout", None)
                super().__init__(*args, transport=httpx.MockTransport(_handler), **kwargs)

        monkeypatch.setattr(ike_proxy.httpx, "AsyncClient", _Client)
        return box

    box["install"] = install
    return box


@pytest.fixture
def session_row(admin: Api) -> dict:
    row = {"access_token": "tok-123", "department_id": "dept-9", "base_url": PROD,
           "email": None, "name": "", "connected_at": "2026-01-01T00:00:00Z"}
    ike_proxy._sessions[admin.user_id] = row
    return row


async def test_the_request_carries_the_headers_ikegps_requires(
    admin: Api, upstream, session_row
):
    upstream["install"](lambda request: httpx.Response(200, json={"results": []}))
    await admin.ok("GET", "/ike/projects")

    request = upstream["requests"][0]
    assert str(request.url) == f"{PROD}/job.json"
    assert request.headers["authorization"] == "Bearer tok-123"
    assert request.headers["x-ike-requester"] == "ikeRequester"
    assert request.headers["x-ike-department-id"] == "dept-9"


async def test_no_department_header_is_sent_when_there_is_no_department(
    admin: Api, upstream, session_row
):
    """ikeGPS treats the header as a filter, so sending it empty would scope the
    request to a department called "" rather than to all of them."""
    session_row["department_id"] = None
    upstream["install"](lambda request: httpx.Response(200, json={"results": []}))
    await admin.ok("GET", "/ike/projects")
    assert "x-ike-department-id" not in upstream["requests"][0].headers


@pytest.mark.parametrize("status", [401, 403])
async def test_an_upstream_rejection_asks_for_a_fresh_token(
    admin: Api, upstream, session_row, status
):
    """A 403 from ikeGPS is reported as a 401 by Pike: the user's *Pike* session
    is fine, so "forbidden" would send the UI to the login page. What is stale
    is the pasted token, and the message says so."""
    upstream["install"](lambda request: httpx.Response(status, text="denied"))
    r = await admin.get("/ike/projects")
    assert r.status_code == 401
    assert "re-copy a fresh one" in r.json()["detail"]


async def test_the_422_ikegps_uses_for_a_bad_token_is_read_as_one(
    admin: Api, upstream, session_row
):
    upstream["install"](lambda request: httpx.Response(422, text="Invalid TOKEN supplied"))
    r = await admin.get("/ike/projects")
    assert r.status_code == 401
    assert "invalid/expired" in r.json()["detail"]


async def test_a_422_about_anything_else_is_an_upstream_fault(
    admin: Api, upstream, session_row
):
    upstream["install"](lambda request: httpx.Response(422, text="jobId must be a number"))
    r = await admin.get("/ike/projects")
    assert r.status_code == 502
    assert "jobId must be a number" in r.json()["detail"]


async def test_an_upstream_error_is_reported_as_a_bad_gateway(
    admin: Api, upstream, session_row
):
    upstream["install"](lambda request: httpx.Response(500, text="x" * 500))
    r = await admin.get("/ike/projects")
    assert r.status_code == 502
    detail = r.json()["detail"]
    assert detail.startswith("ikeGPS returned 500: ")
    # Truncated: an upstream HTML error page must not become the error message.
    assert detail.count("x") == 200


async def test_an_unreachable_ikegps_is_reported_as_a_bad_gateway(
    admin: Api, upstream, session_row
):
    def _refuse(request):
        raise httpx.ConnectError("connection refused", request=request)

    upstream["install"](_refuse)
    r = await admin.get("/ike/projects")
    assert r.status_code == 502
    assert "Could not reach ikeGPS" in r.json()["detail"]


async def test_a_non_json_success_is_passed_through_as_text(
    admin: Api, upstream, session_row
):
    """`_ike_get` returns the raw text rather than failing, so a proxy's HTML
    interstitial reaches the caller as an empty project list instead of a 500."""
    upstream["install"](lambda request: httpx.Response(200, text="<html>hello</html>"))
    assert (await admin.ok("GET", "/ike/projects")) == {"n": 0, "projects": []}


async def test_none_valued_query_params_are_not_sent(admin: Api, upstream, session_row):
    """`/load` passes `jobId` and nothing else, but `_ike_get` is called
    elsewhere with optional params; an unset one must not become `?x=None`."""
    upstream["install"](lambda request: httpx.Response(200, json={"results": [COLLECTION]}))
    await admin.ok("POST", "/ike/projects/j1/load")
    assert upstream["requests"][0].url.params["jobId"] == "j1"
    assert "None" not in str(upstream["requests"][0].url)


# ── Authentication ────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("method", "url"),
    [("POST", "/ike/connect"), ("GET", "/ike/status"), ("POST", "/ike/disconnect"),
     ("GET", "/ike/projects"), ("POST", "/ike/projects/j1/load")],
)
async def test_every_route_requires_a_pike_session(anon, method, url):
    r = await anon(method, url, json={"access_token": "x"})
    assert r.status_code == 401
