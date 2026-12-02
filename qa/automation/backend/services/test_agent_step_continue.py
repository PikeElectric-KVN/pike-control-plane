"""A workflow agent step that runs out of room — `app/workflow/actions/agent_action.py`.

Prod failed with "Agent paused before finishing: unknown remaining work": the
agent's Max Tokens was 2048, its reply was cut off, and the step gave up with
nothing that said why. Now the step continues the agent (as Continue does in
chat) up to `continue_on_pause` times, and if it still can't finish it fails
naming the limit and the setting that governs it.
"""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.workflow.actions import agent_action as agent_mod


def _paused(reason: str, done=(), pending=()):
    return SimpleNamespace(status="paused", pause_reason=reason, response_text="partial",
                           input_tokens=100, output_tokens=2048,
                           done_items=list(done), pending_items=list(pending))


def _complete(text="all done"):
    return SimpleNamespace(status="complete", pause_reason=None, response_text=text,
                           input_tokens=50, output_tokens=60, done_items=[], pending_items=[])


async def _run_step(results: list, config: dict | None = None, max_tokens: int = 2048):
    calls: list[dict] = []

    async def run(self, **kwargs):
        calls.append(kwargs)
        return results[len(calls) - 1]

    agent = SimpleNamespace(id="ag-1", app_id="app-1", name="Invoice extractor", max_tokens=max_tokens)
    context: dict = {"_app_id": "app-1"}
    with patch("app.services.agent_service.AgentService.get_agent_with_tools",
               AsyncMock(return_value=(agent, []))), \
         patch("app.services.agent_loop_service.AgentLoopService.run", run):
        out = await agent_mod.agent_action(
            {"agent_id": "ag-1", "prompt": "Extract every line.", "result_key": "out", **(config or {})},
            {}, context, db=None,
        )
    return out, calls, context


async def test_a_paused_agent_is_continued_with_what_it_did_and_what_is_left():
    out, calls, context = await _run_step([
        _paused("max_tokens", done=["Read page 1"], pending=["Read page 2"]),
        _complete("lines: 12"),
    ])

    assert len(calls) == 2
    second = calls[1]
    assert second["user_input"].startswith("Continue the previous task — do not redo finished work.")
    assert "- Read page 1" in second["user_input"] and "- Read page 2" in second["user_input"]
    assert [(m.role, m.content) for m in second["prior_history"]] == [
        ("user", "Extract every line."), ("assistant", "partial"),
    ]
    assert context["out"] == "lines: 12"
    assert context["agent_output_tokens"] == 2048 + 60  # both turns count
    assert "Continued 1 time(s)" in out["logs"]


async def test_when_it_still_cannot_finish_the_error_names_the_limit_and_the_fix():
    with pytest.raises(RuntimeError) as exc:
        await _run_step([_paused("max_tokens", pending=["Read page 3"])] * 3)
    msg = str(exc.value)
    assert "Agent 'Invoice extractor' stopped before finishing after 2 automatic continues" in msg
    assert "Max Tokens limit (2048 tokens)" in msg and "Agents page" in msg
    assert "Still to do: Read page 3" in msg
    assert "unknown remaining work" not in msg


async def test_continue_can_be_turned_off_and_the_tool_round_limit_is_named():
    with pytest.raises(RuntimeError) as exc:
        await _run_step([_paused("hop_limit")], {"continue_on_pause": 0})
    msg = str(exc.value)
    assert "stopped before finishing: it used all" in msg and "tool rounds" in msg
    assert "Still to do: the agent did not say" in msg


async def test_continues_are_capped():
    calls: list = []

    async def run(self, **kwargs):
        calls.append(kwargs)
        return _paused("max_tokens")

    agent = SimpleNamespace(id="ag-1", app_id="app-1", name="X", max_tokens=0)
    with patch("app.services.agent_service.AgentService.get_agent_with_tools",
               AsyncMock(return_value=(agent, []))), \
         patch("app.services.agent_loop_service.AgentLoopService.run", run), \
         pytest.raises(RuntimeError) as exc:
        await agent_mod.agent_action({"agent_id": "ag-1", "prompt": "p", "continue_on_pause": 99},
                                     {}, {"_app_id": "app-1"}, db=None)
    assert len(calls) == 6  # the run plus at most 5 continues
    assert "(32000 tokens)" in str(exc.value)  # no explicit Max Tokens → the shared ceiling
