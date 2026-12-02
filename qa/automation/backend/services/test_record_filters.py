"""Tests for the records endpoint's multi-condition `filters` param.

Before this existed, `GET /tables/{id}/records` supported exactly ONE filter
column, matched with a case-sensitive LIKE. That's why the grid could only
send the first non-empty filter. These tests pin the replacement:

  • every condition is ANDed (so filters narrow, never widen),
  • every value is a bound parameter — nothing from the request reaches the
    SQL text, and a column name that could break out is rejected outright,
  • values are compared in the COLUMN's type, not as strings, so "amount >= 9"
    doesn't exclude 10.

`_build_filter_conditions` is pure, so it's tested directly rather than
through a physical table — the SQL it emits is the whole contract.
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest

from app.services.record_service import (
    _FILTER_OPS,
    _build_filter_conditions,
    _coerce_filter_value,
)


def build(filters: list[dict], field_types: dict[str, str] | None = None):
    """Run the builder and hand back (conditions, bound params)."""
    params: dict = {}
    conds = _build_filter_conditions(filters, params, field_types or {})
    return conds, params


class TestInOperator:
    def test_multi_value_in_becomes_one_any_param(self):
        conds, params = build([
            {"col": "status", "op": "in", "values": ["open", "blocked"]},
        ])
        assert conds == ['"status" = ANY(:flt_0)']
        assert params == {"flt_0": ["open", "blocked"]}

    def test_empty_values_is_skipped_not_matched_as_nothing(self):
        """An untouched checklist must not blank the grid."""
        conds, params = build([{"col": "status", "op": "in", "values": []}])
        assert conds == []
        assert params == {}

    def test_in_coerces_to_the_column_type(self):
        conds, params = build(
            [{"col": "amount", "op": "in", "values": ["10", "20"]}],
            {"amount": "number"},
        )
        assert conds == ['"amount" = ANY(:flt_0)']
        assert params["flt_0"] == [Decimal("10"), Decimal("20")]


class TestBetweenOperator:
    def test_date_range_binds_real_dates(self):
        conds, params = build(
            [{"col": "due", "op": "between", "value": "2026-01-01", "value2": "2026-03-31"}],
            {"due": "date"},
        )
        assert conds == ['"due" BETWEEN :flt_0_lo AND :flt_0_hi']
        assert params == {"flt_0_lo": date(2026, 1, 1), "flt_0_hi": date(2026, 3, 31)}

    def test_min_only_degrades_to_gte(self):
        """A half-filled Min/Max is a legitimate one-sided range."""
        conds, params = build(
            [{"col": "amount", "op": "between", "value": "100"}],
            {"amount": "currency"},
        )
        assert conds == ['"amount" >= :flt_0_lo']
        assert params == {"flt_0_lo": Decimal("100")}

    def test_max_only_degrades_to_lte(self):
        conds, params = build(
            [{"col": "amount", "op": "between", "value2": "100"}],
            {"amount": "number"},
        )
        assert conds == ['"amount" <= :flt_0_hi']
        assert params == {"flt_0_hi": Decimal("100")}

    def test_fully_empty_range_is_skipped(self):
        conds, params = build([{"col": "due", "op": "between", "value": "", "value2": ""}])
        assert conds == []
        assert params == {}


class TestContains:
    def test_contains_is_case_insensitive_and_cast(self):
        """ILIKE, not LIKE — the legacy filter_val path was case-sensitive, and
        the CAST lets a text search work on a numeric or date column too."""
        conds, params = build([{"col": "notes", "op": "contains", "value": "Urgent"}])
        assert conds == ['CAST("notes" AS TEXT) ILIKE :flt_0']
        assert params == {"flt_0": "%Urgent%"}


class TestComparisonAndEmptiness:
    @pytest.mark.parametrize("op,sql", [
        ("eq", "="), ("gt", ">"), ("lt", "<"), ("gte", ">="), ("lte", "<="),
    ])
    def test_simple_comparisons(self, op: str, sql: str):
        conds, params = build([{"col": "qty", "op": op, "value": "5"}], {"qty": "number"})
        assert conds == [f'"qty" {sql} :flt_0']
        assert params == {"flt_0": Decimal("5")}

    def test_neq_uses_is_distinct_from_so_nulls_count(self):
        """A NULL row IS "not equal to open" as far as a user is concerned;
        plain `<>` would silently drop it."""
        conds, _ = build([{"col": "status", "op": "neq", "value": "open"}])
        assert conds == ['"status" IS DISTINCT FROM :flt_0']

    def test_is_empty_covers_null_and_blank(self):
        conds, params = build([{"col": "notes", "op": "is_empty"}])
        assert conds == ['("notes" IS NULL OR CAST("notes" AS TEXT) = \'\')']
        assert params == {}

    def test_is_not_empty(self):
        conds, _ = build([{"col": "notes", "op": "is_not_empty"}])
        assert conds == ['("notes" IS NOT NULL AND CAST("notes" AS TEXT) <> \'\')']


class TestMultipleConditions:
    def test_conditions_are_independent_and_and_able(self):
        """Two conditions produce two fragments with distinct param names — the
        caller joins them with AND, so filters narrow rather than widen."""
        conds, params = build(
            [
                {"col": "status", "op": "in", "values": ["open"]},
                {"col": "due", "op": "between", "value": "2026-01-01", "value2": "2026-03-31"},
                {"col": "notes", "op": "contains", "value": "urgent"},
            ],
            {"due": "date"},
        )
        assert len(conds) == 3
        # No param name collides, or one condition would overwrite another's value.
        assert len(params) == len(set(params)) == 4

    def test_unknown_operator_is_dropped_not_interpolated(self):
        conds, params = build([{"col": "status", "op": "; DROP TABLE x", "value": "1"}])
        assert conds == []
        assert params == {}

    def test_operator_vocabulary_is_closed(self):
        """Guards the allow-list: adding an op must be a deliberate edit here,
        since anything in this set reaches the SQL builder."""
        assert _FILTER_OPS == {
            "eq", "neq", "contains", "gt", "lt", "gte", "lte",
            "is_empty", "is_not_empty", "in", "between",
        }

    def test_non_dict_entries_are_ignored(self):
        """Param names are keyed off the list index, so a skipped entry leaves a
        gap rather than shifting the ones after it."""
        conds, params = build(["not-a-condition", None, {"col": "a", "op": "contains", "value": "x"}])
        assert conds == ['CAST("a" AS TEXT) ILIKE :flt_2']
        assert params == {"flt_2": "%x%"}


class TestColumnNameSafety:
    def test_quote_in_column_name_is_rejected(self):
        """Column names are double-quoted into the SQL, so a name carrying a
        double quote is the one thing that could break out. `_validate_col`
        raises; `list_records` turns that into a 400."""
        with pytest.raises(ValueError):
            build([{"col": 'status" OR "1"="1', "op": "eq", "value": "x"}])

    def test_null_byte_in_column_name_is_rejected(self):
        with pytest.raises(ValueError):
            build([{"col": "status\x00", "op": "eq", "value": "x"}])

    def test_column_name_is_always_quoted_and_lowercased(self):
        conds, _ = build([{"col": "Status Code", "op": "eq", "value": "x"}])
        assert conds == ['"status code" = :flt_0']


class TestValueCoercion:
    def test_numbers_become_decimal(self):
        assert _coerce_filter_value("12.5", "currency") == Decimal("12.5")

    def test_datetime_accepts_a_trailing_z(self):
        assert _coerce_filter_value("2026-01-01T00:00:00Z", "datetime") == datetime.fromisoformat(
            "2026-01-01T00:00:00+00:00"
        )

    def test_datetime_local_input_is_truncated_for_a_date_column(self):
        """The browser's `date` input sends Y-M-D, but a `datetime-local` one
        sends a full timestamp — a date column must still accept it."""
        assert _coerce_filter_value("2026-01-01T13:45", "date") == date(2026, 1, 1)

    def test_booleans_accept_the_wire_strings(self):
        assert _coerce_filter_value("true", "boolean") is True
        assert _coerce_filter_value("false", "boolean") is False

    def test_unparseable_value_falls_back_to_the_raw_string(self):
        """Let Postgres reject it with a real error rather than guessing here."""
        assert _coerce_filter_value("not-a-number", "number") == "not-a-number"

    def test_blank_is_none_so_the_condition_is_skipped(self):
        assert _coerce_filter_value("   ", "text") is None
