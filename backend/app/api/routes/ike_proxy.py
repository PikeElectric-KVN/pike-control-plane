"""ikeGPS proxy routes — bridges the PoleMeasure section to ikeGPS Office.

The section runs in a null-origin sandboxed iframe that cannot call external
APIs directly (CORS blocks null origin). It uses Pike.fetch() which the parent
frame relays here — authenticated with the logged-in user's k-base session.

ikeGPS sessions are kept in memory per user; they expire with the ikeGPS token
(~24 h) or when the user disconnects. A server restart requires reconnecting.
"""
from __future__ import annotations

import base64
import json
import logging
import time
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.models.user import User
from app.services.ike_collections import convert as ike_convert

router = APIRouter(prefix="/ike", tags=["ike"])
log = logging.getLogger("ike_proxy")

PROD_BASE = "https://office.ikegps.com/v1"
STAGING_BASE = "https://staging.office.ikegps.net/v1"

# In-memory session store: user_id -> {access_token, department_id, base_url, email, name, connected_at}
_sessions: dict[str, dict] = {}

# --------------------------------------------------------------------------
# JWT utilities
# --------------------------------------------------------------------------

def _decode_payload(token: str) -> dict:
    try:
        part = token.split(".")[1]
        part += "=" * (-len(part) % 4)
        return json.loads(base64.urlsafe_b64decode(part))
    except Exception:
        return {}


def _seconds_until_expiry(token: str) -> int | None:
    exp = _decode_payload(token).get("exp")
    if not exp:
        return None
    return int(exp - time.time())


#: The only two hosts this relay will talk to, by the names a caller may use.
#: `base_url` names an install; it is not a URL to fetch. It arrives in the
#: request body of whoever is connecting, and every probe `connect` makes sends
#: `Authorization: Bearer <token>` to whatever it holds — so accepting it as
#: written is server-side request forgery with the user's ikeGPS credential
#: attached, and the reply comes back to them (`/ike/projects` returns the
#: parsed body; a non-200 is quoted 200 characters into the error). An on-prem
#: install, should one ever need supporting, belongs in configuration an admin
#: sets, not here.
_KNOWN_BASES = {
    "prod": PROD_BASE,
    "production": PROD_BASE,
    PROD_BASE: PROD_BASE,
    "staging": STAGING_BASE,
    STAGING_BASE: STAGING_BASE,
}


def _base_url_for_token(token: str) -> str:
    aud = _decode_payload(token).get("aud") or []
    if isinstance(aud, str):
        aud = [aud]
    for entry in aud:
        if "staging" in str(entry):
            return STAGING_BASE
    return PROD_BASE


# --------------------------------------------------------------------------
# ikeGPS HTTP helpers
# --------------------------------------------------------------------------

def _ike_headers(token: str, dept_id: str | None) -> dict:
    h = {
        "Authorization": f"Bearer {token}",
        "x-ike-requester": "ikeRequester",
        "Accept": "application/json",
    }
    if dept_id:
        h["x-ike-department-id"] = dept_id
    return h


async def _ike_get(token: str, base_url: str, dept_id: str | None,
                   path: str, **params: Any) -> Any:
    url = f"{base_url.rstrip('/')}/{path.lstrip('/')}"
    p = {k: v for k, v in params.items() if v is not None}
    async with httpx.AsyncClient(timeout=30, verify=True) as client:
        try:
            resp = await client.get(url, headers=_ike_headers(token, dept_id), params=p)
        except httpx.RequestError as exc:
            raise HTTPException(status_code=502, detail=f"Could not reach ikeGPS: {exc}")
    if resp.status_code in (401, 403):
        raise HTTPException(status_code=401,
                            detail="ikeGPS rejected the token — re-copy a fresh one.")
    if resp.status_code == 422:
        body = resp.text[:300].lower()
        if "token" in body:
            raise HTTPException(status_code=401,
                                detail="ikeGPS rejected the token (invalid/expired).")
    if not resp.is_success:
        raise HTTPException(status_code=502,
                            detail=f"ikeGPS returned {resp.status_code}: {resp.text[:200]}")
    try:
        return resp.json()
    except Exception:
        return resp.text


def _items(payload: Any) -> list[dict]:
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if isinstance(payload, dict):
        for key in ("results", "items", "jobs", "collections", "data"):
            v = payload.get(key)
            if isinstance(v, list):
                return [x for x in v if isinstance(x, dict)]
    return []


async def _whoami(token: str, base_url: str, dept_id: str | None) -> dict | None:
    for path in ("me.json", "user.json", "user/current.json"):
        try:
            data = await _ike_get(token, base_url, dept_id, path)
        except HTTPException:
            continue
        if isinstance(data, dict) and (data.get("email") or data.get("id")):
            return data
        if isinstance(data, list) and data and isinstance(data[0], dict):
            if data[0].get("email") or data[0].get("id"):
                return data[0]
    return None


# --------------------------------------------------------------------------
# Session helpers
# --------------------------------------------------------------------------

def _get_session(user_id: str) -> dict | None:
    sess = _sessions.get(user_id)
    if not sess:
        return None
    left = _seconds_until_expiry(sess["access_token"])
    if left is not None and left <= 0:
        _sessions.pop(user_id, None)
        return None
    return sess


def _require_session(user_id: str) -> dict:
    sess = _get_session(user_id)
    if not sess:
        raise HTTPException(
            status_code=401,
            detail="Not connected to ikeGPS — open PoleMeasure, paste your access token, and click Connect.")
    return sess


# --------------------------------------------------------------------------
# Routes
# --------------------------------------------------------------------------

class ConnectBody(BaseModel):
    access_token: str
    department_id: str | None = None
    base_url: str | None = None

    @field_validator("base_url")
    @classmethod
    def _known_install(cls, value: str | None) -> str | None:
        """Resolve `base_url` to one of the two installs, or refuse the request.

        Rejected here rather than in the handler so an unknown host can never
        reach the session dict: `_ike_get` fetches whatever is stored, and the
        session outlives the request that created it.
        """
        if value is None:
            return None
        resolved = _KNOWN_BASES.get(value.strip().rstrip("/").lower())
        if resolved is None:
            raise ValueError(
                "base_url must name a known ikeGPS install: "
                f"'prod' ({PROD_BASE}) or 'staging' ({STAGING_BASE})"
            )
        return resolved


@router.post("/connect")
async def connect(
    body: ConnectBody,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    token = body.access_token.strip().removeprefix("Bearer ").strip()
    if not token:
        raise HTTPException(status_code=400, detail="access_token is required.")

    left = _seconds_until_expiry(token)
    if left is not None and left <= 0:
        raise HTTPException(status_code=400,
                            detail="That token has already expired — copy a fresh one.")

    base = body.base_url or _base_url_for_token(token)
    dept_id = body.department_id

    me = await _whoami(token, base, dept_id)
    if me is None:
        try:
            depts_raw = await _ike_get(token, base, dept_id, "department.json")
            depts = _items(depts_raw)
            if not dept_id and len(depts) == 1:
                dept_id = depts[0].get("id")
            log.info("ike connect: validated via department.json for user=%s", user.id)
        except HTTPException:
            raise HTTPException(
                status_code=401,
                detail="ikeGPS rejected the token — check that it is the access_token field (not id_token).")
    else:
        dept = (me.get("settings") or {}).get("department") or {}
        if not dept_id:
            dept_id = dept.get("id")

    _sessions[user.id] = {
        "access_token": token,
        "department_id": dept_id,
        "base_url": base,
        "email": (me or {}).get("email"),
        "name": " ".join(x for x in [
            (me or {}).get("firstName"), (me or {}).get("lastName")
        ] if x),
        "connected_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }

    return {
        "connected": True,
        "base_url": base,
        "department_id": dept_id,
        "email": (me or {}).get("email"),
        "name": _sessions[user.id]["name"],
        "expires_in_seconds": left,
    }


@router.get("/status")
async def status(user: User = Depends(get_current_user)):
    sess = _get_session(user.id)
    if not sess:
        return {"connected": False}
    token = sess["access_token"]
    left = _seconds_until_expiry(token)
    return {
        "connected": True,
        "expired": left is not None and left <= 0,
        "expires_in_seconds": left,
        "email": sess.get("email"),
        "name": sess.get("name"),
        "department_id": sess.get("department_id"),
        "base_url": sess.get("base_url"),
        "connected_at": sess.get("connected_at"),
    }


@router.post("/disconnect")
async def disconnect(user: User = Depends(get_current_user)):
    _sessions.pop(user.id, None)
    return {"connected": False}


@router.get("/projects")
async def list_projects(user: User = Depends(get_current_user)):
    sess = _require_session(user.id)
    token, base, dept = sess["access_token"], sess["base_url"], sess.get("department_id")

    payload = await _ike_get(token, base, dept, "job.json")
    items = _items(payload)
    if not items:
        return {"n": 0, "projects": []}

    projects = [{
        "id": it.get("id") or it.get("jobId") or it.get("_id"),
        "name": it.get("name") or it.get("jobName") or it.get("title") or it.get("id"),
        "status": it.get("status") or it.get("state") or "",
        "created_at": it.get("createdAt") or it.get("created") or "",
        "updated_at": it.get("updatedAt") or it.get("updated") or "",
        "n_collections": it.get("collectionCount") or it.get("count") or "",
    } for it in items]
    projects = [p for p in projects if p["id"]]
    projects.sort(key=lambda p: p["updated_at"] or "", reverse=True)
    return {"n": len(projects), "projects": projects}


@router.post("/projects/{job_id}/load")
async def load_from_collections(
    job_id: str,
    job_name: str = Query(default=""),
    user: User = Depends(get_current_user),
):
    sess = _require_session(user.id)
    token, base, dept = sess["access_token"], sess["base_url"], sess.get("department_id")

    payload = await _ike_get(token, base, dept, "collection.json", jobId=job_id)
    items = _items(payload)
    if not items:
        raise HTTPException(status_code=404,
                            detail=f"Project {job_id} returned no collections.")

    result = ike_convert(items, job_name=job_name or f"IKE job {job_id}")
    result["source"] = {"ike_job_id": job_id, "endpoint": "collection.json",
                        "n_collections": len(items)}
    log.info("ike load: user=%s job=%s collections=%d poles=%d",
             user.id, job_id, len(items), result["n_poles"])
    return result
