"""REST API action — structured HTTP request with auth, query params, and response mapping."""
from __future__ import annotations

import json
import re

import httpx

from app.core.logger import get_logger

logger = get_logger(__name__)


from app.workflow.template import render as _render  # noqa: E402,F401


def _render_dict(d: dict, record: dict, context: dict) -> dict:
    return {k: _render(str(v), record, context) for k, v in d.items()}


async def rest_api_action(action_config: dict, record: dict, context: dict, db) -> dict:
    """Make a structured REST API call.

    action_config:
      url            – endpoint URL ({{token}} supported)
      method         – GET | POST | PUT | PATCH | DELETE (default GET)
      auth_type      – none | bearer | api_key | basic (default none)
      auth_value     – token / API key / password ({{secret:name}} supported)
      auth_username  – username for basic auth
      auth_header    – header name for api_key auth (default X-Api-Key)
      query_params   – JSON object of query string params ({{token}} in values)
      headers        – JSON object of extra headers ({{token}} in values)
      body           – JSON string template for request body (POST/PUT/PATCH)
      response_key   – context key to store parsed response (default rest_response)
      extract        – JSON object mapping context_key → jsonpath-style dotted key
                       e.g. {"order_id": "data.id", "status": "status"}
    """
    url = _render(action_config.get("url", ""), record, context).strip()
    if not url:
        raise ValueError("REST API: URL is required")

    method = (action_config.get("method") or "GET").upper()
    auth_type = (action_config.get("auth_type") or "none").lower()
    auth_value = _render(action_config.get("auth_value", ""), record, context).strip()
    auth_username = _render(action_config.get("auth_username", ""), record, context).strip()
    auth_header_name = (action_config.get("auth_header") or "X-Api-Key").strip()
    response_key = (action_config.get("response_key") or "rest_response").strip()

    # Build headers
    headers: dict[str, str] = {"Content-Type": "application/json", "Accept": "application/json"}

    # Auth headers
    if auth_type == "bearer" and auth_value:
        headers["Authorization"] = f"Bearer {auth_value}"
    elif auth_type == "api_key" and auth_value:
        headers[auth_header_name] = auth_value
    elif auth_type == "basic" and auth_value:
        import base64 as _b64
        creds = _b64.b64encode(f"{auth_username}:{auth_value}".encode()).decode()
        headers["Authorization"] = f"Basic {creds}"

    # Extra headers from config
    headers_raw = action_config.get("headers", "")
    if headers_raw:
        try:
            extra = json.loads(headers_raw) if isinstance(headers_raw, str) else headers_raw
            if isinstance(extra, dict):
                headers.update(_render_dict(extra, record, context))
        except Exception:
            pass

    # Query params
    params: dict[str, str] = {}
    qp_raw = action_config.get("query_params", "")
    if qp_raw:
        try:
            qp = json.loads(qp_raw) if isinstance(qp_raw, str) else qp_raw
            if isinstance(qp, dict):
                params = _render_dict(qp, record, context)
        except Exception:
            pass

    # Request body
    payload = None
    if method not in ("GET", "DELETE"):
        body_template = action_config.get("body", "")
        if body_template:
            rendered = _render(body_template, record, context)
            try:
                payload = json.loads(rendered)
            except Exception:
                payload = {"data": rendered}
        else:
            payload = record

    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.request(
            method=method,
            url=url,
            headers=headers,
            params=params or None,
            json=payload,
        )

    status_code = response.status_code
    snippet = response.text[:500]

    if status_code >= 400:
        raise RuntimeError(f"REST API {method} {url} returned HTTP {status_code}: {snippet}")

    # Parse response
    try:
        resp_body = response.json()
    except Exception:
        resp_body = response.text

    context[response_key] = resp_body
    context["rest_status_code"] = status_code

    # Optional field extraction: {"my_id": "data.id", "my_status": "status"}
    extract = action_config.get("extract", {})
    if extract and isinstance(resp_body, dict):
        if isinstance(extract, str):
            try:
                extract = json.loads(extract)
            except Exception:
                extract = {}
        for ctx_key, dotted_path in (extract or {}).items():
            val = resp_body
            for part in str(dotted_path).split("."):
                if isinstance(val, dict):
                    val = val.get(part)
                else:
                    val = None
                    break
            if val is not None:
                context[ctx_key] = val

    logger.info("rest_api_action: called", method=method, url=url, status=status_code)
    return {"logs": f"{method} {url} → HTTP {status_code}\n{snippet}"}
