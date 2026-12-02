"""HTTP client for the upstream environment's peer API (`/api/v1/peer/*`).

The TARGET side of a promotion pulls from the source with the read-only key
the source issued it. Defensive by default:

* https only (``PEER_ALLOW_INSECURE_URLS`` for local loopback / tests);
* redirects are not followed — a 30x elsewhere would carry the key with it;
* every call has a timeout, and bundle downloads stream with a size cap and a
  sha256 check against what the source recorded at request time.

`_make_transport()` is the test seam: the suite patches it to an
`httpx.ASGITransport` so one process plays both environments.
"""
from __future__ import annotations

import hashlib
from typing import Any
from urllib.parse import urlparse

import httpx

from app.core.config import settings
from app.core.errors import PikeException

API_PREFIX = "/api/v1"


class PeerError(PikeException):
    """The upstream refused, failed, or could not be reached. 502: the fault
    is between the environments, not in this request."""

    def __init__(self, code: str, message: str, status_code: int = 502, upstream_status: int | None = None):
        super().__init__(code=code, message=message, status_code=status_code)
        self.upstream_status = upstream_status


def _make_transport() -> httpx.AsyncBaseTransport | None:
    """Patched in tests. None = a real network transport."""
    return None


def validate_base_url(url: str) -> str:
    url = (url or "").strip().rstrip("/")
    if url.endswith(API_PREFIX):
        url = url[: -len(API_PREFIX)]
    parsed = urlparse(url)
    if parsed.scheme not in ("https", "http") or not parsed.netloc:
        raise PikeException(code="PEER_BAD_URL", message="Enter the upstream backend's full URL, e.g. https://pike-dev.example.com.", status_code=422)
    if parsed.scheme != "https" and not settings.PEER_ALLOW_INSECURE_URLS:
        raise PikeException(code="PEER_INSECURE_URL", message="The upstream URL must use https.", status_code=422)
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise PikeException(code="PEER_BAD_URL", message="The upstream URL must not carry credentials, a query or a fragment.", status_code=422)
    return url


class PeerClient:
    def __init__(self, base_url: str, key: str, *, local_env: str) -> None:
        self.base_url = validate_base_url(base_url)
        self._headers = {
            "Authorization": f"Bearer {key}",
            "X-Pike-Environment": local_env,
            "Accept": "application/json",
        }

    def _client(self) -> httpx.AsyncClient:
        kw: dict[str, Any] = {
            "base_url": self.base_url + API_PREFIX,
            "headers": self._headers,
            "timeout": httpx.Timeout(settings.PEER_HTTP_TIMEOUT_SECONDS, connect=15),
            "follow_redirects": False,
        }
        transport = _make_transport()
        if transport is not None:
            kw["transport"] = transport
        return httpx.AsyncClient(**kw)

    @staticmethod
    def _raise_for(resp: httpx.Response) -> None:
        if resp.status_code < 300:
            return
        try:
            body = resp.json()
            err = body.get("error") if isinstance(body, dict) else None
            message = (err or {}).get("message") or (body.get("detail") if isinstance(body, dict) else None)
            code = (err or {}).get("code")
        except Exception:  # noqa: BLE001
            message, code = None, None
        if resp.status_code == 401:
            raise PeerError("PEER_UNAUTHORIZED", "The upstream rejected the key — it may have been rotated or revoked.", upstream_status=401)
        if resp.status_code == 403:
            raise PeerError("PEER_FORBIDDEN", message or "The upstream refused this environment.", upstream_status=403)
        if 300 <= resp.status_code < 400:
            raise PeerError("PEER_REDIRECT", "The upstream answered with a redirect; check the URL (it must be the backend's, over https).", upstream_status=resp.status_code)
        if resp.status_code in (404, 409):
            raise PeerError(code or ("PEER_NOT_FOUND" if resp.status_code == 404 else "PEER_CONFLICT"),
                            message or "The upstream refused the request.",
                            status_code=resp.status_code, upstream_status=resp.status_code)
        raise PeerError("PEER_ERROR", f"The upstream returned {resp.status_code}" + (f": {message}" if message else "."),
                        upstream_status=resp.status_code)

    async def _json(self, method: str, path: str, **kw) -> Any:
        try:
            async with self._client() as c:
                resp = await c.request(method, path, **kw)
        except httpx.HTTPError as exc:
            raise PeerError("PEER_UNREACHABLE", f"Could not reach the upstream: {type(exc).__name__}.") from exc
        self._raise_for(resp)
        return self._decode(resp)

    @staticmethod
    def _decode(resp: httpx.Response) -> Any:
        """The body as JSON — or a clear error when the URL is not the API.

        The usual cause is the FRONTEND's URL: its web server answers every
        path, `/api/...` included, with the app's HTML page."""
        ctype = resp.headers.get("content-type", "")
        try:
            if "json" not in ctype:
                raise ValueError(ctype)
            return resp.json()
        except ValueError:
            raise PeerError(
                "PEER_NOT_API",
                "The upstream URL answered with a web page, not the Pike API. Use the "
                "upstream's BACKEND URL (the one ending in '-backend…'), not its frontend.",
            )

    async def meta(self) -> dict:
        return await self._json("GET", "/peer/meta")

    async def list_requests(self, status: str | None = "pending") -> list[dict]:
        return await self._json("GET", "/peer/requests", params={"status": status} if status else None)

    async def get_request(self, request_id: str) -> dict:
        return await self._json("GET", f"/peer/requests/{request_id}")

    async def claim(self, request_id: str, decided_by: str | None) -> dict:
        return await self._json("POST", f"/peer/requests/{request_id}/claim", json={"decided_by": decided_by})

    async def report(self, request_id: str, payload: dict) -> dict:
        return await self._json("POST", f"/peer/requests/{request_id}/outcome", json=payload)

    async def download(self, request_id: str, kind: str, *, expected_sha256: str, max_bytes: int) -> bytes:
        """Stream one frozen bundle, refusing anything over `max_bytes` or
        whose sha256 differs from what the source recorded."""
        digest = hashlib.sha256()
        chunks: list[bytes] = []
        size = 0
        try:
            async with self._client() as c:
                async with c.stream("GET", f"/peer/requests/{request_id}/bundles/{kind}") as resp:
                    if resp.status_code >= 300:
                        await resp.aread()
                        self._raise_for(resp)
                    async for chunk in resp.aiter_bytes():
                        size += len(chunk)
                        if size > max_bytes:
                            raise PeerError("PEER_BUNDLE_TOO_LARGE", f"The {kind} bundle is over the {max_bytes // (1024 * 1024)} MB limit.")
                        digest.update(chunk)
                        chunks.append(chunk)
        except httpx.HTTPError as exc:
            raise PeerError("PEER_UNREACHABLE", f"Downloading the {kind} bundle failed: {type(exc).__name__}.") from exc
        if digest.hexdigest() != expected_sha256:
            raise PeerError("PEER_BUNDLE_TAMPERED", f"The {kind} bundle does not match the checksum recorded when it was requested.")
        return b"".join(chunks)
