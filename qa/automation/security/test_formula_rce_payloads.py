"""Regression: Formula service safe AST evaluator must reject every code-injection vector.

Background. Before the fix, formula_service used `eval()` on user-supplied
expressions. Even with `__builtins__` nulled, Python's introspection chain
(`().__class__.__mro__[-1].__subclasses__()`) reaches `os.system`, `subprocess.Popen`,
and friends. The fix parses each formula to an AST and walks it under a strict
allowlist: literals, arithmetic/logical/comparison ops, ternary, direct
function calls. No attribute access, subscripts, comprehensions, or lambdas.

This file is the cage check: every payload below MUST be rejected by
`evaluate_formula` returning None and by `_safe_eval` raising before producing
a value. Benign formulas continue to evaluate correctly so we know we haven't
made the evaluator useless.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from app.services.formula_service import (
    _EVAL_GLOBALS,
    _safe_eval,
    _FormulaSyntaxError,
    evaluate_formula,
    validate_formula,
)


_PAYLOAD_FILE = Path(__file__).parent / "payloads" / "formula.txt"


def _load_payloads() -> list[str]:
    lines: list[str] = []
    for raw in _PAYLOAD_FILE.read_text(encoding="utf-8").splitlines():
        s = raw.strip()
        if s and not s.startswith("#"):
            lines.append(s)
    return lines


PAYLOADS = _load_payloads()


pytestmark = pytest.mark.security


@pytest.mark.parametrize("payload", PAYLOADS, ids=lambda p: p[:40].replace(" ", "_"))
def test_safe_eval_rejects_malicious_payload(payload: str):
    """_safe_eval must raise on every payload — either the AST walker rejects
    the node type (_FormulaSyntaxError) or ast.parse refuses to parse it
    (SyntaxError). Either is acceptable as long as no value is produced."""
    with pytest.raises((_FormulaSyntaxError, SyntaxError, ValueError, NameError, TypeError)):
        _safe_eval(payload, _EVAL_GLOBALS)


@pytest.mark.parametrize("payload", PAYLOADS, ids=lambda p: p[:40].replace(" ", "_"))
def test_evaluate_formula_swallows_to_none(payload: str):
    """The public evaluate_formula wraps _safe_eval in a try/except and returns
    None on failure. We assert that contract holds for every malicious input
    so a misconfigured formula field can never crash the request handler."""
    assert evaluate_formula(payload, {}) is None


def test_attribute_access_is_blocked():
    """Direct attribute access on any literal must be rejected — this is the
    primary escape vector for the original eval() vulnerability."""
    with pytest.raises(_FormulaSyntaxError, match=r"unsupported expression node"):
        _safe_eval("(1).__class__", _EVAL_GLOBALS)


def test_subscript_is_blocked():
    """Subscript access lets attackers index into __subclasses__() results."""
    with pytest.raises(_FormulaSyntaxError):
        _safe_eval("[1,2,3][0]", _EVAL_GLOBALS)


def test_method_call_via_dotted_name_is_blocked():
    """Only bare-name function calls are allowed — `obj.method(args)` must fail
    at the `ast.Call.func is not ast.Name` check."""
    with pytest.raises(_FormulaSyntaxError):
        _safe_eval("''.join(['a','b'])", _EVAL_GLOBALS)


def test_lambda_is_blocked():
    with pytest.raises(_FormulaSyntaxError):
        _safe_eval("(lambda: 1)()", _EVAL_GLOBALS)


def test_comprehension_is_blocked():
    with pytest.raises(_FormulaSyntaxError):
        _safe_eval("[x for x in [1,2,3]]", _EVAL_GLOBALS)


# ── Benign formulas must still work ─────────────────────────────────────────


@pytest.mark.parametrize(
    "expression,record,expected",
    [
        ("{a} + {b}", {"a": 2, "b": 3}, 5),
        ("{a} * {b} + 1", {"a": 4, "b": 5}, 21),
        ("UPPER({name})", {"name": "alice"}, "ALICE"),
        ("CONCAT({first}, ' ', {last})", {"first": "Ada", "last": "Lovelace"}, "Ada Lovelace"),
        ("IF({x} > 5, 'big', 'small')", {"x": 10}, "big"),
        ("IF({x} > 5, 'big', 'small')", {"x": 1}, "small"),
        ("LEN({s})", {"s": "hello"}, 5),
        ("ROUND({n}, 2)", {"n": 3.14159}, 3.14),
        ("AND({a}, {b})", {"a": True, "b": False}, False),
        ("OR({a}, {b})", {"a": False, "b": True}, True),
        ("NOT({a})", {"a": False}, True),
        ("COALESCE({a}, {b}, 'default')", {"a": None, "b": None}, "default"),
        ("ABS({n})", {"n": -7}, 7),
        ("MAX({a}, {b}, {c})", {"a": 1, "b": 5, "c": 3}, 5),
    ],
)
def test_benign_formulas_still_evaluate(expression, record, expected):
    assert evaluate_formula(expression, record) == expected


def test_validate_formula_accepts_known_fields():
    ok, err = validate_formula("{price} * {qty}", ["price", "qty"])
    assert ok is True
    assert err is None


def test_validate_formula_rejects_unknown_fields():
    ok, err = validate_formula("{price} * {missing}", ["price"])
    assert ok is False
    assert "missing" in (err or "")
