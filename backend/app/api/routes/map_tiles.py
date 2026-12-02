"""Basemap tile proxy + per-app provider configuration.

Two halves:

  * `/apps/{app_id}/map-tiles/...` — read and write the app's basemap provider
    and key (app-config access), and resolve the URL templates a renderer
    should use.
  * `/map-tiles/{z}/{x}/{y}` — the tile itself. Leaflet loads tiles as plain
    `<img src>`, which cannot carry an `Authorization` header, so this route
    authenticates with a short-lived signed token minted by the config call
    and carried in the query string.

The provider key never reaches a client; see `app/services/map_tile_service`.
"""
from __future__ import annotations

from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db, require_app_config_access, require_app_member
from app.auth.jwt import create_access_token, verify_token
from app.core.errors import ForbiddenError, UnauthorizedError
from app.core.logger import get_logger
from app.models.app_integration import MAPS
from app.models.app_membership import AppMembership
from app.models.user import User
from app.services import map_tile_service as tiles
from app.services.integration_service import IntegrationService
from app.services.permission_service import PermissionService

router = APIRouter(tags=["map-tiles"])
logger = get_logger(__name__)

#: Lifetime of a tile token. Long enough that a user panning a map for an
#: afternoon never sees tiles blink out, short enough that a leaked URL from a
#: browser history is not a lasting grant.
_TILE_TOKEN_TTL = timedelta(hours=12)
_TILE_SCOPE = "map_tiles"

#: Tiles are immutable for practical purposes. Caching in the browser is what
#: keeps a pan from stampeding the proxy; `private` because the URL is
#: user-scoped and must not land in a shared cache.
_TILE_CACHE_CONTROL = "private, max-age=86400"


class BasemapConfig(BaseModel):
    """What a renderer needs to draw tiles. Contains no credential."""
    provider: str
    label: str
    configured: bool
    light_url: str
    dark_url: str
    attribution: str
    max_zoom: int
    #: Hosts for `{s}` in the URL, as one string ("abcd"), when the renderer is
    #: fetching tiles itself. Empty for proxied (keyed) providers, which resolve
    #: `{s}` server-side.
    subdomains: str = ""


class BasemapSettings(BaseModel):
    """The saved provider choice, for the settings card. Never the key."""
    provider: str
    configured: bool
    has_key: bool
    light_url: str | None = None
    dark_url: str | None = None


class BasemapUpdate(BaseModel):
    provider: str
    #: Omitted on a re-save that keeps the existing key.
    key: str | None = None
    #: Only for provider 'custom'.
    light_url: str | None = None
    dark_url: str | None = None
    #: Fetch one tile before saving, so a bad key fails here and not on a map.
    verify: bool = True


def _mint_tile_token(user_id: str, app_id: str) -> str:
    return create_access_token(
        {"sub": user_id, "app_id": app_id, "scope": _TILE_SCOPE},
        expires_delta=_TILE_TOKEN_TTL,
    )


def _read_tile_token(token: str) -> str:
    """Return the app_id a tile token authorises, or raise."""
    try:
        payload = verify_token(token)
    except UnauthorizedError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    if payload.get("scope") != _TILE_SCOPE:
        # An ordinary login token must not double as a tile grant.
        raise HTTPException(status_code=401, detail="Not a tile token")
    app_id = payload.get("app_id")
    if not app_id:
        raise HTTPException(status_code=401, detail="Tile token carries no app")
    return app_id


async def _load(db: AsyncSession, app_id: str) -> tuple[tiles.Provider, str, dict]:
    """Resolve (provider, key, config) for an app, falling back to the keyless
    default when nothing is configured."""
    svc = IntegrationService(db)
    row = await svc.get_integration(app_id, MAPS)
    if not row:
        return tiles.get_provider(None), "", {}
    config = row.metadata or {}
    return tiles.get_provider(config.get("provider")), row.key, config


@router.get("/map-tiles/providers", tags=["map-tiles"])
async def list_providers(_user: Annotated[User, Depends(get_current_user)]):
    """Catalogue for the settings card. No app scope — it is static."""
    return {"providers": tiles.list_providers(), "default": tiles.DEFAULT_PROVIDER}


@router.get("/apps/{app_id}/map-tiles/config", response_model=BasemapConfig, tags=["map-tiles"])
async def get_basemap_config(
    app_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _member: Annotated[AppMembership, Depends(require_app_member)],
):
    """URL templates for this app's basemap, with a fresh tile token baked in.

    Any app member may call this — viewing a page means drawing its maps.
    """
    provider, key, config = await _load(db, app_id)
    configured = bool(key) or not provider.needs_key

    if provider.proxied:
        # Proxied provider: the whole point of the relay is that the key never
        # leaves the server, so the renderer gets a proxy URL with a token.
        # Branches on `proxied`, not `needs_key` — `custom` has no required key
        # but must still be relayed, since its headline use case is an internal
        # tile server the backend can reach and the browser cannot.
        token = _mint_tile_token(current_user.id, app_id)
        base = f"/api/v1/map-tiles/{{z}}/{{x}}/{{y}}?t={token}"
        light_url, dark_url = f"{base}&v=light", f"{base}&v=dark"
    else:
        # Keyless provider (only OpenStreetMap today): there is no credential to
        # protect, and proxying is actively harmful — every tile for every user
        # would leave from one server IP, which OSM's tile policy rate-limits and
        # blocks. Hand the browser the provider URL and let each user fetch their
        # own tiles, which is what the policy asks for. `{r}` is resolved here
        # because Leaflet has no retina placeholder of its own; `{s}` stays for
        # Leaflet to expand from `subdomains`.
        light_url = provider.light.replace("{r}", "")
        dark_url = provider.dark.replace("{r}", "")

    return BasemapConfig(
        provider=provider.id,
        label=provider.label,
        configured=configured,
        light_url=light_url,
        dark_url=dark_url,
        attribution=config.get("attribution") or provider.attribution,
        max_zoom=provider.max_zoom,
        subdomains="".join(provider.subdomains),
    )


@router.get("/apps/{app_id}/map-tiles/settings", response_model=BasemapSettings, tags=["map-tiles"])
async def get_basemap_settings(
    app_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    _user: Annotated[User, Depends(get_current_user)],
    _member: Annotated[AppMembership, Depends(require_app_config_access)],
):
    svc = IntegrationService(db)
    row = await svc.get_integration(app_id, MAPS)
    if not row:
        return BasemapSettings(provider=tiles.DEFAULT_PROVIDER, configured=False, has_key=False)
    config = row.metadata or {}
    return BasemapSettings(
        provider=config.get("provider") or tiles.DEFAULT_PROVIDER,
        configured=True,
        has_key=bool(row.key),
        light_url=config.get("light_url"),
        dark_url=config.get("dark_url"),
    )


async def _require_maps_admin(db: AsyncSession, user_id: str, app_id: str) -> None:
    """Both basemap writes land in the same `app_integrations` row, type `maps`,
    that `PUT /apps/{id}/integrations/{type}` writes — and that route calls
    `is_app_admin` first. These must agree, or the weaker door is the real one.

    `require_app_config_access` is not a substitute: it is a *surface* check
    that rejects only portal-only members, so a Viewer passed it and could
    rewrite the basemap, replace or delete the provider key, and point the
    server's tile fetcher at a URL of their choosing.
    """
    if not await PermissionService(db).is_app_admin(user_id, app_id):
        raise ForbiddenError("Only app admins can change the basemap settings")


@router.put("/apps/{app_id}/map-tiles/settings", response_model=BasemapSettings, tags=["map-tiles"])
async def update_basemap_settings(
    app_id: str,
    body: BasemapUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _member: Annotated[AppMembership, Depends(require_app_config_access)],
):
    await _require_maps_admin(db, current_user.id, app_id)
    provider = tiles.get_provider(body.provider)
    if provider.id != body.provider:
        raise HTTPException(status_code=400, detail=f"Unknown basemap provider: {body.provider}")

    svc = IntegrationService(db)
    existing = await svc.get_integration(app_id, MAPS)

    # A blank key on re-save means "keep the one you have" — the UI never shows
    # the stored value, so it cannot send it back.
    key = (body.key or "").strip() or (existing.key if existing else "")
    if provider.needs_key and not key:
        raise HTTPException(status_code=400, detail=f"{provider.label} requires an API key")
    if provider.id == "custom" and not (body.light_url or "").strip():
        raise HTTPException(status_code=400, detail="A custom provider needs at least a light tile URL")

    config = {
        "provider": provider.id,
        "light_url": (body.light_url or "").strip() or None,
        "dark_url": (body.dark_url or "").strip() or None,
    }

    if body.verify:
        try:
            await tiles.verify_key(provider, key, config)
        except tiles.MapTileError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # `upsert` rejects an empty value, and the keyless providers genuinely have
    # none — store a placeholder so the provider choice itself still persists.
    await svc.upsert(app_id, MAPS, key or "-", config, current_user.id)
    return BasemapSettings(
        provider=provider.id,
        configured=True,
        has_key=bool(key),
        light_url=config["light_url"],
        dark_url=config["dark_url"],
    )


@router.delete("/apps/{app_id}/map-tiles/settings", status_code=204, tags=["map-tiles"])
async def clear_basemap_settings(
    app_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _member: Annotated[AppMembership, Depends(require_app_config_access)],
):
    """Revert to the keyless default. The key is deleted, not just unlinked."""
    await _require_maps_admin(db, current_user.id, app_id)
    await IntegrationService(db).delete(app_id, MAPS)


@router.get("/map-tiles/{z}/{x}/{y}", tags=["map-tiles"])
async def get_tile(
    z: int,
    x: int,
    y: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    t: Annotated[str, Query(description="Signed tile token from the config endpoint")],
    v: Annotated[str, Query(pattern="^(light|dark)$")] = "light",
    r: Annotated[bool, Query(description="Request retina (@2x) tiles")] = False,
):
    """Proxy one basemap tile.

    Deliberately NOT behind `get_current_user`: an `<img>` cannot send a bearer
    header. The signed `t` token carries the same authority, scoped to one app
    and expiring in hours.
    """
    app_id = _read_tile_token(t)
    provider, key, config = await _load(db, app_id)

    if provider.needs_key and not key:
        raise HTTPException(
            status_code=503,
            detail="No basemap key configured for this app (App Settings → Basemap).",
        )

    try:
        url = await tiles.tile_url(
            app_id=app_id, provider=provider, key=key, config=config,
            variant=v, z=z, x=x, y=y, retina=r,
        )
        body, content_type = await tiles.fetch_tile(url)
    except tiles.MapTileError as exc:
        # 502, not 500: the failure is upstream, and the distinction matters
        # when a map goes blank and someone reads the logs.
        logger.warning("map tile failed", app_id=app_id, provider=provider.id, error=str(exc))
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return Response(content=body, media_type=content_type, headers={"Cache-Control": _TILE_CACHE_CONTROL})
