"""Formula evaluation service for computed fields."""
from __future__ import annotations

import ast
import operator as _op
import re
from datetime import date, datetime
from typing import Any

from app.core.logger import get_logger

logger = get_logger(__name__)

# Regex to find {field_name} references in an expression
_REF_RE = re.compile(r"\{(\w+)\}")


# ── Built-in functions available in formulas ──────────────────────────────────

def _safe_concat(*args: Any) -> str:
    return "".join("" if a is None else str(a) for a in args)


def _safe_if(condition: Any, true_val: Any, false_val: Any) -> Any:
    return true_val if condition else false_val


def _days_between(a: Any, b: Any) -> int | None:
    da = _parse_date(a)
    db = _parse_date(b)
    if da is None or db is None:
        return None
    return (db - da).days


def _parse_date(val: Any) -> date | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    s = str(val).strip()
    for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%S.%f"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def _parse_datetime(val: Any) -> datetime | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val
    if isinstance(val, date):
        return datetime(val.year, val.month, val.day)
    s = str(val).strip()
    for fmt in (
        "%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M", "%Y-%m-%d",
    ):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


FORMULA_FUNCTIONS: dict[str, Any] = {
    # String
    "CONCAT":       _safe_concat,
    "UPPER":        lambda s: str(s).upper() if s is not None else "",
    "LOWER":        lambda s: str(s).lower() if s is not None else "",
    "TRIM":         lambda s: str(s).strip() if s is not None else "",
    "LEFT":         lambda s, n: str(s)[:int(n)] if s is not None else "",
    "RIGHT":        lambda s, n: str(s)[-int(n):] if s is not None else "",
    "MID":          lambda s, start, length: str(s)[int(start):int(start) + int(length)] if s is not None else "",
    "LEN":          lambda s: len(str(s)) if s is not None else 0,
    "REPLACE":      lambda s, old, new: str(s).replace(str(old), str(new)) if s is not None else "",
    # Math
    "ROUND":        lambda n, d=0: round(float(n), int(d)) if n is not None else None,
    "FLOOR":        lambda n: int(float(n)) if n is not None else None,
    "CEIL":         lambda n: int(float(n) + 0.9999) if n is not None else None,
    "ABS":          lambda n: abs(float(n)) if n is not None else None,
    "MAX":          lambda *args: max(a for a in args if a is not None),
    "MIN":          lambda *args: min(a for a in args if a is not None),
    "SUM":          lambda *args: sum(float(a) for a in args if a is not None),
    # Logic
    "IF":           _safe_if,
    "AND":          lambda *args: all(bool(a) for a in args),
    "OR":           lambda *args: any(bool(a) for a in args),
    "NOT":          lambda v: not bool(v),
    "ISBLANK":      lambda v: v is None or str(v).strip() == "",
    "COALESCE":     lambda *args: next((a for a in args if a is not None and str(a).strip() != ""), None),
    # Date
    "TODAY":        lambda: date.today().isoformat(),
    "NOW":          lambda: datetime.now().isoformat(timespec="seconds"),
    "DAYS_BETWEEN": _days_between,
    "YEAR":         lambda v: _parse_date(v).year if _parse_date(v) else None,
    "MONTH":        lambda v: _parse_date(v).month if _parse_date(v) else None,
    "DAY":          lambda v: _parse_date(v).day if _parse_date(v) else None,
    # Type conversion
    "TEXT":         lambda v, *_: str(v) if v is not None else "",
    "NUMBER":       lambda v: float(v) if v is not None else None,
    "BOOL":         lambda v: bool(v),
}

# Safe-evaluation namespace: only our allowlisted formula functions plus the
# literal aliases user-authored formulas may reference by name. NEVER include
# `__builtins__`, `__import__`, or anything that hands the user a reference to
# the Python object graph — the AST walker below treats this dict as the *only*
# resolvable namespace, so anything missing from it is rejected.
_EVAL_GLOBALS: dict[str, Any] = {
    **FORMULA_FUNCTIONS,
    "None": None,
    "True": True,
    "False": False,
    "null": None,
    "true": True,
    "false": False,
}


# ── Safe expression evaluator ─────────────────────────────────────────────────
#
# `eval()` on user input is a code-injection sink even when builtins are nulled
# out: through Python's introspection chain (`(1).__class__.__mro__[-1]
# .__subclasses__()`) an attacker can reach `os.system`, `subprocess.Popen`,
# and friends. Instead, we parse the formula into an AST and walk it ourselves,
# honoring only the operations a Pike formula actually needs. Anything outside
# this allowlist (attribute access, subscripts, comprehensions, lambdas, etc.)
# raises before producing a value.

# Matches a plain numeric string (int / decimal / scientific). Used to coerce
# values that arrive as strings into numbers for arithmetic.
_NUMERIC_RE = re.compile(r"^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$")


def _as_number(x: Any) -> int | float | None:
    """Return `x` as a number if it is a real number OR a numeric string,
    else None. Decimal/number columns come back from the DB as strings
    (e.g. "89.9900"), so without this `{qty} * {cost}` would do string
    repetition / raise. Bools are intentionally NOT treated as numbers."""
    if isinstance(x, bool):
        return None
    if isinstance(x, (int, float)):
        return x
    if isinstance(x, str):
        s = x.strip()
        if _NUMERIC_RE.match(s):
            return float(s) if any(c in s for c in ".eE") else int(s)
    return None


def _is_missing(x: Any) -> bool:
    """A NULL or blank value — None or an empty/whitespace string. Treated as
    numeric 0 (or "" in a string context) so simple formulas like
    `{qty} * {cost}` don't error when a column is empty."""
    return x is None or (isinstance(x, str) and x.strip() == "")


def _numeric_binop(op: Any) -> Any:
    """Arithmetic / ordered comparison that coerces numeric-string operands so
    decimal columns (returned as strings) work without an explicit NUMBER()
    wrap, AND treats a missing operand (NULL / blank) as 0 — so `{qty}*{cost}`
    just works when a value is empty instead of raising. Falls back to the raw
    operator when both operands are present and non-numeric (so e.g. "ab" * 3
    still repeats); a missing operand that can't combine yields None (empty)
    rather than a TypeError."""
    def run(a: Any, b: Any) -> Any:
        na = 0 if _is_missing(a) else _as_number(a)
        nb = 0 if _is_missing(b) else _as_number(b)
        if na is not None and nb is not None:
            return op(na, nb)
        if _is_missing(a) or _is_missing(b):
            return None
        return op(a, b)
    return run


def _add(a: Any, b: Any) -> Any:
    # Numeric when both sides are numbers / numeric-strings / blank (blank → 0),
    # so `{qty} + {fee}` works with an empty fee. Otherwise string concatenation,
    # treating a missing side as "" so `{first} + " " + {last}` works when a
    # part is blank.
    if _is_missing(a) and _is_missing(b):
        return None
    na = 0 if _is_missing(a) else _as_number(a)
    nb = 0 if _is_missing(b) else _as_number(b)
    if na is not None and nb is not None:
        return na + nb
    # String concatenation. Only a true NULL becomes "" — a literal whitespace
    # string (e.g. the " " separator in `{first} + " " + {last}`) is a real
    # value and must be preserved.
    sa = "" if a is None else a
    sb = "" if b is None else b
    try:
        return _op.add(sa, sb)
    except TypeError:
        return None


_BIN_OPS: dict[type, Any] = {
    ast.Add: _add,
    ast.Sub: _numeric_binop(_op.sub),
    ast.Mult: _numeric_binop(_op.mul),
    ast.Div: _numeric_binop(_op.truediv),
    ast.FloorDiv: _numeric_binop(_op.floordiv),
    ast.Mod: _numeric_binop(_op.mod),
    ast.Pow: _numeric_binop(_op.pow),
}

_UNARY_OPS: dict[type, Any] = {
    ast.UAdd: _op.pos,
    ast.USub: _op.neg,
    ast.Not: _op.not_,
}

_CMP_OPS: dict[type, Any] = {
    ast.Eq: _op.eq,
    ast.NotEq: _op.ne,
    # Ordered comparisons coerce numeric strings so `{cost} > 100` works and
    # doesn't raise on str-vs-number.
    ast.Lt: _numeric_binop(_op.lt),
    ast.LtE: _numeric_binop(_op.le),
    ast.Gt: _numeric_binop(_op.gt),
    ast.GtE: _numeric_binop(_op.ge),
}


class _FormulaSyntaxError(ValueError):
    """Raised when a formula expression uses syntax the safe evaluator forbids."""


def _safe_eval_node(node: ast.AST, names: dict[str, Any]) -> Any:
    if isinstance(node, ast.Expression):
        return _safe_eval_node(node.body, names)
    if isinstance(node, ast.Constant):
        # Only the literal types we actually substitute or that show up in
        # hand-written formulas. Everything else (bytes, Ellipsis, complex…)
        # is rejected so the evaluator stays predictable.
        if isinstance(node.value, (int, float, str, bool)) or node.value is None:
            return node.value
        raise _FormulaSyntaxError(f"unsupported literal type: {type(node.value).__name__}")
    if isinstance(node, ast.Name):
        if node.id in names:
            return names[node.id]
        raise _FormulaSyntaxError(f"unknown name: {node.id!r}")
    if isinstance(node, ast.BinOp):
        opfn = _BIN_OPS.get(type(node.op))
        if opfn is None:
            raise _FormulaSyntaxError(f"unsupported binary op: {type(node.op).__name__}")
        return opfn(_safe_eval_node(node.left, names), _safe_eval_node(node.right, names))
    if isinstance(node, ast.UnaryOp):
        opfn = _UNARY_OPS.get(type(node.op))
        if opfn is None:
            raise _FormulaSyntaxError(f"unsupported unary op: {type(node.op).__name__}")
        return opfn(_safe_eval_node(node.operand, names))
    if isinstance(node, ast.BoolOp):
        # Replicate Python's short-circuit semantics so AND/OR return the
        # last-evaluated value rather than coercing to bool.
        if isinstance(node.op, ast.And):
            value: Any = True
            for v_node in node.values:
                value = _safe_eval_node(v_node, names)
                if not value:
                    return value
            return value
        if isinstance(node.op, ast.Or):
            value = False
            for v_node in node.values:
                value = _safe_eval_node(v_node, names)
                if value:
                    return value
            return value
        raise _FormulaSyntaxError(f"unsupported bool op: {type(node.op).__name__}")
    if isinstance(node, ast.Compare):
        # Chained comparisons (e.g. `1 < x < 10`) are evaluated left-to-right.
        left = _safe_eval_node(node.left, names)
        for cmp_op, right_node in zip(node.ops, node.comparators):
            opfn = _CMP_OPS.get(type(cmp_op))
            if opfn is None:
                raise _FormulaSyntaxError(f"unsupported compare op: {type(cmp_op).__name__}")
            right = _safe_eval_node(right_node, names)
            if not opfn(left, right):
                return False
            left = right
        return True
    if isinstance(node, ast.IfExp):
        if _safe_eval_node(node.test, names):
            return _safe_eval_node(node.body, names)
        return _safe_eval_node(node.orelse, names)
    if isinstance(node, ast.Call):
        # Only `bare_name(args)` calls — never `obj.method(args)`. This is the
        # critical block that prevents attribute-chain escapes.
        if not isinstance(node.func, ast.Name):
            raise _FormulaSyntaxError("function calls must be direct names")
        fn = names.get(node.func.id)
        if not callable(fn):
            raise _FormulaSyntaxError(f"unknown function: {node.func.id!r}")
        args = [_safe_eval_node(a, names) for a in node.args]
        kwargs = {kw.arg: _safe_eval_node(kw.value, names) for kw in node.keywords if kw.arg}
        return fn(*args, **kwargs)
    raise _FormulaSyntaxError(f"unsupported expression node: {type(node).__name__}")


def _safe_eval(expression: str, names: dict[str, Any]) -> Any:
    """Parse `expression` and evaluate it under the allowlisted AST walker.

    Raises SyntaxError (from ast.parse) on malformed input, or
    _FormulaSyntaxError when a parsed node falls outside the allowlist. The
    public `evaluate_formula` catches both and returns None.
    """
    tree = ast.parse(expression, mode="eval")
    return _safe_eval_node(tree, names)


# ── Result type coercion ──────────────────────────────────────────────────────
#
# A formula's *declared output type* (a formula column's `result_format`, or, for
# a rule that computes into a real column, that column's `field_type`) makes the
# computed value type-aware: it is coerced to the right Python type so sorting,
# filtering, aggregation and CSV export treat it correctly — not just display.
# Types are the unified field-type taxonomy plus the display-only `currency` /
# `percent` formats. Non-coercible values are left untouched (a Number-typed
# formula that returns "N/A" still surfaces "N/A" rather than being nulled).

# Integer-backed columns coerce to int; everything else numeric (incl. the
# float-backed `number` and the display-only currency/percent) coerces to float.
_INTEGER_OUTPUT_TYPES = {"integer", "bigint", "smallint"}
_FLOAT_OUTPUT_TYPES = {"number", "decimal", "real", "double_precision", "currency", "percent"}
_NUMERIC_OUTPUT_TYPES = _INTEGER_OUTPUT_TYPES | _FLOAT_OUTPUT_TYPES
_DATE_OUTPUT_TYPES = {"date"}
_DATETIME_OUTPUT_TYPES = {"datetime", "timestamptz"}


def coerce_formula_result(value: Any, output_type: str | None) -> Any:
    """Coerce `value` to the declared `output_type`. Unknown/text/empty types
    and non-coercible values pass through unchanged."""
    if value is None or not output_type:
        return value
    # `#ERROR: ...` sentinels from a failed eval must never be coerced.
    if isinstance(value, str) and value.startswith("#ERROR:"):
        return value
    t = str(output_type).lower()
    try:
        if t in _NUMERIC_OUTPUT_TYPES:
            n = _as_number(value)
            if n is None:
                return value
            return int(n) if t in _INTEGER_OUTPUT_TYPES else float(n)
        if t == "boolean":
            if isinstance(value, bool):
                return value
            s = str(value).strip().lower()
            if s in ("true", "t", "1", "yes", "y"):
                return True
            if s in ("false", "f", "0", "no", "n", ""):
                return False
            return value
        if t in _DATE_OUTPUT_TYPES:
            d = _parse_date(value)
            return d.isoformat() if d else value
        if t in _DATETIME_OUTPUT_TYPES:
            dt = _parse_datetime(value)
            return dt.isoformat() if dt else value
    except Exception:
        return value
    return value


# ── Public API ────────────────────────────────────────────────────────────────

def extract_field_refs(expression: str) -> list[str]:
    """Return list of field names referenced as {field_name} in the expression."""
    return _REF_RE.findall(expression)


def evaluate_formula(expression: str, record: dict[str, Any]) -> Any:
    """Backwards-compatible wrapper — returns just the value, None on error."""
    val, _err = evaluate_formula_verbose(expression, record)
    return val


def evaluate_formula_verbose(
    expression: str, record: dict[str, Any],
) -> tuple[Any, str | None]:
    """
    Evaluate a formula expression against a record's field values. Returns
    `(value, error_message_or_none)`. On success → `(value, None)`. On
    failure → `(None, "human-readable reason")` so callers can surface
    why the formula failed instead of silently rendering nothing.

    Field references are matched case-insensitively: physical columns are
    stored lowercase, but a user-authored formula may use `{Cost}` to read
    the column `cost`. We look up by the lowercased ref name against a
    lowercased copy of the record so the legacy mixed-case formulas keep
    working after the field-name normalization migration.
    """
    safe_expr = expression
    try:
        # Lowercase-keyed view of the record for case-insensitive lookup.
        # Last-write-wins on collisions; physical columns are all lowercase
        # so collisions only happen for hand-built test dicts.
        record_lc = {str(k).lower(): v for k, v in record.items()}

        # Replace {field_name} tokens with safe Python literals
        def replace_ref(m: re.Match) -> str:
            val = record_lc.get(m.group(1).lower())
            if val is None:
                return "None"
            if isinstance(val, bool):
                return "True" if val else "False"
            if isinstance(val, (int, float)):
                return str(val)
            # String: use repr so it's safely quoted
            return repr(str(val))

        safe_expr = _REF_RE.sub(replace_ref, expression)
        # Note: NOT `eval(safe_expr, ...)`. Even with builtins nulled, eval on
        # user input is an arbitrary-code-execution sink via Python's
        # introspection chain (CodeQL py/code-injection). The AST walker
        # below honors only the operations a formula actually needs and
        # rejects attribute access, subscripts, lambdas, comprehensions, etc.
        result = _safe_eval(safe_expr, _EVAL_GLOBALS)
        return result, None

    except Exception as exc:
        logger.warning(
            "formula_eval_error",
            expression=expression,
            safe_expr=safe_expr,
            error=str(exc),
            error_type=type(exc).__name__,
        )
        return None, f"{type(exc).__name__}: {exc}"


def check_formula_syntax(expression: str | None) -> str | None:
    """Return an error message when `expression` can NEVER evaluate, else None.

    This is the save-time gate: it catches formulas that are malformed or reach
    for syntax the evaluator forbids — most usefully the cross-table aggregate
    an author reasonably expects to work, `SUM(tasks.est_hours)`, whose dotted
    name is an attribute access the walker rejects. Pike expressions read one
    record's own `{fields}`; rolling up a child table is a view-backed rule's
    job (`Rule.view_id`), not an expression's. Without this check the rule saved
    clean and every row rendered `#ERROR: _FormulaSyntaxError: unsupported
    expression node: Attribute`.

    Refs are probed as NULL, so *runtime* failures (division by zero, MAX() of
    an all-empty row, a type mismatch that only real data produces) are NOT
    reported — those depend on the record and are surfaced per-row at read time
    rather than blocking the save.
    """
    if not expression or not expression.strip():
        return None
    try:
        _safe_eval(_REF_RE.sub("None", expression), _EVAL_GLOBALS)
    except SyntaxError as exc:
        return f"could not be parsed: {exc.msg}"
    except _FormulaSyntaxError as exc:
        return str(exc)
    except Exception:  # noqa: BLE001 — runtime-only failure against null refs
        return None
    return None


_UNKNOWN_NAME_RE = re.compile(r"unknown name: '(\w+)'")


def formula_problem(expression: str | None, field_names: list[str] | None = None) -> str | None:
    """What is wrong with `expression`, in words an author can act on — or None.

    Two mistakes reach production most often and only showed up later as
    `#ERROR` on every row:
      * a column written without curly brackets (`quantity * unit_cost`): the
        evaluator sees a bare name and fails with "unknown name: 'quantity'";
      * a `{reference}` to a column that does not exist: it silently reads as
        empty, so the total is blank or wrong.
    `field_names` (the table's columns) enables the second check and names the
    real columns in the message; without it only syntax is checked.
    """
    if not expression or not expression.strip():
        return None
    cols = sorted(field_names or [])
    cols_lc = {c.lower(): c for c in cols}
    listing = f" Columns on this table: {', '.join(cols)}." if cols else ""
    if field_names is not None:
        unknown = [r for r in extract_field_refs(expression) if r.lower() not in cols_lc]
        if unknown:
            refs = ", ".join("{" + r + "}" for r in dict.fromkeys(unknown))
            return f"refers to {refs}, which is not a column on this table.{listing}"
    err = check_formula_syntax(expression)
    if not err:
        return None
    m = _UNKNOWN_NAME_RE.search(err)
    if m:
        bare = m.group(1)
        if bare.lower() in cols_lc:
            col = cols_lc[bare.lower()]
            return f"uses {bare} without curly brackets — write {{{col}}} to read the column."
        return (
            f"uses {bare}, which is neither a column reference nor a function — "
            f"write columns as {{column_name}}.{listing}"
        )
    return err


def validate_formula(expression: str, field_names: list[str]) -> tuple[bool, str | None]:
    """
    Validate a formula expression against the table's columns.
    Returns (True, None) on success, (False, error_message) on failure.

    This used to test-run the formula with `evaluate_formula`, which swallows
    every error — so `quantity * unit_cost` (no curly brackets) saved cleanly
    and failed on every row in the published app.
    """
    if not expression or not expression.strip():
        return False, "Formula expression cannot be empty"
    problem = formula_problem(expression, field_names)
    if problem:
        return False, f"The formula {problem}"
    return True, None


def apply_formulas(
    records: list[dict],
    formula_fields: list[tuple],
) -> list[dict]:
    """
    Inject computed formula values into each record dict.

    `formula_fields` accepts any of:
      - `(field_name, expression)`  — legacy 2-tuple, fires unconditionally
      - `(field_name, expression, condition_json_or_none)` — 3-tuple with a
        per-row `when` gate (skipped when condition_json evaluates false)
      - `(field_name, expression, condition_json_or_none, output_type)` —
        4-tuple that also coerces the computed value to its declared type
        (formula column `result_format`, or a rule-computed column's
        `field_type`). Matches what `_get_formula_fields` returns.

    Eval errors are surfaced as a `#ERROR: <reason>` string in the cell
    AND captured in a per-record `_formula_errors` dict (`{col: msg}`),
    so renderers can show structured indicators (icon, tooltip) without
    string-sniffing. The error dict is namespaced with a leading underscore
    so the rest of the response pipeline strips it the same way it strips
    other internal columns.

    Mutates records in-place and returns them.
    """
    if not formula_fields:
        return records
    # Lazy import to avoid a cycle — record_service / report_service both
    # import this module, and the condition evaluator lives in record_service.
    from app.services.record_service import _evaluate_condition_tree

    for record in records:
        errors: dict[str, str] = {}
        for entry in formula_fields:
            output_type: str | None = None
            if len(entry) == 2:
                field_name, expression = entry
                cond = None
            elif len(entry) == 3:
                field_name, expression, cond = entry[0], entry[1], entry[2]
            else:
                field_name, expression, cond, output_type = entry[0], entry[1], entry[2], entry[3]
            if isinstance(cond, dict) and cond:
                if not _evaluate_condition_tree(cond, record):
                    # Gate is false — don't compute, leave whatever value
                    # already exists in the record (typically null).
                    continue
            value, err = evaluate_formula_verbose(expression, record)
            if err is not None:
                record[field_name] = f"#ERROR: {err}"
                errors[field_name] = err
            else:
                # Coerce to the declared output type so the value is correctly
                # typed downstream (sort/filter/aggregate/export), not just on display.
                record[field_name] = coerce_formula_result(value, output_type)
        if errors:
            record["_formula_errors"] = errors
    return records
