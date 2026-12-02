"""Resolver for field-level default values.

A field's `default_value` is stored as a string and may be either a literal
("Open", "5", "true") or contain tokens — see `app.core.tokens` for the full
table ({{today}}, {{now}}, {{uuid}}, {{current_user}}, {{current_user.name}},
{{current_user.email}}, ...).

Values are returned untyped; RecordService coerces them to the column type.
"""
from __future__ import annotations

from typing import Any

from app.core.actor import ActorContext
from app.core.tokens import resolve_template


def _actor(actor: ActorContext | None, actor_id: str | None) -> ActorContext | None:
    if actor is not None:
        return actor
    return ActorContext(id=actor_id) if actor_id else None


def resolve_default_value(
    raw: str | None,
    *,
    actor_id: str | None = None,
    actor: ActorContext | None = None,
) -> Any:
    """Resolve a stored default_value string to its concrete value at create-time.

    Returns None when raw is empty, or when it is a single token with nothing to
    resolve to (``{{current_user}}`` on a system write) — the caller then leaves
    the column unset rather than writing an empty string.
    """
    return resolve_template(raw, actor=_actor(actor, actor_id))


def apply_defaults(
    data: dict[str, Any],
    field_defaults: list[tuple[str, str, str]],
    *,
    actor_id: str | None = None,
    actor: ActorContext | None = None,
) -> dict[str, Any]:
    """Return a new dict with defaults filled in for keys missing or empty in `data`.

    `field_defaults` is the shape returned by RecordService._get_field_defaults:
    list of (name, field_type, default_value).
    """
    who = _actor(actor, actor_id)
    out = dict(data)
    for name, _ftype, raw in field_defaults:
        existing = out.get(name)
        # Treat None and empty string as "missing"; preserve falsy values like 0 / False.
        if existing is None or existing == "":
            resolved = resolve_template(raw, actor=who)
            if resolved is None:
                continue
            out[name] = resolved
    return out
