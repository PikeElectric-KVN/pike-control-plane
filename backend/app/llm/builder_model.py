"""Which model the App Builder sends, per app.

The App Builder is a *system* agent: one shared row with `app_id IS NULL`, its
`model` column seeded by migration, and `_reject_if_system_agent` blocking the
normal agent-edit API. So the model was previously unchangeable — and editing
that row directly would be wrong anyway, since one app switching to Opus must
not repoint every other app's builder. The override therefore lives per app, in
`apps.config['builder_model']`.

The stored string means whatever the app's provider routes by: a Claude model id
on Anthropic, a deployment name on either Foundry route. That asymmetry is why
`choices_for` reads the integration rather than returning a fixed list.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm.attributes import flag_modified

from app.models.app import App

CONFIG_KEY = "builder_model"

# Offered on Anthropic when its Models API can't be reached (the live list is
# used otherwise — see `app.llm.models`).
from app.llm.models import ANTHROPIC_FALLBACK as ANTHROPIC_CHOICES  # noqa: E402


async def choices_for(db, app_id: str) -> list[str]:
    """Model strings this app may send, in display order — the same list every
    model picker shows (`app.llm.models`): live from Anthropic's Models API on
    Anthropic, the configured deployments on Foundry."""
    from app.llm.models import model_values
    from app.llm.provider import resolve_llm

    try:
        llm = await resolve_llm(db, app_id)
    except Exception:  # noqa: BLE001 — no provider configured: nothing to choose from
        return list(ANTHROPIC_CHOICES)
    return await model_values(llm, app_id)


async def get_override(db, app_id: str) -> str | None:
    """The app's chosen model, or None to let `LLM.model_for` decide.

    A stored value that is no longer offered (the deployment was renamed, or a
    model was retired) is treated as absent rather than sent blindly — that
    turns a stale setting into a silent fallback instead of a 404 mid-build.
    """
    row = (await db.execute(select(App.config).where(App.id == app_id))).scalar_one_or_none()
    chosen = str((row or {}).get(CONFIG_KEY) or "").strip()
    if not chosen:
        return None
    return chosen if chosen in await choices_for(db, app_id) else None


async def set_override(db, app_id: str, model: str | None) -> None:
    """Persist the choice. `None` clears it, restoring provider defaults."""
    app = (await db.execute(select(App).where(App.id == app_id))).scalar_one()
    config = dict(app.config or {})
    if model:
        config[CONFIG_KEY] = model
    else:
        config.pop(CONFIG_KEY, None)
    app.config = config
    # `config` is a plain JSON column, so an in-place dict swap is invisible to
    # the unit of work without this.
    flag_modified(app, "config")
    await db.flush()
