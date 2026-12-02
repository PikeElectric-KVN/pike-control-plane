"""The one resolver for ``{{token}}`` placeholders in default values.

Used by field defaults (`Field.default_value`), default-kind rules
(`Rule.default_value_template` / `default_set_json[].value`) and the AI builder's
write-time validation. The frontend mirror is `frontend/src/utils/defaults.ts` —
keep the token table in sync.

Tokens (case-insensitive, whitespace inside the braces is ignored):

  {{today}}                       current date, YYYY-MM-DD
  {{now}}                         current UTC datetime, ISO-8601
  {{uuid}}                        a fresh UUID v4
  {{current_user}}                logged-in user's id
     aliases: current_user.id, current_user_id, user_id
  {{current_user.name}}           logged-in user's full name (falls back to email)
     aliases: current_user.full_name, current_user_name, user_name
  {{current_user.email}}          logged-in user's email
     aliases: current_user_email, user_email
  {{record.<column>}}             a value from the row being written

Unknown tokens are left in place at runtime (so existing data keeps its current
behaviour) but are rejected at write time via `find_unknown_tokens`.
"""
from __future__ import annotations

import re
import uuid as _uuid
from datetime import date, datetime, timezone
from typing import Any

from app.core.actor import ActorContext

TOKEN_RE = re.compile(r"\{\{\s*([A-Za-z_][\w.]*)\s*\}\}")

_USER_ID = {"current_user", "current_user.id", "current_user_id", "user_id"}
_USER_NAME = {"current_user.name", "current_user.full_name", "current_user_name", "user_name"}
_USER_EMAIL = {"current_user.email", "current_user_email", "user_email"}
_SIMPLE = {"today", "now", "uuid"}

# Canonical spellings, in the order the UI / AI prompt should present them.
KNOWN_TOKENS: tuple[str, ...] = (
    "{{current_user}}",
    "{{current_user.name}}",
    "{{current_user.email}}",
    "{{today}}",
    "{{now}}",
    "{{uuid}}",
    "{{record.<column>}}",
)

# Tokens whose value depends on name/email — lets callers skip a users-table
# read when no template needs them.
_NEEDS_PROFILE = _USER_NAME | _USER_EMAIL


def _norm(token: str) -> str:
    return token.strip().lower()


def is_known_token(token: str) -> bool:
    t = _norm(token)
    if t in _SIMPLE or t in _USER_ID or t in _USER_NAME or t in _USER_EMAIL:
        return True
    return t.startswith("record.") and len(t) > len("record.")


def find_unknown_tokens(template: Any) -> list[str]:
    """Return the raw `{{...}}` spellings in `template` that aren't supported."""
    if template is None:
        return []
    return [m.group(0) for m in TOKEN_RE.finditer(str(template)) if not is_known_token(m.group(1))]


def needs_user_profile(template: Any) -> bool:
    if template is None:
        return False
    return any(_norm(m.group(1)) in _NEEDS_PROFILE for m in TOKEN_RE.finditer(str(template)))


def is_unresolved_token_string(value: Any) -> bool:
    """True when `value` is nothing but a single known token, e.g. a browser that
    sent the literal ``{{current_user}}`` because it never resolved it."""
    if not isinstance(value, str):
        return False
    m = TOKEN_RE.fullmatch(value.strip())
    return bool(m and is_known_token(m.group(1)))


def _resolve_one(token: str, actor: ActorContext | None, record: dict | None) -> Any:
    t = _norm(token)
    if t == "today":
        return date.today().isoformat()
    if t == "now":
        return datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    if t == "uuid":
        return str(_uuid.uuid4())
    if t in _USER_ID:
        return actor.id if actor else None
    if t in _USER_NAME:
        return actor.display_name if actor else None
    if t in _USER_EMAIL:
        return actor.email if actor else None
    if t.startswith("record."):
        col = t[len("record."):]
        if not record:
            return None
        if col in record:
            return record[col]
        # Column names are lower-case physically, but tolerate mixed-case keys.
        for k, v in record.items():
            if str(k).lower() == col:
                return v
        return None
    raise KeyError(token)


def _literal(s: str) -> Any:
    lower = s.strip().lower()
    if lower == "true":
        return True
    if lower == "false":
        return False
    if lower == "null":
        return None
    try:
        return float(s) if "." in s else int(s)
    except (ValueError, TypeError):
        return s


def resolve_template(
    template: Any,
    *,
    actor: ActorContext | None = None,
    record: dict | None = None,
    coerce_literals: bool = False,
) -> Any:
    """Resolve `template` to the value to write.

    - ``None`` / blank → ``None``.
    - A template that is exactly one token returns that token's raw value — and
      ``None`` when it resolves to nothing (e.g. ``{{current_user}}`` on a system
      write). ``None`` means "this default doesn't apply"; callers must not write
      an empty string into a uuid/date column in its place.
    - Mixed text substitutes each token's string form; unknown tokens stay as-is.
    - Without tokens: returned verbatim, except the literal ``null`` → ``None``.
      With ``coerce_literals`` ``true``/``false``/numbers become typed (the legacy
      rule-preview behaviour); the record pipeline leaves typing to column
      coercion so a ``0`` into a text column stays ``"0"``.
    """
    if template is None:
        return None
    s = str(template)
    if not s.strip():
        return None

    whole = TOKEN_RE.fullmatch(s.strip())
    if whole:
        try:
            value = _resolve_one(whole.group(1), actor, record)
        except KeyError:
            return s.strip()
        if value is None or (isinstance(value, str) and value == ""):
            return None
        return value

    if not TOKEN_RE.search(s):
        if coerce_literals:
            return _literal(s)
        return None if s.strip().lower() == "null" else s

    def _sub(m: re.Match[str]) -> str:
        try:
            value = _resolve_one(m.group(1), actor, record)
        except KeyError:
            return m.group(0)
        return "" if value is None else str(value)

    return TOKEN_RE.sub(_sub, s)
