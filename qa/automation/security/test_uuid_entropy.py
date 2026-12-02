"""Regression: frontend uuidv4() must use a CSPRNG, never Math.random.

The fixed implementation in frontend/src/utils/defaults.ts:
  1. Prefers crypto.randomUUID() when available.
  2. Falls back to crypto.getRandomValues() (a CSPRNG).
  3. As a last resort, returns a constant placeholder so the failure is
     visible (duplicate UUIDs) rather than silently using Math.random.

This file owns the half of that guard which needs no browser: the source of
`defaults.ts` must not contain a call to `Math.random`, and must still carry
the CSPRNG fallback and the documented placeholder. It is a cheap, exact
check and it runs on every security phase.

The behavioural half — that the ids really are unique and high-entropy, down
both the `randomUUID` and the `getRandomValues` branch — lives in
`qa/automation/e2e/journeys/uuid-entropy.spec.ts`. It needs a real browser's
`crypto` object, and the e2e tier is the only one that has one: the security
phase runs inside the backend's venv, where the *Python* `playwright` package
is not and should not be a dependency. The version that used to live here was
permanently skipped for exactly that reason, and it asserted against an
inlined copy of `uuidv4` pasted into this file — so even when it did run it
measured Chromium's RNG rather than the app's code.
"""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.security


def test_constant_placeholder_uuid_matches_documented_shape():
    """The last-resort placeholder is documented as `'00000000-0000-4000-8000-000000000000'`.
    This guards against future edits silently replacing it with `Math.random()`."""
    from pathlib import Path

    import re as _re

    src = Path(__file__).resolve().parents[3] / "frontend" / "src" / "utils" / "defaults.ts"
    body = src.read_text(encoding="utf-8")

    # Strip line + block comments so docs that *mention* Math.random as the
    # forbidden pattern don't trip the regex below.
    no_block = _re.sub(r"/\*.*?\*/", "", body, flags=_re.DOTALL)
    no_comments = _re.sub(r"//[^\n]*", "", no_block)

    assert not _re.search(r"\bMath\.random\s*\(", no_comments), (
        "defaults.ts must not CALL Math.random — that's exactly the CodeQL "
        "js/insecure-randomness finding this fix addressed."
    )
    assert "getRandomValues" in body, (
        "defaults.ts must use crypto.getRandomValues for its CSPRNG fallback."
    )
    assert "00000000-0000-4000-8000-000000000000" in body, (
        "Last-resort placeholder must be the constant value documented in the fix."
    )
