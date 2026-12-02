"""Webhook action — sends an HTTP request to an external URL."""
from __future__ import annotations

import json

import httpx

from app.core.logger import get_logger
from app.workflow.template import render as _render  # dotted-token aware (PITAI-284)

logger = get_logger(__name__)


async def webhook_action(action_config: dict, record: dict, context: dict, db) -> dict:
    """Call an external HTTP endpoint.

    action_config:
      url      – target URL (supports {{token}} interpolation)
      method   – GET | POST | PUT | PATCH | DELETE (default POST)
      headers  – JSON string of extra headers
      body     – JSON string template; if omitted the full record is sent as JSON body
    """
    url = _render(action_config.get("url", ""), record, context).strip()
    if not url:
        raise ValueError("webhook: URL is required")

    method = (action_config.get("method") or "POST").upper()

    headers: dict = {"Content-Type": "application/json"}
    headers_raw = action_config.get("headers", "")
    if headers_raw:
        try:
            extra = json.loads(headers_raw)
            if isinstance(extra, dict):
                headers.update(extra)
        except Exception:
            pass

    body_template = action_config.get("body", "")
    payload = None
    if method not in ("GET", "DELETE"):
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
            json=payload,
            headers=headers,
        )

    status_code = response.status_code
    snippet = response.text[:500]

    if status_code >= 400:
        raise RuntimeError(f"Webhook {method} {url} returned HTTP {status_code}: {snippet}")

    try:
        context["webhook_response"] = response.json()
    except Exception:
        context["webhook_response"] = snippet

    logger.info("webhook_action: called", method=method, url=url, status=status_code)
    return {"logs": f"{method} {url} → HTTP {status_code}\n{snippet}"}
