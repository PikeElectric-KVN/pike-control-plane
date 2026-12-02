"""Basemap tile providers for map widgets.

Every map in the product — the Maps builder, the `map` page widget, and the
Leaflet maps the AI builder writes into custom pages — draws its background
tiles through here.

Why a server-side proxy rather than putting the tile URL in the browser:

  * The provider key is stored encrypted per app (`app_integrations`, type
    `maps`) and is never returned to a client. A tile URL built in the browser
    would publish it.
  * Leaflet requests tiles as plain `<img src>`, which cannot carry an
    `Authorization` header, so the tile route authenticates with a short-lived
    signed token in the query string instead (see `app/api/routes/map_tiles`).
  * Google's Map Tiles API has no simple keyed URL at all: a session token must
    be minted server-side first and refreshed when it expires. Proxying makes
    Google look like every other provider to the renderer.
  * AI-generated sections run in a null-origin sandbox, which cannot use a
    referrer-restricted key. A proxied tile is origin-agnostic.

Adding a provider means one `_PROVIDERS` entry; nothing else in the stack knows
the difference.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

import httpx

from app.core.logger import get_logger

logger = get_logger(__name__)

#: How long a minted Google session token is reused before being refreshed.
#: Google's tokens last ~2 weeks; refreshing daily keeps us far from the edge
#: without minting one per tile.
_GOOGLE_SESSION_TTL = 23 * 60 * 60

#: Upstream fetch budget. A basemap CDN answers in tens of milliseconds; a
#: slow tile is better dropped than left holding a worker.
_TILE_TIMEOUT = 10.0


@dataclass(frozen=True)
class Provider:
    """One basemap source.

    `light` / `dark` are URL templates in Leaflet's vocabulary (`{z}`, `{x}`,
    `{y}`, `{s}`, `{r}`) plus `{key}` for the app's credential. The two styles
    let a page follow the app theme the way the old CARTO pair did.
    """
    id: str
    label: str
    light: str
    dark: str
    attribution: str
    #: False for providers that serve anonymous traffic (OpenStreetMap), and for
    #: `custom`, where a key is allowed but not required.
    needs_key: bool = True
    #: Whether tiles are fetched server-side and relayed, rather than the
    #: template being handed to the browser. Deliberately separate from
    #: `needs_key`: `custom` may be keyless *and* must still be proxied, because
    #: its whole use case is an internal tile server the backend can reach and
    #: the browser cannot — and because a key, when supplied, must not be
    #: published in a URL the page can read.
    proxied: bool = True
    max_zoom: int = 19
    #: Subdomains for `{s}`, when the provider shards across hostnames.
    subdomains: tuple[str, ...] = ()
    #: Retina suffix substituted for `{r}` — empty when unsupported.
    retina: str = "@2x"
    #: Where to get a key, shown in the settings card.
    signup_url: str = ""
    notes: str = ""


_PROVIDERS: dict[str, Provider] = {
    # Keyless fallback. Deliberately first: an app with no `maps` integration
    # still renders a map rather than an error. OSM has no dark style, so the
    # dark theme gets the same tiles (the map chrome is themed by CSS).
    "osm": Provider(
        id="osm",
        label="OpenStreetMap",
        light="https://tile.openstreetmap.org/{z}/{x}/{y}.png",
        dark="https://tile.openstreetmap.org/{z}/{x}/{y}.png",
        attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
        needs_key=False,
        proxied=False,
        retina="",
        notes=(
            "No key required, but OpenStreetMap's tile policy warns that access "
            "for commercial services may be withdrawn at any time, and there is "
            "no dark basemap. Fine for development; configure a provider below "
            "for anything you ship."
        ),
    ),
    "carto": Provider(
        id="carto",
        label="CARTO",
        light="https://{s}.basemaps.cartocdn.com/light_all/{z}/{x}/{y}{r}.png?key={key}",
        dark="https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png?key={key}",
        attribution='&copy; <a href="https://carto.com/">CARTO</a> &copy; <a href="https://www.openstreetmap.org/copyright">OSM</a>',
        subdomains=("a", "b", "c", "d"),
        signup_url="https://carto.com/basemaps/apikey/",
        notes=(
            "The basemap this product used before CARTO began requiring a key. "
            "Free to 5M tiles/month and the key arrives by email with no account. "
            "CARTO has said the raster basemaps are being retired, so treat this "
            "as the low-effort option rather than the durable one."
        ),
    ),
    "maptiler": Provider(
        id="maptiler",
        label="MapTiler",
        light="https://api.maptiler.com/maps/dataviz-light/{z}/{x}/{y}{r}.png?key={key}",
        dark="https://api.maptiler.com/maps/dataviz-dark/{z}/{x}/{y}{r}.png?key={key}",
        attribution='&copy; <a href="https://www.maptiler.com/copyright/">MapTiler</a> &copy; <a href="https://www.openstreetmap.org/copyright">OSM</a>',
        max_zoom=20,
        signup_url="https://cloud.maptiler.com/account/keys/",
        notes="Light/dark pair closest to the old CARTO look. Free tier, then paid.",
    ),
    "stadia": Provider(
        id="stadia",
        label="Stadia Maps",
        light="https://tiles.stadiamaps.com/tiles/alidade_smooth/{z}/{x}/{y}{r}.png?api_key={key}",
        dark="https://tiles.stadiamaps.com/tiles/alidade_smooth_dark/{z}/{x}/{y}{r}.png?api_key={key}",
        attribution='&copy; <a href="https://stadiamaps.com/">Stadia Maps</a> &copy; <a href="https://www.openstreetmap.org/copyright">OSM</a>',
        max_zoom=20,
        signup_url="https://client.stadiamaps.com/",
        notes="Alidade Smooth / Smooth Dark. Free for non-commercial use; paid tiers above that.",
    ),
    "mapbox": Provider(
        id="mapbox",
        label="Mapbox",
        light="https://api.mapbox.com/styles/v1/mapbox/light-v11/tiles/{z}/{x}/{y}{r}?access_token={key}",
        dark="https://api.mapbox.com/styles/v1/mapbox/dark-v11/tiles/{z}/{x}/{y}{r}?access_token={key}",
        attribution='&copy; <a href="https://www.mapbox.com/about/maps/">Mapbox</a> &copy; <a href="https://www.openstreetmap.org/copyright">OSM</a>',
        max_zoom=22,
        signup_url="https://account.mapbox.com/access-tokens/",
        notes="Use a public (pk.) access token. Free monthly tile allowance, then paid.",
    ),
    # Google is special-cased in `tile_url`: its tiles need a session token
    # minted server-side, so the template carries `{session}` as well.
    "google": Provider(
        id="google",
        label="Google Maps",
        light="https://tile.googleapis.com/v1/2dtiles/{z}/{x}/{y}?session={session}&key={key}",
        dark="https://tile.googleapis.com/v1/2dtiles/{z}/{x}/{y}?session={session}&key={key}",
        attribution="Map data &copy; Google",
        max_zoom=22,
        retina="",
        signup_url="https://console.cloud.google.com/apis/library/tile.googleapis.com",
        notes=(
            "Needs the Map Tiles API enabled on a Google Cloud project with "
            "billing. 100,000 free tiles/month. Light and dark use Google's "
            "'roadmap' with the standard and dark map types."
        ),
    ),
    # Escape hatch: any XYZ raster service. `{key}` is substituted if present.
    "custom": Provider(
        id="custom",
        label="Custom XYZ URL",
        light="",
        dark="",
        attribution="",
        signup_url="",
        # Keyless by default — the notes promise `{key}` is optional, and the
        # headline use case is a self-hosted server that has no key at all — but
        # still proxied, so an internal URL stays reachable and a key, when one
        # is given, stays server-side.
        needs_key=False,
        notes=(
            "Supply your own {z}/{x}/{y} template — a self-hosted tile server, "
            "or a provider not listed here. Use {key} where the credential goes."
        ),
    ),
}

#: Provider used when an app has not configured one.
DEFAULT_PROVIDER = "osm"


def list_providers() -> list[dict]:
    """Catalogue for the settings UI. Never includes any app's key."""
    return [
        {
            "id": p.id,
            "label": p.label,
            "needs_key": p.needs_key,
            "signup_url": p.signup_url,
            "notes": p.notes,
            "max_zoom": p.max_zoom,
            "supports_dark": p.light != p.dark,
        }
        for p in _PROVIDERS.values()
    ]


def get_provider(provider_id: str | None) -> Provider:
    return _PROVIDERS.get(provider_id or DEFAULT_PROVIDER, _PROVIDERS[DEFAULT_PROVIDER])


@dataclass
class _GoogleSession:
    token: str
    minted_at: float = field(default_factory=time.time)

    @property
    def expired(self) -> bool:
        return time.time() - self.minted_at > _GOOGLE_SESSION_TTL


#: (app_id, variant) -> session. In-memory: a restart just re-mints, and the
#: token is cheap and not billable on its own.
_google_sessions: dict[tuple[str, str], _GoogleSession] = {}


async def _google_session_token(app_id: str, key: str, variant: str) -> str:
    """Mint (or reuse) a Google Map Tiles session token.

    Google will not serve a tile without one, and the call must happen
    server-side because it carries the key.
    """
    cache_key = (app_id, variant)
    cached = _google_sessions.get(cache_key)
    if cached and not cached.expired:
        return cached.token

    body = {
        "mapType": "roadmap",
        "language": "en-US",
        "region": "US",
        # Google's only built-in dark treatment for raster roadmap tiles.
        "mapStyle": "dark" if variant == "dark" else "standard",
    }
    async with httpx.AsyncClient(timeout=_TILE_TIMEOUT) as client:
        resp = await client.post(
            "https://tile.googleapis.com/v1/createSession",
            params={"key": key},
            json=body,
        )
    if resp.status_code != 200:
        raise MapTileError(
            f"Google rejected the session request ({resp.status_code}). "
            "Check that the Map Tiles API is enabled and the key is unrestricted "
            "for server use."
        )
    token = (resp.json() or {}).get("session")
    if not token:
        raise MapTileError("Google returned no session token.")
    _google_sessions[cache_key] = _GoogleSession(token=token)
    return token


class MapTileError(Exception):
    """Upstream provider could not serve a tile."""


def _apply_subdomain(template: str, provider: Provider, x: int, y: int) -> str:
    if "{s}" not in template:
        return template
    if not provider.subdomains:
        return template.replace("{s}", "a")
    # Same rule Leaflet uses, so a given tile always resolves to the same host
    # and stays cacheable.
    return template.replace("{s}", provider.subdomains[abs(x + y) % len(provider.subdomains)])


async def tile_url(
    *,
    app_id: str,
    provider: Provider,
    key: str,
    config: dict,
    variant: str,
    z: int,
    x: int,
    y: int,
    retina: bool,
) -> str:
    """Resolve one upstream tile URL for the given app configuration."""
    if provider.id == "custom":
        template = (config.get("dark_url") if variant == "dark" else config.get("light_url")) or ""
        template = template or config.get("light_url") or ""
        if not template:
            raise MapTileError("No custom tile URL is configured for this app.")
    else:
        template = provider.dark if variant == "dark" else provider.light

    if provider.id == "google":
        template = template.replace("{session}", await _google_session_token(app_id, key, variant))

    template = _apply_subdomain(template, provider, x, y)
    return (
        template
        .replace("{z}", str(z))
        .replace("{x}", str(x))
        .replace("{y}", str(y))
        .replace("{r}", provider.retina if retina else "")
        .replace("{key}", key)
    )


async def fetch_tile(url: str) -> tuple[bytes, str]:
    """Fetch one tile, returning (body, content_type)."""
    try:
        async with httpx.AsyncClient(timeout=_TILE_TIMEOUT, follow_redirects=True) as client:
            resp = await client.get(url, headers={"User-Agent": "Pike-KBase/1.0 (+https://pikeelectric.com)"})
    except httpx.HTTPError as exc:
        raise MapTileError(f"Tile request failed: {exc}") from exc

    if resp.status_code in (401, 403):
        raise MapTileError("The basemap provider rejected the key (401/403). Check the key in App Settings.")
    if resp.status_code == 404:
        raise MapTileError("No tile at this coordinate.")
    if resp.status_code != 200:
        raise MapTileError(f"Basemap provider returned {resp.status_code}.")

    return resp.content, resp.headers.get("content-type", "image/png")


async def verify_key(provider: Provider, key: str, config: dict) -> None:
    """Fetch one known-good tile so the settings card can report a bad key at
    save time rather than leaving the user to discover it on a blank map."""
    url = await tile_url(
        app_id="__verify__", provider=provider, key=key, config=config,
        variant="light", z=1, x=1, y=1, retina=False,
    )
    body, _ = await fetch_tile(url)
    if not body:
        raise MapTileError("The provider returned an empty tile.")
