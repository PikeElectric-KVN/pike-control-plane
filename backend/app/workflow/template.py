"""Shared template rendering for workflow actions.

Replaces the per-action `_render` implementations that all suffered the same
bug: their regex `\\{\\{(\\w+)\\}\\}` did not allow dots, so `{{trigger.field}}`,
`{{record.field}}`, and `{{context.var}}` passed through to SQL/HTTP as
literal strings — exactly what the App Builder prompt told Claude to produce.

Supported token forms (all case-sensitive, whitespace inside `{{ }}` is
trimmed):

  {{trigger.field}}     – `field` from the trigger record dict
  {{record.field}}      – same as `trigger.field` (alias)
  {{context.var}}       – `var` from the run context
  {{a.b.c}}             – dict-traversal through nested values
  {{field}}             – bare key: looks up in record first, then context
                          (kept for backward compatibility with old workflows)

Unresolved tokens are left intact (`{{whatever}}` stays literal) rather than
silently becoming empty strings — that way a missing binding surfaces as a
visible runtime error instead of a quietly-empty INSERT column.
"""
from __future__ import annotations

import re
from typing import Any

# Capture the whole inside of `{{ }}` (anything but braces) so paths with
# brackets/quotes/spaces are matched; `_lookup` decides if they resolve.
_TOKEN_RE = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")

# One path accessor after the head: .key | ['key'] | ["key"] | [0] | .0
_SEG_RE = re.compile(
    r"""\.\s*([A-Za-z_]\w*)      # .key
      | \[\s*'([^']*)'\s*\]      # ['key']  (supports spaces)
      | \[\s*"([^"]*)"\s*\]      # ["key"]
      | \[\s*(\d+)\s*\]          # [0]      (list index)
      | \.\s*(\d+)               # .0       (list index)
    """,
    re.VERBOSE,
)


def _parse_segments(rest: str) -> list | None:
    """Parse the accessor tail of a path into keys (str) / indexes (int).

    Returns None if the tail has syntax we don't understand (e.g. a dotted key
    with spaces) so the caller leaves the token literal instead of guessing.
    """
    segments: list = []
    pos, rest = 0, rest.strip()
    while pos < len(rest):
        m = _SEG_RE.match(rest, pos)
        if not m:
            return None
        key, sq, dq, idx, didx = m.groups()
        if key is not None:
            segments.append(key)
        elif sq is not None:
            segments.append(sq)
        elif dq is not None:
            segments.append(dq)
        else:
            segments.append(int(idx if idx is not None else didx))
        pos = m.end()
    return segments


def _lookup(path: str, record: dict, context: dict) -> Any:
    """Resolve a token path against record/context.

    Supports dotted keys, bracket/quoted keys — so keys with spaces work, e.g.
    `context['Read Latest Invoice File']` — and list indexes (`items[0]`,
    `items.0`). `trigger`/`record` read the trigger record, `context` reads the
    run context, and a bare leading key falls back to record-then-context.
    """
    path = path.strip()
    m = re.match(r"[A-Za-z_]\w*", path)
    if not m:
        return None
    head = m.group(0)
    segments = _parse_segments(path[m.end():])
    if segments is None:
        return None

    if head in ("trigger", "record"):
        cur: Any = record
    elif head == "context":
        cur = context
    else:
        # Bare leading key — resolve `head` in record then context.
        if isinstance(record, dict) and head in record:
            cur = record[head]
        elif isinstance(context, dict) and head in context:
            cur = context[head]
        else:
            return None

    for seg in segments:
        if isinstance(seg, int):
            if isinstance(cur, (list, tuple)) and -len(cur) <= seg < len(cur):
                cur = cur[seg]
            else:
                return None
        elif isinstance(cur, dict) and seg in cur:
            cur = cur[seg]
        else:
            return None
    return cur


def render(template: str, record: dict | None, context: dict | None = None) -> str:
    """Substitute `{{path}}` tokens. Unresolved tokens pass through."""
    rec = record or {}
    ctx = context or {}

    def replacer(m: re.Match) -> str:
        val = _lookup(m.group(1).strip(), rec, ctx)
        return str(val) if val is not None else m.group(0)

    return _TOKEN_RE.sub(replacer, template or "")


def render_or_none(template: str, record: dict | None, context: dict | None = None) -> str | None:
    """Like `render()` but returns None if any `{{token}}` failed to resolve.

    Used by record CRUD actions where a literal `{{trigger.foo}}` string in
    the database is worse than a NULL — the NULL surfaces as missing data
    in the UI, while the literal string silently looks like real text.
    Email / webhook / branch templates keep the original `render()` semantics
    so a missing binding stays visible in the rendered output.
    """
    if not template:
        return template
    out = render(template, record, context)
    if _TOKEN_RE.search(out):
        return None
    return out


def render_value(val: Any, record: dict | None, context: dict | None = None) -> Any:
    """Render templates inside any value — recurses into dicts and lists.
    Non-string scalars pass through unchanged.
    """
    if isinstance(val, str):
        return render(val, record, context)
    if isinstance(val, list):
        return [render_value(v, record, context) for v in val]
    if isinstance(val, dict):
        return {k: render_value(v, record, context) for k, v in val.items()}
    return val


def _bare_path(expr: str | None) -> str:
    """`{{ context.x }}` → `context.x`; a path without braces is returned as is.

    Plain slicing, not `_TOKEN_RE.fullmatch`: the lazy group backtracks
    polynomially on a crafted `{{{{   …` value (CodeQL py/polynomial-redos), and
    these expressions are user input.
    """
    s = (expr or "").strip()
    if s.startswith("{{") and s.endswith("}}"):
        s = s[2:-2].strip()
    return s


def lookup_path(expr: str | None, record: dict | None, context: dict | None = None) -> Any:
    """The value at a path — `x`, `context.x`, `{{context.a.b}}`, `items[0]` —
    resolved the way template tokens are, but returned as the value itself
    (a dict or list stays a dict or list) instead of rendered into text."""
    s = _bare_path(expr)
    return _lookup(s, record or {}, context or {}) if s else None


def loop_items(expr: str, record: dict | None, context: dict | None = None) -> tuple[list, Any]:
    """The list a loop node iterates, from its `items_field`.

    Accepts every form the rest of the platform does — `invoices`,
    `context.invoices`, `{{context.invoices}}`, a nested `pending.invoices`, an
    index — via the same `_lookup` templates use. The loop used to do a plain
    `record.get(items_field) or context.get(items_field)`, so the
    `{{record.line_items}}` form the App Builder is told to write, and any
    nested path, iterated nothing ("0 item(s)") without saying why.

    A list held as JSON text (common when it came back from a tool or SQL) is
    parsed. Returns (items, resolved_value) — the second is for the step log
    when the value isn't a list.
    """
    rec = record or {}
    ctx = context or {}
    s = _bare_path(expr)
    if not s:
        return [], None
    value = _lookup(s, rec, ctx)
    if value in (None, "", []) and s in ctx and s not in ("", None):
        # A bare key present in BOTH, empty on the record: the old lookup fell
        # through to the context, so keep doing that.
        value = ctx.get(s)
    if isinstance(value, str):
        try:
            import json
            parsed = json.loads(value)
        except ValueError:
            parsed = None
        if isinstance(parsed, list):
            value = parsed
    items = list(value) if isinstance(value, (list, tuple)) else []
    return items, value


def describe_value(value: Any) -> str:
    """A short description of what a loop's `items_field` resolved to, for the
    step log when it wasn't a list — so "0 item(s)" says why."""
    if value is None:
        return "nothing at that path"
    if isinstance(value, dict):
        keys = ", ".join(list(value)[:8])
        return f"an object with keys: {keys}" if keys else "an empty object"
    return f"a {type(value).__name__}"
