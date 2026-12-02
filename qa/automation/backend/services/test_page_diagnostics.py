"""Runtime errors from a generated page have to reach the next refine.

This is the generator's only feedback channel. Without it every failure — a
host-platform bug, a truncated save, a CSS cascade collision — arrives as the
same undifferentiated "still not working", and the model's only move is to
rewrite code that may well be correct. The tests below pin the properties that
make the channel trustworthy rather than merely present:

  • distinct failures survive; a render loop's repeats collapse to one line
  • entries are CONSUMED by the refine that sees them, so a fixed bug is not
    re-reported against the version that fixed it
  • a target with nothing to say contributes nothing to the prompt
  • the refine prompt actually carries them, and a first build never does
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.services import custom_page_service as cps
from app.services import page_diagnostics as pd


@pytest.fixture(autouse=True)
def _isolate_store():
    """The store is module state; keep tests from leaking into each other."""
    pd._store.clear()
    yield
    pd._store.clear()


def _entry(message: str, level: str = "error", source: str = ""):
    return {"level": level, "message": message, "source": source}


# ── The store ──────────────────────────────────────────────────────────────

def test_distinct_failures_are_kept_and_repeats_are_counted():
    pd.record("app", "sec", [
        _entry("Uncaught TypeError: x is not a function", source="about:srcdoc:412"),
        _entry("reference did not match any employee", level="warn"),
        _entry("Uncaught TypeError: x is not a function"),
        _entry("Uncaught TypeError: x is not a function"),
    ])

    block = pd.prompt_block("app", "sec")

    assert "Uncaught TypeError: x is not a function" in block
    assert "reference did not match any employee" in block
    # Collapsed, not repeated three times — the model needs the distinct
    # failures, not the volume.
    assert block.count("Uncaught TypeError") == 1
    assert "×3" in block


def test_entries_are_consumed_so_a_fix_is_not_re_reported():
    pd.record("app", "sec", [_entry("boom")])

    assert "boom" in pd.prompt_block("app", "sec")
    # The next refine is working on the code the first one produced. Showing it
    # the old failure again would make it "fix" a bug that no longer exists.
    assert pd.prompt_block("app", "sec") == ""


def test_quiet_target_contributes_nothing():
    assert pd.prompt_block("app", "never-reported") == ""
    assert pd.prompt_block("app", None) == ""


def test_targets_do_not_bleed_into_each_other():
    pd.record("app", "sec-a", [_entry("only in A")])
    pd.record("app", "sec-b", [_entry("only in B")])

    assert "only in A" in pd.prompt_block("app", "sec-a")
    assert "only in A" not in pd.prompt_block("app", "sec-b")


def test_blank_messages_are_dropped():
    assert pd.record("app", "sec", [_entry("   "), _entry("")]) == 0
    assert pd.prompt_block("app", "sec") == ""


def test_a_runaway_page_cannot_grow_the_buffer_without_bound():
    pd.record("app", "sec", [_entry(f"error {i}") for i in range(pd.MAX_PER_TARGET * 3)])

    assert len(pd.recent("app", "sec")) == pd.MAX_PER_TARGET
    # The newest are the ones kept — the oldest got evicted.
    assert any(f"error {pd.MAX_PER_TARGET * 3 - 1}" in e["message"] for e in pd.recent("app", "sec"))


# ── The prompt ─────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_refine_prompt_carries_the_diagnostics(monkeypatch):
    svc = _prepared_service(monkeypatch)
    pd.record("app", "sec", [_entry("Uncaught TypeError: chart is undefined")])

    _llm, _system, user = await svc._prepare(
        app_id="app", actor_id="u", prompt="fix the chart",
        current_content={"html": "<div></div>", "css": "", "js": "boot();"},
        variant="section", target_id="sec",
    )

    assert "RUNTIME DIAGNOSTICS" in user
    assert "Uncaught TypeError: chart is undefined" in user
    # The instruction still has to come last — it's what the edit blocks answer.
    assert user.index("RUNTIME DIAGNOSTICS") < user.index("INSTRUCTION:")


@pytest.mark.asyncio
async def test_first_build_has_no_diagnostics_section(monkeypatch):
    svc = _prepared_service(monkeypatch)
    pd.record("app", "sec", [_entry("stale error from a previous page")])

    _llm, _system, user = await svc._prepare(
        app_id="app", actor_id="u", prompt="build me a page",
        current_content=None, variant="section", target_id="sec",
    )

    # There is no "current version" to have failed — pasting errors from
    # whatever used to live here would describe code that no longer exists.
    assert "RUNTIME DIAGNOSTICS" not in user


@pytest.mark.asyncio
async def test_refine_without_a_target_is_unchanged(monkeypatch):
    svc = _prepared_service(monkeypatch)
    pd.record("app", "sec", [_entry("not mine")])

    _llm, _system, user = await svc._prepare(
        app_id="app", actor_id="u", prompt="tweak it",
        current_content={"html": "<div></div>", "css": "", "js": ""},
        variant="section", target_id=None,
    )

    assert "RUNTIME DIAGNOSTICS" not in user


def _prepared_service(monkeypatch):
    """CustomPageService with the provider and schema lookups stubbed — only
    the prompt assembly under test stays live."""
    svc = cps.CustomPageService(db=None)

    async def _resolve_llm(*_a, **_k):
        return SimpleNamespace(client=None, name="Anthropic", model_for=lambda *a, **k: "fake")

    async def _schema(*_a, **_k):
        return "(no tables yet)"

    monkeypatch.setattr(cps, "resolve_llm", _resolve_llm)
    monkeypatch.setattr(svc, "_schema_summary", _schema)
    return svc
