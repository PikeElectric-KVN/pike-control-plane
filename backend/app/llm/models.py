"""Which models an app can use — one list for every model picker.

Agents, workflow agent steps and the App Builder all pick from this, so the
choices always match the app's AI provider (App Settings → Integrations → AI
Provider) instead of a hard-coded list that drifts out of date:

* **Anthropic** — the models the API key can actually use, from Anthropic's
  Models API (cached for an hour), falling back to a known list if that call
  fails.
* **Azure AI Foundry** (Claude or OpenAI-family) — the deployments configured on
  the integration: main, fast, and any extras. Foundry has no API that reliably
  lists a resource's deployments.

An empty value everywhere means "the app's default", which `LLM.model_for`
resolves per call (smart vs fast tier, per provider).
"""
from __future__ import annotations

import time
from typing import Any

import structlog

from app.llm.provider import ANTHROPIC_FAST, ANTHROPIC_SMART, LLM, P_ANTHROPIC, SMART, FAST

logger = structlog.get_logger()

# Used when Anthropic's Models API can't be reached. Kept short and current;
# includes both tier defaults so "App default" is always among the choices.
ANTHROPIC_FALLBACK = [
    "claude-fable-5-1",
    "claude-opus-5-5",
    ANTHROPIC_SMART,
    ANTHROPIC_FAST,
]

_CACHE_TTL = 3600.0
_cache: dict[str, tuple[float, list[dict[str, str]]]] = {}


async def _anthropic_models(llm: LLM, cache_key: str) -> tuple[list[dict[str, str]], str]:
    """(models, source) for a direct-Anthropic app. Cached per app — never
    keyed on the API key itself."""
    ck = f"{llm.name}:{cache_key}"
    hit = _cache.get(ck)
    if hit and time.monotonic() - hit[0] < _CACHE_TTL:
        return hit[1], "anthropic"
    try:
        # Short and without retries: this only fills a dropdown.
        page = await llm.client.with_options(timeout=5.0, max_retries=0).models.list(limit=100)
        items: list[dict[str, str]] = []
        for m in getattr(page, "data", None) or []:
            mid = getattr(m, "id", None)
            if mid and str(mid).startswith("claude"):
                items.append({"value": mid, "label": getattr(m, "display_name", None) or mid})
        if items:
            _cache[ck] = (time.monotonic(), items)
            return items, "anthropic"
    except Exception as exc:  # noqa: BLE001 — a picker must never fail the page
        logger.warning("anthropic_models_list_failed", error=str(exc))
    return [{"value": m, "label": m} for m in ANTHROPIC_FALLBACK], "fallback"


async def available_models(llm: LLM, app_id: str) -> dict[str, Any]:
    """The models this app's provider offers, plus what "default" means."""
    if llm.name == P_ANTHROPIC:
        choices, source = await _anthropic_models(llm, app_id)
    else:
        source = "configured"
        choices = []
        for name in llm.deployments:
            tags = []
            if name == llm.deployment:
                tags.append("default")
            if name == llm.fast_deployment:
                tags.append("fast")
            choices.append({"value": name, "label": f"{name} ({', '.join(tags)})" if tags else name})
    return {
        "provider": llm.name,
        "source": source,  # anthropic | fallback | configured
        "default": llm.model_for(SMART),
        "fast_default": llm.model_for(FAST),
        "choices": choices,
    }


async def model_values(llm: LLM, app_id: str) -> list[str]:
    return [c["value"] for c in (await available_models(llm, app_id))["choices"]]
