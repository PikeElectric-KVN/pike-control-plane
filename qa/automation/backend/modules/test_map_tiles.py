"""Module: `app/api/routes/map_tiles.py` — basemap settings and the tile proxy.

Five routes in two halves. The settings half (`/apps/{id}/map-tiles/...`) reads
and writes which basemap an app draws and the key it draws with; the tile half
(`/map-tiles/{z}/{x}/{y}`) serves one tile.

The shape of the module follows from one constraint: **Leaflet loads tiles as
`<img src>`, which cannot carry an `Authorization` header.** So the tile route
is the only unauthenticated route in the product that reads app data, and it
substitutes a short-lived signed token in the query string for the session it
cannot have. Everything else here — why keyed providers are proxied and the
keyless one is not, why the config route mints a token, why a tile answers with
`Cache-Control: private` — is downstream of that.

The provider key is the asset. It is stored as an `app_integrations` row of
type `maps` (the same row `app_integrations.py` manages) and must never reach a
browser, so the tests check both that no response carries it and that the URL
the server resolves does.

Nothing here may touch the network. Saves pass `verify: False` unless the
verification branch is the subject, and the tests that exercise URL resolution
replace `fetch_tile` only — so `tile_url`, which builds the upstream URL from
the provider table, runs for real.
"""
from __future__ import annotations

import re

import pytest

from app.services import map_tile_service as tiles

from .conftest import Api, app_user

pytestmark = pytest.mark.asyncio

KEY = "test-key-123"
OSM_TEMPLATE = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"


def _error(response) -> dict:
    body = response.json()
    assert "error" in body, f"not a handled application error: {body}"
    return body["error"]


def _detail(response) -> object:
    body = response.json()
    assert "detail" in body, f"not a FastAPI error: {body}"
    return body["detail"]


def _tile_token(config: dict) -> str:
    """Pull the signed token out of the proxy URL the config route hands back."""
    match = re.search(r"[?&]t=([^&]+)", config["light_url"])
    assert match, f"no tile token in {config['light_url']}"
    return match.group(1)


@pytest.fixture
def settings_url(app) -> str:
    return f"/apps/{app['id']}/map-tiles/settings"


@pytest.fixture
def config_url(app) -> str:
    return f"/apps/{app['id']}/map-tiles/config"


@pytest.fixture
async def keyed(admin: Api, settings_url) -> str:
    """The app draws MapTiler tiles with `KEY`. Returns the key."""
    await admin.ok("PUT", settings_url,
                   json={"provider": "maptiler", "key": KEY, "verify": False})
    return KEY


@pytest.fixture
async def tile_token(admin: Api, config_url, keyed) -> str:
    return _tile_token(await admin.ok("GET", config_url))


@pytest.fixture
def fetched(monkeypatch) -> dict:
    """Capture the URL `get_tile` resolves instead of fetching it.

    Only `fetch_tile` is replaced: `tile_url` — the provider templates, the
    subdomain rule, the retina suffix and the key substitution — is the part
    worth testing, and it runs unchanged.
    """
    box: dict = {"urls": []}

    async def _fake_fetch(url: str):
        box["urls"].append(url)
        if isinstance(box.get("raises"), Exception):
            raise box["raises"]
        return box.get("body", b"\x89PNG tile"), box.get("content_type", "image/png")

    monkeypatch.setattr(tiles, "fetch_tile", _fake_fetch)
    return box


@pytest.fixture
def google_session(monkeypatch):
    """Pre-seed Google's minted session token.

    `_google_session_token` reuses a cached token and only calls Google when
    there is none, so seeding the cache is what keeps the Google branch of
    `tile_url` testable without a network call or a billing account.
    """
    cache = {}
    monkeypatch.setattr(tiles, "_google_sessions", cache)

    def _seed(app_id: str, variant: str = "light", token: str = "sess-abc"):
        cache[(app_id, variant)] = tiles._GoogleSession(token=token)

    return _seed


# ── GET /map-tiles/providers ──────────────────────────────────────────────────


async def test_the_provider_catalogue_is_app_independent(admin: Api):
    body = await admin.ok("GET", "/map-tiles/providers")
    assert body["default"] == "osm"
    assert [p["id"] for p in body["providers"]] == [
        "osm", "carto", "maptiler", "stadia", "mapbox", "google", "custom"]


async def test_the_catalogue_says_what_each_provider_needs(admin: Api):
    """The settings card renders from this alone — whether to ask for a key,
    where to get one, and whether a dark basemap exists."""
    providers = {p["id"]: p for p in (await admin.ok("GET", "/map-tiles/providers"))["providers"]}
    assert providers["osm"]["needs_key"] is False
    assert providers["osm"]["supports_dark"] is False
    assert providers["maptiler"]["needs_key"] is True
    assert providers["maptiler"]["supports_dark"] is True
    assert providers["maptiler"]["signup_url"].startswith("https://")
    assert providers["mapbox"]["max_zoom"] == 22


async def test_the_catalogue_carries_no_keys_and_no_templates(admin: Api, keyed):
    """It is static and app-independent, so it must not pick up the calling
    app's key — and the URL templates stay server-side, because for a keyed
    provider the browser is never the one filling `{key}` in."""
    body = await admin.ok("GET", "/map-tiles/providers")
    assert KEY not in str(body)
    for provider in body["providers"]:
        assert set(provider) == {"id", "label", "needs_key", "signup_url",
                                 "notes", "max_zoom", "supports_dark"}


async def test_the_catalogue_still_requires_a_login(anon):
    assert (await anon("GET", "/map-tiles/providers")).status_code == 401


# ── PUT /apps/{app_id}/map-tiles/settings ─────────────────────────────────────


async def test_saving_a_provider_reports_it_back(admin: Api, settings_url):
    body = await admin.ok("PUT", settings_url,
                          json={"provider": "maptiler", "key": KEY, "verify": False})
    assert body == {"provider": "maptiler", "configured": True, "has_key": True,
                    "light_url": None, "dark_url": None}


async def test_the_saved_key_is_never_returned(admin: Api, settings_url, config_url, keyed):
    for url in (settings_url, config_url):
        r = await admin.get(url)
        assert r.status_code == 200
        assert KEY not in r.text


async def test_an_unknown_provider_is_refused(admin: Api, settings_url):
    r = await admin.put(settings_url, json={"provider": "here-maps", "verify": False})
    assert r.status_code == 400
    assert _detail(r) == "Unknown basemap provider: here-maps"


async def test_a_keyed_provider_needs_a_key(admin: Api, settings_url):
    r = await admin.put(settings_url, json={"provider": "maptiler", "verify": False})
    assert r.status_code == 400
    assert _detail(r) == "MapTiler requires an API key"


async def test_the_keyless_provider_needs_none(admin: Api, settings_url):
    body = await admin.ok("PUT", settings_url, json={"provider": "osm", "verify": False})
    assert body["configured"] is True
    assert body["has_key"] is False


async def test_a_blank_key_on_re_save_keeps_the_stored_one(
    admin: Api, settings_url, config_url, keyed, fetched, anon
):
    """The card never shows the key, so it cannot send it back. Re-saving to
    change only the provider must not therefore wipe the credential."""
    await admin.ok("PUT", settings_url, json={"provider": "stadia", "verify": False})
    settings = await admin.ok("GET", settings_url)
    assert settings["provider"] == "stadia"
    assert settings["has_key"] is True

    token = _tile_token(await admin.ok("GET", config_url))
    await anon("GET", f"/map-tiles/1/2/3?t={token}")
    assert fetched["urls"][0].endswith(f"api_key={KEY}")


async def test_a_custom_provider_needs_a_tile_url(admin: Api, settings_url):
    r = await admin.put(settings_url,
                        json={"provider": "custom", "key": KEY, "verify": False})
    assert r.status_code == 400
    assert _detail(r) == "A custom provider needs at least a light tile URL"


async def test_blank_urls_are_stored_as_absent(admin: Api, settings_url):
    """`""` and "not set" have to mean the same thing, or `tile_url`'s fallback
    from the dark template to the light one would resolve to an empty URL."""
    body = await admin.ok("PUT", settings_url, json={
        "provider": "custom", "key": KEY, "verify": False,
        "light_url": "  https://tiles.example/{z}/{x}/{y}.png  ", "dark_url": "   ",
    })
    assert body["light_url"] == "https://tiles.example/{z}/{x}/{y}.png"
    assert body["dark_url"] is None


async def test_a_custom_tile_server_may_be_keyless(admin: Api, settings_url):
    """Regression: the config route once branched on needs_key, so a keyless custom
    provider was handed to the browser instead of being relayed.
    """
    body = await admin.ok("PUT", settings_url, json={
        "provider": "custom", "verify": False,
        "light_url": "https://tiles.internal.example/{z}/{x}/{y}.png",
    })
    assert body["has_key"] is False


# ── PUT … verify=true ─────────────────────────────────────────────────────────


async def test_a_verified_save_fetches_one_tile_first(admin: Api, settings_url, fetched):
    """The point of `verify` is that a wrong key fails on the settings card,
    where the user can fix it, rather than on a blank map an hour later."""
    await admin.ok("PUT", settings_url, json={"provider": "maptiler", "key": KEY})
    assert fetched["urls"] == [f"https://api.maptiler.com/maps/dataviz-light/1/1/1.png?key={KEY}"]


async def test_a_key_the_provider_rejects_is_refused_at_save_time(
    admin: Api, settings_url, fetched
):
    fetched["raises"] = tiles.MapTileError(
        "The basemap provider rejected the key (401/403). Check the key in App Settings.")
    r = await admin.put(settings_url, json={"provider": "maptiler", "key": "wrong"})
    assert r.status_code == 400
    assert "rejected the key" in _detail(r)
    assert (await admin.ok("GET", settings_url))["configured"] is False


async def test_an_empty_tile_counts_as_a_failed_verification(
    admin: Api, settings_url, fetched
):
    """Some providers answer a bad key with 200 and no body rather than a 401."""
    fetched["body"] = b""
    r = await admin.put(settings_url, json={"provider": "maptiler", "key": KEY})
    assert r.status_code == 400
    assert "empty tile" in _detail(r)


# ── GET /apps/{app_id}/map-tiles/settings ─────────────────────────────────────


async def test_an_app_that_never_chose_a_basemap_reports_the_default(
    admin: Api, settings_url
):
    assert (await admin.ok("GET", settings_url)) == {
        "provider": "osm", "configured": False, "has_key": False,
        "light_url": None, "dark_url": None}


async def test_the_settings_card_reflects_what_was_saved(admin: Api, settings_url, keyed):
    assert (await admin.ok("GET", settings_url)) == {
        "provider": "maptiler", "configured": True, "has_key": True,
        "light_url": None, "dark_url": None}


# ── DELETE /apps/{app_id}/map-tiles/settings ──────────────────────────────────


async def test_clearing_the_basemap_deletes_the_key_with_it(
    admin: Api, app, settings_url, keyed
):
    """Not just unlinked — the integration row goes, so the key is gone from
    the database rather than left behind pointing at an unused provider."""
    await admin.ok("DELETE", settings_url, 204)
    assert (await admin.ok("GET", settings_url))["configured"] is False

    cards = await admin.ok("GET", f"/apps/{app['id']}/integrations")
    assert next(c for c in cards if c["integration_type"] == "maps")["configured"] is False


async def test_clearing_a_basemap_that_was_never_set_is_still_a_204(admin: Api, settings_url):
    """Unlike `DELETE /apps/{id}/integrations/maps`, which 404s on the same
    state. This route is "revert to the default", which is idempotent; that one
    is "remove this row", which is not."""
    await admin.ok("DELETE", settings_url, 204)
    await admin.ok("DELETE", settings_url, 204)


# ── GET /apps/{app_id}/map-tiles/config ───────────────────────────────────────


async def test_a_keyless_basemap_is_drawn_by_the_browser_directly(admin: Api, config_url):
    """OSM's tile policy asks that traffic not be funnelled through one IP, and
    there is no credential to protect, so the renderer gets the real template.
    `{s}` is left for Leaflet; `{r}` is resolved here because Leaflet has no
    retina placeholder."""
    config = await admin.ok("GET", config_url)
    assert config["provider"] == "osm"
    assert config["light_url"] == OSM_TEMPLATE
    assert config["dark_url"] == OSM_TEMPLATE
    assert config["max_zoom"] == 19
    assert "OpenStreetMap" in config["attribution"]
    assert config["subdomains"] == ""


async def test_a_keyed_basemap_is_drawn_through_the_proxy(admin: Api, config_url, keyed):
    config = await admin.ok("GET", config_url)
    assert config["provider"] == "maptiler"
    assert config["light_url"].startswith("/api/v1/map-tiles/{z}/{x}/{y}?t=")
    assert config["light_url"].endswith("&v=light")
    assert config["dark_url"].endswith("&v=dark")
    assert _tile_token(config) not in ("", None)
    assert KEY not in str(config)


async def test_the_proxy_url_keeps_leaflets_placeholders_unresolved(
    admin: Api, config_url, keyed
):
    """`{z}/{x}/{y}` are Leaflet's to fill in per tile; only the token is baked."""
    config = await admin.ok("GET", config_url)
    assert "/map-tiles/{z}/{x}/{y}?" in config["light_url"]
    assert config["subdomains"] == "", "a proxied provider resolves {s} server-side"


async def test_configured_means_a_different_thing_on_each_route(
    admin: Api, settings_url, config_url
):
    """Worth stating because the two routes disagree by design.

    `/config` answers "can a renderer draw?" — true for the keyless default,
    which needs nothing. `/settings` answers "did anyone choose?" — false for
    the same app. Reading either as the other produces a settings card that
    claims an app is configured when it has never been touched.
    """
    assert (await admin.ok("GET", config_url))["configured"] is True
    assert (await admin.ok("GET", settings_url))["configured"] is False


# ── GET /map-tiles/{z}/{x}/{y} ────────────────────────────────────────────────


async def test_a_tile_needs_no_login_only_the_signed_token(anon, tile_token, fetched):
    """The route exists in this shape because an `<img>` cannot send a bearer
    header. A tile is fetched with no session at all."""
    r = await anon("GET", f"/map-tiles/3/4/5?t={tile_token}")
    assert r.status_code == 200
    assert r.content == b"\x89PNG tile"
    assert r.headers["content-type"] == "image/png"


async def test_a_tile_is_cached_privately(anon, tile_token, fetched):
    """`private` because the URL is user-scoped: a shared cache would hand one
    user's authority to the next."""
    r = await anon("GET", f"/map-tiles/3/4/5?t={tile_token}")
    assert r.headers["cache-control"] == "private, max-age=86400"


async def test_the_upstream_url_carries_the_key_and_the_coordinates(
    anon, tile_token, fetched
):
    await anon("GET", f"/map-tiles/3/4/5?t={tile_token}")
    assert fetched["urls"] == [
        f"https://api.maptiler.com/maps/dataviz-light/3/4/5.png?key={KEY}"]


async def test_the_dark_variant_uses_the_dark_template(anon, tile_token, fetched):
    await anon("GET", f"/map-tiles/3/4/5?t={tile_token}&v=dark")
    assert "dataviz-dark" in fetched["urls"][0]


async def test_a_retina_request_asks_for_the_2x_tile(anon, tile_token, fetched):
    await anon("GET", f"/map-tiles/3/4/5?t={tile_token}&r=true")
    assert fetched["urls"][0].startswith(
        "https://api.maptiler.com/maps/dataviz-light/3/4/5@2x.png")


async def test_a_provider_with_no_retina_tiles_drops_the_suffix(
    admin: Api, anon, app, settings_url, config_url, fetched, google_session
):
    """`{r}` is substituted with the provider's suffix or with nothing — asking
    Google for `@2x` would produce a URL it has no tile at."""
    google_session(app["id"], "light", "sess-abc")
    await admin.ok("PUT", settings_url,
                   json={"provider": "google", "key": KEY, "verify": False})
    token = _tile_token(await admin.ok("GET", config_url))
    await anon("GET", f"/map-tiles/3/4/5?t={token}&r=true")
    assert "@2x" not in fetched["urls"][0]


async def test_a_sharded_provider_picks_its_subdomain_deterministically(
    admin: Api, anon, settings_url, config_url, fetched
):
    """Same rule as Leaflet's, so a given tile always resolves to the same host
    and stays in the browser cache."""
    await admin.ok("PUT", settings_url,
                   json={"provider": "carto", "key": KEY, "verify": False})
    token = _tile_token(await admin.ok("GET", config_url))

    for x, y, expected in ((1, 1, "c"), (0, 0, "a"), (1, 2, "d")):
        await anon("GET", f"/map-tiles/5/{x}/{y}?t={token}")
        assert fetched["urls"][-1].startswith(f"https://{expected}.basemaps.cartocdn.com/")


async def test_google_tiles_carry_a_server_minted_session(
    admin: Api, anon, app, settings_url, config_url, fetched, google_session
):
    """Google will not serve a tile without a session token, and minting one
    carries the key — so it has to happen here rather than in the browser. This
    is the whole reason the proxy generalises to every keyed provider."""
    google_session(app["id"], "light", "sess-abc")
    await admin.ok("PUT", settings_url,
                   json={"provider": "google", "key": KEY, "verify": False})
    token = _tile_token(await admin.ok("GET", config_url))

    await anon("GET", f"/map-tiles/3/4/5?t={token}")
    assert fetched["urls"][0] == (
        f"https://tile.googleapis.com/v1/2dtiles/3/4/5?session=sess-abc&key={KEY}")


async def test_a_custom_template_is_used_as_written(
    admin: Api, anon, settings_url, config_url, fetched
):
    await admin.ok("PUT", settings_url, json={
        "provider": "custom", "key": KEY, "verify": False,
        "light_url": "https://tiles.example/v1/{z}/{x}/{y}.png?token={key}",
    })
    token = _tile_token(await admin.ok("GET", config_url))
    await anon("GET", f"/map-tiles/3/4/5?t={token}")
    assert fetched["urls"][0] == f"https://tiles.example/v1/3/4/5.png?token={KEY}"


async def test_a_custom_basemap_with_no_dark_template_falls_back_to_the_light_one(
    admin: Api, anon, settings_url, config_url, fetched
):
    await admin.ok("PUT", settings_url, json={
        "provider": "custom", "key": KEY, "verify": False,
        "light_url": "https://tiles.example/{z}/{x}/{y}.png",
    })
    token = _tile_token(await admin.ok("GET", config_url))
    await anon("GET", f"/map-tiles/3/4/5?t={token}&v=dark")
    assert fetched["urls"][0] == "https://tiles.example/3/4/5.png"


async def test_an_upstream_failure_is_a_bad_gateway(anon, tile_token, fetched):
    """502 rather than 500: the map went blank because the provider did, and
    whoever reads the log should be able to tell those apart."""
    fetched["raises"] = tiles.MapTileError("Basemap provider returned 429.")
    r = await anon("GET", f"/map-tiles/3/4/5?t={tile_token}")
    assert r.status_code == 502
    assert _detail(r) == "Basemap provider returned 429."


@pytest.mark.parametrize("variant", ["satellite", "", "LIGHT"])
async def test_only_the_two_known_variants_are_accepted(anon, tile_token, fetched, variant):
    r = await anon("GET", f"/map-tiles/3/4/5?t={tile_token}&v={variant}")
    assert r.status_code == 422


async def test_non_numeric_coordinates_are_rejected(anon, tile_token, fetched):
    assert (await anon("GET", f"/map-tiles/3/4/abc?t={tile_token}")).status_code == 422


# ── The tile token ────────────────────────────────────────────────────────────


async def test_a_tile_request_without_a_token_is_refused(anon, fetched):
    r = await anon("GET", "/map-tiles/3/4/5")
    assert r.status_code == 422, "the token is a required query parameter"


async def test_an_unreadable_token_is_refused(anon, fetched):
    r = await anon("GET", "/map-tiles/3/4/5?t=not-a-jwt")
    assert r.status_code == 401
    assert fetched["urls"] == []


async def test_an_ordinary_login_token_is_not_a_tile_token(admin: Api, anon, fetched):
    """The scope claim is what separates them. Without the check, every session
    JWT in a browser's memory would also be a key to this app's tile budget —
    and the route has no other authority to lean on."""
    login_jwt = admin.headers["Authorization"].removeprefix("Bearer ")
    r = await anon("GET", f"/map-tiles/3/4/5?t={login_jwt}")
    assert r.status_code == 401
    assert _detail(r) == "Not a tile token"


async def test_a_tile_token_names_one_app(admin: Api, anon, org, config_url, keyed, fetched):
    """The app is read off the token, not off the path — so a token minted for
    one app can only ever draw that app's basemap, whatever the caller does to
    the URL."""
    other = await admin.ok("POST", f"/orgs/{org['id']}/apps", 201, json={"name": "Second"})
    await admin.ok("PUT", f"/apps/{other['id']}/map-tiles/settings",
                   json={"provider": "stadia", "key": "other-key", "verify": False})

    token = _tile_token(await admin.ok("GET", config_url))
    await anon("GET", f"/map-tiles/3/4/5?t={token}")
    assert fetched["urls"][0].startswith("https://api.maptiler.com/")


# ── Access control ────────────────────────────────────────────────────────────


async def test_any_app_member_may_read_the_config(admin: Api, org, app, config_url, keyed):
    """Viewing a page means drawing its maps, so `/config` is gated on
    membership alone — the narrower `require_app_config_access` would leave
    portal users looking at empty map widgets."""
    for role in ("Viewer", "Contributor"):
        user = await app_user(admin, org, app, role)
        assert (await user.ok("GET", config_url))["provider"] == "maptiler"


async def test_a_portal_only_member_may_still_draw_maps(
    admin: Api, org, app, member: Api, config_url, keyed
):
    """The pair that shows `/config` and `/settings` are deliberately gated
    differently: the portal has maps but no settings screen."""
    await admin.ok("POST", f"/orgs/{org['id']}/members", 201,
                   json={"user_id": member.user_id, "role": "member"})
    roles = await admin.ok("GET", f"/apps/{app['id']}/roles")
    viewer_role = next(r for r in roles if r["name"] == "Viewer")
    await admin.ok("POST", f"/apps/{app['id']}/members", 201,
                   json={"user_id": member.user_id, "role_id": viewer_role["id"],
                         "portal_only": True})

    assert (await member.ok("GET", config_url))["provider"] == "maptiler"
    assert (await member.get(f"/apps/{app['id']}/map-tiles/settings")).status_code == 403


async def test_a_stranger_may_not_read_the_config(member: Api, config_url):
    assert (await member.get(config_url)).status_code == 403


async def test_a_stranger_may_not_read_the_settings(member: Api, settings_url):
    assert (await member.get(settings_url)).status_code == 403


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
async def test_a_viewer_cannot_change_the_basemap(
    admin: Api, org, app, settings_url, keyed, method
):
    """Regression: the basemap writes once required only app-config access, so a Viewer
    could replace the provider key the sibling integrations route guards with
    is_app_admin.
    """
    viewer = await app_user(admin, org, app, "Viewer")
    r = await viewer.request(method, settings_url,
                             json={"provider": "custom", "verify": False,
                                   "key": "attacker-key",
                                   "light_url": "http://169.254.169.254/latest/meta-data/"})
    assert r.status_code == 403


async def test_a_portal_only_member_cannot_change_the_basemap(
    admin: Api, org, app, member: Api, settings_url
):
    await admin.ok("POST", f"/orgs/{org['id']}/members", 201,
                   json={"user_id": member.user_id, "role": "member"})
    roles = await admin.ok("GET", f"/apps/{app['id']}/roles")
    admin_role = next(r for r in roles if r["name"] == "Admin")
    await admin.ok("POST", f"/apps/{app['id']}/members", 201,
                   json={"user_id": member.user_id, "role_id": admin_role["id"],
                         "portal_only": True})

    r = await member.put(settings_url, json={"provider": "osm", "verify": False})
    assert r.status_code == 403
    assert "Portal-only" in _error(r)["message"]


async def test_a_stranger_cannot_change_the_basemap(member: Api, settings_url):
    r = await member.put(settings_url, json={"provider": "osm", "verify": False})
    assert r.status_code == 403


@pytest.mark.parametrize("url_suffix", ["config", "settings"])
async def test_the_settings_routes_require_a_login(anon, app, url_suffix):
    r = await anon("GET", f"/apps/{app['id']}/map-tiles/{url_suffix}")
    assert r.status_code == 401
