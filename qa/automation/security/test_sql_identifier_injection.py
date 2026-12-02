"""Regression: provisioning_service identifier validator must reject every DDL injection vector.

Background. Postgres (and the SQL standard) does not allow bind parameters for
identifiers in DDL, so table/column/schema names must be interpolated into
the SQL string. CodeQL flagged this as py/sql-injection. The fix is a strict
regex allowlist (`_BARE_IDENT_RE`, `_QUALIFIED_IDENT_RE`) plus a 128-char cap.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from app.services.provisioning_service import _validate_ident

# _validate_ident raises plain ValueError on bad input (see source comment).
# We alias for readability in the test bodies.
ValidationError = ValueError


_PAYLOAD_FILE = Path(__file__).parent / "payloads" / "sql_identifiers.txt"


def _load_payloads() -> list[str]:
    lines: list[str] = []
    for raw in _PAYLOAD_FILE.read_text(encoding="utf-8").splitlines():
        # Preserve trailing whitespace inside the payload, but skip empty lines and comments.
        if raw.strip() and not raw.lstrip().startswith("#"):
            lines.append(raw)
    return lines


PAYLOADS = _load_payloads()


pytestmark = pytest.mark.security


@pytest.mark.parametrize("payload", PAYLOADS, ids=lambda p: p[:40].replace(" ", "_") or "blank")
def test_validate_ident_rejects_malicious_payload_bare(payload: str):
    """In bare mode, even a single dot is rejected — only `^[A-Za-z_][A-Za-z0-9_]*$`."""
    with pytest.raises(ValidationError):
        _validate_ident(payload, allow_qualified=False, label="column name")


@pytest.mark.parametrize("payload", PAYLOADS, ids=lambda p: p[:40].replace(" ", "_") or "blank")
def test_validate_ident_rejects_malicious_payload_qualified(payload: str):
    """In qualified mode, one optional `schema.name` pair is allowed but any
    two-dot path (`a.b.c`) or any non-word char still must be rejected."""
    with pytest.raises(ValidationError):
        _validate_ident(payload, allow_qualified=True, label="table name")


@pytest.mark.parametrize(
    "ident",
    ["orders", "customers", "_underscore_lead", "col1", "snake_case_name", "App_Schema_2025"],
)
def test_validate_ident_accepts_safe_bare_names(ident: str):
    assert _validate_ident(ident, allow_qualified=False, label="x") == ident


@pytest.mark.parametrize(
    "ident",
    ["app_acme_a1b2c3.customers", "schema.table", "_under.name", "App.Table"],
)
def test_validate_ident_accepts_safe_qualified_names(ident: str):
    assert _validate_ident(ident, allow_qualified=True, label="x") == ident


def test_validate_ident_rejects_overlong_input():
    """Even an otherwise-valid name must be rejected past 128 chars to keep
    the DDL from blowing past Postgres identifier limits."""
    name = "a" + "b" * 200
    with pytest.raises(ValidationError):
        _validate_ident(name, allow_qualified=False, label="overlong")


def test_validate_ident_rejects_empty_and_whitespace():
    for bad in ("", "   ", "\t", "\n"):
        with pytest.raises(ValidationError):
            _validate_ident(bad, allow_qualified=False, label="blank")


def test_validate_ident_rejects_none():
    with pytest.raises((ValidationError, TypeError, AttributeError)):
        _validate_ident(None, allow_qualified=False, label="null")  # type: ignore[arg-type]
