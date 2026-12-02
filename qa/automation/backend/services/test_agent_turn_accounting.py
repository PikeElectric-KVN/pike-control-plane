"""Token accounting + the paused-turn checkpoint for the AI App Builder chat.

These cover the pure (DB-free) pieces behind the live token counter and the
done/pending card the user gets when a turn runs out of room:

  • `AgentLoopService._account_turn` → folds each Claude turn's usage into the
    LoopResult, tracking cumulative tokens AND the FINAL turn's output (the
    latter is what the truncation check uses, so multi-turn tool loops whose
    cumulative output exceeds the ceiling don't false-trigger).
  • `AgentLoopService._collate_response` → detects whether a turn is the final
    reply or wants another tool round.
  • `AgentLoopService._is_truncated` → a final turn cut off at the output
    ceiling, which pauses the turn instead of erroring.
  • `_split_progress` / `_items_from_tool_calls` / `_format_checkpoint` → the
    wrap-up parser and its fallbacks. These run on model output at the end of
    an already-degraded turn, so they must degrade, never raise.

There is deliberately no "Max Tokens Exceeded" test: `max_tokens` is an output
ceiling, so hitting it means the reply was truncated — the loop now pauses and
hands back progress rather than surfacing an error.
"""
from types import SimpleNamespace

from app.services.agent_loop_service import (
    AgentLoopService,
    LoopResult,
    ToolInvocation,
    _format_checkpoint,
    _items_from_tool_calls,
    _planning_suffix,
    _split_progress,
)


def _resp(input_tokens, output_tokens, stop_reason="end_turn", content=None):
    """A minimal stand-in for an Anthropic Message (usage/stop_reason/content)."""
    return SimpleNamespace(
        usage=SimpleNamespace(input_tokens=input_tokens, output_tokens=output_tokens),
        stop_reason=stop_reason,
        content=content or [],
    )


class TestTurnAccounting:
    def test_final_output_tracks_last_turn_not_cumulative(self):
        r = LoopResult(response_text="")
        AgentLoopService._account_turn(r, _resp(1000, 500, "tool_use"))
        AgentLoopService._account_turn(r, _resp(1200, 300, "end_turn"))
        assert r.input_tokens == 2200          # cumulative input
        assert r.output_tokens == 800          # cumulative output (counter total)
        assert r.final_output_tokens == 300    # last turn only (truncation check)
        assert r.stop_reason == "end_turn"

    def test_handles_missing_usage(self):
        r = LoopResult(response_text="")
        AgentLoopService._account_turn(r, SimpleNamespace(usage=None, stop_reason="end_turn", content=[]))
        assert r.input_tokens == 0 and r.output_tokens == 0 and r.final_output_tokens == 0

    def test_fresh_result_is_complete(self):
        assert LoopResult(response_text="").status == "complete"


class TestIsTruncated:
    def test_final_turn_cut_off_at_ceiling_is_truncated(self):
        r = LoopResult(response_text="")
        AgentLoopService._account_turn(r, _resp(0, 800, "tool_use"))
        AgentLoopService._account_turn(r, _resp(0, 32000, "max_tokens"))
        assert AgentLoopService._is_truncated(r, ["half a sentence"]) is True

    def test_normal_end_turn_is_not_truncated(self):
        r = LoopResult(response_text="")
        AgentLoopService._account_turn(r, _resp(0, 1500, "end_turn"))
        assert AgentLoopService._is_truncated(r, ["all done"]) is False

    def test_multiturn_cumulative_output_does_not_false_trigger(self):
        # Two turns whose outputs sum past a ceiling, but the final turn ended
        # cleanly — truncation is judged on the FINAL turn only.
        r = LoopResult(response_text="")
        AgentLoopService._account_turn(r, _resp(0, 1500, "tool_use"))
        AgentLoopService._account_turn(r, _resp(0, 1500, "end_turn"))
        assert r.output_tokens == 3000
        assert AgentLoopService._is_truncated(r, ["fine"]) is False


class TestSplitProgress:
    def test_well_formed_reply(self):
        done, pending = _split_progress(
            "DONE:\n"
            "- Created the Orders table with 6 fields\n"
            "- Added a Sales page\n"
            "PENDING:\n"
            "- Add the pipeline chart\n"
        )
        assert done == ["Created the Orders table with 6 fields", "Added a Sales page"]
        assert pending == ["Add the pipeline chart"]

    def test_preamble_before_the_first_header_is_ignored(self):
        done, pending = _split_progress(
            "Here's where I got to:\nDONE:\n1. Built the Contacts table\nPENDING:\n2) Link it to Companies"
        )
        assert done == ["Built the Contacts table"]
        assert pending == ["Link it to Companies"]

    def test_items_on_the_header_line_are_kept(self):
        done, pending = _split_progress("DONE: Built the table\nPENDING: Nothing")
        assert done == ["Built the table"]
        assert pending == []

    def test_nothing_is_read_as_an_empty_list(self):
        done, pending = _split_progress("DONE:\n- Built the table\nPENDING:\n- Nothing.")
        assert done == ["Built the table"]
        assert pending == []

    def test_missing_headers_yield_empty_lists(self):
        assert _split_progress("I created a few tables and then stopped.") == ([], [])

    def test_junk_and_empty_input_never_raise(self):
        assert _split_progress("") == ([], [])
        assert _split_progress(None) == ([], [])  # type: ignore[arg-type]
        assert _split_progress("}{ ?? \n\n\n") == ([], [])


class TestItemsFromToolCalls:
    def test_labels_come_from_the_call_arguments(self):
        items = _items_from_tool_calls([
            ToolInvocation("t1", "create_table", {"name": "Orders"}),
            ToolInvocation("t2", "add_field", {"table_name": "Orders"}),
        ])
        assert items == ["create table: Orders", "add field: Orders"]

    def test_failed_calls_are_not_reported_as_done(self):
        items = _items_from_tool_calls([
            ToolInvocation("t1", "create_table", {"name": "Orders"}),
            ToolInvocation("t2", "create_table", {"name": "Broken"}, error="boom"),
        ])
        assert items == ["create table: Orders"]

    def test_repeated_identical_calls_collapse(self):
        items = _items_from_tool_calls([
            ToolInvocation("t1", "add_field", {"table_name": "Orders"}),
            ToolInvocation("t2", "add_field", {"table_name": "Orders"}),
        ])
        assert items == ["add field: Orders"]

    def test_unlabelled_call_falls_back_to_the_tool_name(self):
        assert _items_from_tool_calls([ToolInvocation("t1", "inspect_schema", {})]) == ["inspect schema"]


class TestFormatCheckpoint:
    def test_both_lists_and_the_continue_invitation_are_in_the_text(self):
        r = LoopResult(
            response_text="",
            done_items=["Created the Orders table"],
            pending_items=["Add the pipeline chart"],
        )
        text = _format_checkpoint(r, "hop_limit")
        assert "step limit" in text
        assert "Created the Orders table" in text
        assert "Add the pipeline chart" in text
        # History replay is text-only, so the invitation has to be in the prose.
        assert "continue" in text.lower()

    def test_truncation_reason_reads_differently(self):
        text = _format_checkpoint(LoopResult(response_text=""), "max_tokens")
        assert "too long" in text

    def test_empty_lists_still_produce_a_usable_message(self):
        text = _format_checkpoint(LoopResult(response_text=""), "hop_limit")
        assert text.strip()
        assert "continue" in text.lower()


class TestPlanTurnRequest:
    """Plan mode must not put tool schemas in the request.

    Regression: with `tools` present and `tool_choice: {"type": "none"}`, the
    App Builder — whose prompt opens with "ALWAYS call inspect_schema FIRST" —
    returned an empty text block, i.e. a blank plan card.
    """

    @staticmethod
    def _prepared(tools):
        # A stand-in for `_Prepared`, carrying only the fields
        # `_build_request_kwargs` reads. `builder_model` is the App Builder's
        # per-app model override and must be present even when unset — it is
        # passed positionally into `model_for`, so a namespace missing it fails
        # with AttributeError rather than falling back.
        return SimpleNamespace(
            llm=SimpleNamespace(
                model_for=lambda tier, requested=None, override=None:
                    override or requested or "fallback",
                speaks_anthropic=True,
            ),
            sys_prompt="You are App Builder. ALWAYS call inspect_schema FIRST.",
            anthropic_tools=tools,
            mcp_servers=[],
            attachment_betas=[],
            builder_model=None,
        )

    _TOOLS = [{"name": "inspect_schema"}, {"name": "create_table"}]
    _AGENT = SimpleNamespace(model="claude-sonnet-4-6", max_tokens=0)

    @staticmethod
    def _text(system) -> str:
        """`system` goes out as a block list when it carries a cache
        breakpoint; these tests are about its words."""
        return system if isinstance(system, str) else "".join(b["text"] for b in system)

    def _kwargs(self, plan_only, tools=None, plan_context=None):
        svc = AgentLoopService(None)  # type: ignore[arg-type]
        kwargs, _betas = svc._build_request_kwargs(
            self._prepared(self._TOOLS if tools is None else tools), [], self._AGENT,
            plan_only=plan_only, plan_context=plan_context,
        )
        return kwargs

    def test_plan_turn_sends_no_tools_and_no_tool_choice(self):
        kwargs = self._kwargs(True)
        assert "tools" not in kwargs
        assert "tool_choice" not in kwargs

    def test_plan_turn_keeps_the_base_prompt_and_adds_the_suffix(self):
        system = self._text(self._kwargs(True)["system"])
        assert system.startswith("You are App Builder.")
        assert "PLANNING MODE" in system
        # The tool names survive as capabilities so the plan stays in scope.
        assert "inspect_schema" in system.split("PLANNING MODE")[1]

    def test_auto_turn_is_unchanged(self):
        kwargs = self._kwargs(False)
        assert kwargs["tools"] == self._TOOLS
        assert "tool_choice" not in kwargs
        assert "PLANNING MODE" not in self._text(kwargs["system"])

    def test_suffix_without_tools_is_still_valid(self):
        suffix = _planning_suffix([])
        assert "PLANNING MODE" in suffix
        assert "Only plan things" not in suffix
        assert _planning_suffix(None)

    def test_app_state_is_pasted_in_so_the_plan_is_not_blind(self):
        # Without tools the model can't call inspect_schema, so the loop runs it
        # and hands the result over; the prompt must also forbid the "I can't
        # see the app in planning mode" answer that caused this.
        suffix = _planning_suffix(self._TOOLS, '{"tables":[{"name":"Orders"}]}')
        assert "<app_state>" in suffix
        assert '{"tables":[{"name":"Orders"}]}' in suffix
        assert "unable to see the app" in suffix

    def test_missing_app_state_degrades_to_an_honest_instruction(self):
        suffix = _planning_suffix(self._TOOLS, None)
        assert "<app_state>" not in suffix
        assert "could not be read" in suffix

    def test_plan_context_reaches_the_request(self):
        system = self._text(self._kwargs(True, plan_context='{"tables":[]}')["system"])
        assert "<app_state>" in system


class TestCollateResponse:
    def test_text_only_reply_is_done(self):
        resp = _resp(0, 0, "end_turn", [SimpleNamespace(type="text", text="hello")])
        done, blocks, tool_uses, text_parts = AgentLoopService._collate_response(resp)
        assert done is True
        assert text_parts == ["hello"]
        assert tool_uses == []

    def test_tool_use_is_not_done(self):
        resp = _resp(0, 0, "tool_use", [
            SimpleNamespace(type="tool_use", id="t1", name="create_table", input={"name": "x"}),
        ])
        done, blocks, tool_uses, text_parts = AgentLoopService._collate_response(resp)
        assert done is False
        assert len(tool_uses) == 1
        assert tool_uses[0]["name"] == "create_table"
        assert tool_uses[0]["input"] == {"name": "x"}

    def test_tool_use_stop_reason_but_no_tool_blocks_is_done(self):
        # Defensive: stop_reason says tool_use but no tool_use blocks present.
        resp = _resp(0, 0, "tool_use", [SimpleNamespace(type="text", text="done")])
        done, _blocks, tool_uses, _parts = AgentLoopService._collate_response(resp)
        assert done is True
        assert tool_uses == []
