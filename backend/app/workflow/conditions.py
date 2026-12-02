"""Branch conditions for if_else / switch nodes, in one canonical shape.

The engine evaluates a branch condition as `{field, op, value}`. The App
Builder is shown — and often writes — conditions as text
(`"{{record.amount}} > 1000"`). create_workflow / save_workflow_steps
normalized that text, but a branch set any other way (update_workflow_step)
was stored as written, and the engine then crashed on it (`'str' object has no
attribute 'get'`) mid-run — during a runtime resume, rolling back every step
the resume had run, so the run history showed nothing after the paused step.

`coerce_condition` is the one parser; the builder tools and the engine both
use it.
"""
from __future__ import annotations

from typing import Any

BRANCH_OPS = frozenset({
    "eq", "ne", "gt", "lt", "gte", "lte",
    "contains", "not_contains", "is_empty", "not_empty",
})

# Longest operators first, so ">=" isn't read as ">".
_TEXT_OPS = (
    (">=", "gte"), ("<=", "lte"), ("!=", "ne"), ("==", "eq"),
    (">", "gt"), ("<", "lt"), ("=", "eq"),
)


def coerce_condition(raw: Any) -> dict | None:
    """A branch condition as `{field, op, value}` (`value` omitted for the
    unary ops), or None for a default branch with no condition.

    Accepts that dict shape or simple `"field OP value"` text. Raises
    ValueError, with the canonical form spelled out, for anything else.
    """
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    if isinstance(raw, dict):
        if raw.get("rule_id"):
            return raw  # bound to a saved rule — evaluated by the rule engine
        field = str(raw.get("field") or "").strip()
        op = str(raw.get("op") or "").strip().lower()
        value = raw.get("value")
        if op and op not in BRANCH_OPS:
            raise ValueError(f"Invalid branch condition op {op!r}. Valid: {sorted(BRANCH_OPS)}")
        if op in ("is_empty", "not_empty"):
            return {"field": field, "op": op}
        if not field or not op:
            raise ValueError(
                f"branch condition needs both `field` and `op`. Got: field={field!r}, op={op!r}"
            )
        return {"field": field, "op": op, "value": "" if value is None else str(value)}
    if isinstance(raw, str):
        s = raw.strip()
        for tok, op in _TEXT_OPS:
            if tok in s:
                left, _, right = s.partition(tok)
                left, right = left.strip(), right.strip()
                if left:
                    return {"field": left, "op": op, "value": right}
        raise ValueError(
            f"Branch condition {raw!r} must be a structured object {{field, op, value}}, "
            "e.g. {'field': 'stock_level', 'op': 'lte', 'value': '{{record.reorder_level}}'}. "
            f"Valid ops: {sorted(BRANCH_OPS)}."
        )
    raise ValueError(f"Branch condition {raw!r} must be a dict or string.")
