"""Formula engine: numeric-string coercion.

Decimal/number columns come back from the DB as strings (e.g. "89.9900").
Arithmetic and ordered comparisons must coerce these so a formula like
`{qty} * {cost}` works WITHOUT an explicit NUMBER() wrap — otherwise the
multiply did string repetition / raised, which is why a `total_cost` formula
worked locally (where the expression had been wrapped in NUMBER/COALESCE) but
not on a fresh deploy. Pure-function tests; no DB required.
"""
import pytest

from app.services.formula_service import evaluate_formula, evaluate_formula_verbose


class TestNumericStringCoercion:
    def test_multiply_int_by_decimal_string(self):
        assert evaluate_formula("{qty} * {cost}", {"qty": 5, "cost": "89.9900"}) == pytest.approx(449.95)

    def test_multiply_two_numeric_strings(self):
        assert evaluate_formula("{qty} * {cost}", {"qty": "5", "cost": "89.99"}) == pytest.approx(449.95)

    def test_add_decimal_strings(self):
        assert evaluate_formula("{a} + {b}", {"a": "10.50", "b": "4.50"}) == pytest.approx(15.0)

    def test_number_coalesce_wrap_still_works(self):
        # Backward compatibility: the previous NUMBER()/COALESCE() workaround
        # expression must keep producing the same result.
        expr = "COALESCE(NUMBER({qty}),0) * COALESCE(NUMBER({cost}),0)"
        assert evaluate_formula(expr, {"qty": 5, "cost": "89.99"}) == pytest.approx(449.95)

    def test_ordered_comparison_with_numeric_string(self):
        assert evaluate_formula("{cost} > 100", {"cost": "150.00"}) is True
        assert evaluate_formula("{cost} > 100", {"cost": "50.00"}) is False

    def test_string_repetition_preserved(self):
        # A genuinely non-numeric string * int keeps Python's repetition.
        assert evaluate_formula("{tag} * 3", {"tag": "ab"}) == "ababab"

    def test_concat_keeps_leading_zero_string(self):
        # CONCAT uses str() — a numeric-looking text value isn't coerced.
        assert evaluate_formula('CONCAT({zip}, " x")', {"zip": "07030"}) == "07030 x"

    def test_none_operand_treated_as_zero(self):
        # A NULL / blank operand is treated as 0 so simple arithmetic "just
        # works" without COALESCE/NUMBER wrapping (no crash, no error).
        val, err = evaluate_formula_verbose("{qty} * {cost}", {"qty": None, "cost": "5"})
        assert err is None and val == 0
        val, err = evaluate_formula_verbose("{qty} * {cost}", {"qty": "", "cost": "5"})
        assert err is None and val == 0
        val, err = evaluate_formula_verbose("{a} + {b}", {"a": None, "b": 3})
        assert err is None and val == 3

    def test_literal_space_preserved_in_concat(self):
        # The " " separator must survive — blank handling only applies to NULLs.
        val, err = evaluate_formula_verbose('{first} + " " + {last}', {"first": "John", "last": "Doe"})
        assert err is None and val == "John Doe"
        # A NULL name part drops out cleanly (no "None" text, no crash).
        val, err = evaluate_formula_verbose('{first} + " " + {last}', {"first": "John", "last": None})
        assert err is None and val == "John "
