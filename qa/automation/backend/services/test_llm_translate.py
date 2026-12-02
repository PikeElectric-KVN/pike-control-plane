"""Unit tests for the Anthropic ⇄ OpenAI translation behind Azure AI Foundry.

`app/llm/translate.py` is the whole reason the ~16 Anthropic-shaped call sites
don't need per-provider branches, so it carries the risk. Everything here is
pure — no network, no SDK objects — which is exactly why it's testable:

  • a tools + tool_use + tool_result round trip keeps its pairing and ordering
  • `tool_choice: {"type": "none"}` (the App Builder's plan-only mode) → "none"
  • stop reasons and usage counters map onto the names the callers read
  • a synthetic OpenAI stream produces the content_block_delta / message_delta
    sequence the live token counter in `agent_loop_service` depends on
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.llm import translate


# ── Fakes shaped like the OpenAI SDK's response objects ────────────────────

def _completion(*, content=None, tool_calls=None, finish_reason="stop",
                prompt_tokens=11, completion_tokens=7, model="gpt-4o"):
    message = SimpleNamespace(content=content, tool_calls=tool_calls)
    return SimpleNamespace(
        choices=[SimpleNamespace(message=message, finish_reason=finish_reason)],
        usage=SimpleNamespace(prompt_tokens=prompt_tokens, completion_tokens=completion_tokens),
        model=model,
    )


def _tool_call(call_id: str, name: str, arguments: str):
    return SimpleNamespace(id=call_id, function=SimpleNamespace(name=name, arguments=arguments))


def _chunk(*, content=None, tool_calls=None, finish_reason=None, usage=None, model="gpt-4o"):
    choices = []
    if content is not None or tool_calls is not None or finish_reason is not None:
        delta = SimpleNamespace(content=content, tool_calls=tool_calls)
        choices = [SimpleNamespace(delta=delta, finish_reason=finish_reason)]
    return SimpleNamespace(choices=choices, usage=usage, model=model)


def _delta_tool_call(index: int, *, call_id=None, name=None, arguments=None):
    return SimpleNamespace(
        index=index, id=call_id,
        function=SimpleNamespace(name=name, arguments=arguments),
    )


# ── Requests: Anthropic → OpenAI ───────────────────────────────────────────

def test_system_kwarg_becomes_leading_message():
    out = translate.to_openai_messages([{"role": "user", "content": "hi"}], "You are Pike.")
    assert out[0] == {"role": "system", "content": "You are Pike."}
    assert out[1] == {"role": "user", "content": "hi"}


def test_no_system_message_when_system_is_absent():
    out = translate.to_openai_messages([{"role": "user", "content": "hi"}])
    assert [m["role"] for m in out] == ["user"]


def test_image_block_becomes_a_data_url():
    out = translate.to_openai_messages([{
        "role": "user",
        "content": [
            {"type": "text", "text": "what is this?"},
            {"type": "image", "source": {
                "type": "base64", "media_type": "image/png", "data": "QUJD",
            }},
        ],
    }])
    parts = out[0]["content"]
    assert parts[0] == {"type": "text", "text": "what is this?"}
    assert parts[1]["image_url"]["url"] == "data:image/png;base64,QUJD"


def test_files_api_image_source_is_rejected():
    """Azure has no Files API — a file_id source must fail loudly, not silently
    send a reference the deployment can't resolve."""
    with pytest.raises(translate.UnsupportedContentError):
        translate.to_openai_messages([{
            "role": "user",
            "content": [{"type": "image", "source": {"type": "file", "file_id": "file_x"}}],
        }])


def test_pdf_document_block_is_rejected():
    with pytest.raises(translate.UnsupportedContentError):
        translate.to_openai_messages([{
            "role": "user",
            "content": [{"type": "document", "source": {"type": "base64", "data": "x"}}],
        }])


def test_lone_text_block_is_sent_as_a_plain_string():
    out = translate.to_openai_messages([
        {"role": "user", "content": [{"type": "text", "text": "just text"}]},
    ])
    assert out[0]["content"] == "just text"


def test_tool_round_trip_preserves_pairing_and_order():
    """The agent loop's turn shape: user ask → assistant tool_use → user
    message carrying tool_result blocks *plus* a follow-up question. OpenAI
    wants the tool replies as their own messages, before that follow-up."""
    out = translate.to_openai_messages([
        {"role": "user", "content": "how many orders?"},
        {"role": "assistant", "content": [
            {"type": "text", "text": "Let me look."},
            {"type": "tool_use", "id": "toolu_1", "name": "run_sql",
             "input": {"sql": "select count(*) from orders"}},
        ]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "toolu_1", "content": "42"},
            {"type": "text", "text": "and last month?"},
        ]},
    ])

    assert [m["role"] for m in out] == ["user", "assistant", "tool", "user"]

    assistant = out[1]
    assert assistant["content"] == "Let me look."
    call = assistant["tool_calls"][0]
    assert call["id"] == "toolu_1"
    assert call["type"] == "function"
    assert call["function"]["name"] == "run_sql"
    # Arguments cross the wire as a JSON *string*, not an object.
    assert call["function"]["arguments"] == '{"sql": "select count(*) from orders"}'

    assert out[2] == {"role": "tool", "tool_call_id": "toolu_1", "content": "42"}
    assert out[3] == {"role": "user", "content": "and last month?"}


def test_tool_result_blocks_survive_a_block_list_content():
    out = translate.to_openai_messages([{
        "role": "user",
        "content": [{
            "type": "tool_result", "tool_use_id": "toolu_9",
            "content": [{"type": "text", "text": "row one"}, {"type": "text", "text": "row two"}],
        }],
    }])
    assert out[0]["content"] == "row one\nrow two"


def test_tools_become_openai_function_declarations():
    out = translate.to_openai_tools([{
        "name": "create_table",
        "description": "Create a table",
        "input_schema": {"type": "object", "properties": {"name": {"type": "string"}}},
    }])
    assert out == [{
        "type": "function",
        "function": {
            "name": "create_table",
            "description": "Create a table",
            "parameters": {"type": "object", "properties": {"name": {"type": "string"}}},
        },
    }]


def test_no_tools_is_none_not_an_empty_list():
    # An empty `tools` array is a 400 on some deployments.
    assert translate.to_openai_tools([]) is None
    assert translate.to_openai_tools(None) is None


@pytest.mark.parametrize("anthropic_choice, expected", [
    ({"type": "none"}, "none"),          # App Builder plan-only mode
    ({"type": "auto"}, "auto"),
    ({"type": "any"}, "required"),
    ({"type": "tool", "name": "run_sql"},
     {"type": "function", "function": {"name": "run_sql"}}),
    (None, None),
])
def test_tool_choice_mapping(anthropic_choice, expected):
    assert translate.to_openai_tool_choice(anthropic_choice) == expected


# ── Responses: OpenAI → Anthropic ──────────────────────────────────────────

@pytest.mark.parametrize("finish_reason, expected", [
    ("stop", "end_turn"),
    ("tool_calls", "tool_use"),
    ("function_call", "tool_use"),
    ("length", "max_tokens"),          # the token-limit banner keys off this
    ("content_filter", "end_turn"),
    (None, None),
])
def test_stop_reason_mapping(finish_reason, expected):
    assert translate.map_stop_reason(finish_reason) == expected


def test_completion_becomes_an_anthropic_shaped_message():
    msg = translate.from_openai_completion(_completion(content="Hello there"))
    assert msg.content[0].type == "text"
    assert msg.content[0].text == "Hello there"
    assert msg.stop_reason == "end_turn"
    # prompt/completion → input/output, the names every call site reads.
    assert msg.usage.input_tokens == 11
    assert msg.usage.output_tokens == 7


def test_completion_with_tool_calls_becomes_tool_use_blocks():
    msg = translate.from_openai_completion(_completion(
        content=None,
        tool_calls=[_tool_call("call_1", "create_table", '{"name": "Orders"}')],
        finish_reason="tool_calls",
    ))
    assert msg.stop_reason == "tool_use"
    block = msg.content[0]
    assert (block.type, block.id, block.name) == ("tool_use", "call_1", "create_table")
    # Parsed back into a dict — the loop passes `.input` straight to the handler.
    assert block.input == {"name": "Orders"}


def test_malformed_tool_arguments_degrade_to_an_empty_dict():
    """A truncated argument string must reach the tool handler as `{}` so it can
    report a readable error, rather than exploding the whole turn."""
    msg = translate.from_openai_completion(_completion(
        content=None,
        tool_calls=[_tool_call("call_1", "create_table", '{"name": "Ord')],
        finish_reason="tool_calls",
    ))
    assert msg.content[0].input == {}


def test_empty_completion_still_has_an_indexable_text_block():
    # Several call sites do `response.content[0].text` with no length check.
    msg = translate.from_openai_completion(_completion(content=None))
    assert msg.content[0].text == ""


# ── Streaming ──────────────────────────────────────────────────────────────

def _drain(chunks) -> tuple[list, translate.StreamAccumulator]:
    acc = translate.StreamAccumulator()
    events = [e for chunk in chunks for e in acc.add_chunk(chunk)]
    return events, acc


def test_text_stream_emits_content_block_deltas_then_a_usage_delta():
    events, acc = _drain([
        _chunk(content="Hel"),
        _chunk(content="lo"),
        _chunk(finish_reason="stop"),
        _chunk(usage=SimpleNamespace(prompt_tokens=30, completion_tokens=4)),
    ])

    assert [e.type for e in events] == [
        "content_block_delta", "content_block_delta", "message_delta",
    ]
    assert [e.delta.text for e in events[:2]] == ["Hel", "lo"]
    assert events[-1].usage.output_tokens == 4

    final = acc.final_message()
    assert final.content[0].text == "Hello"
    assert final.stop_reason == "end_turn"
    assert final.usage.input_tokens == 30


def test_tool_argument_deltas_arrive_as_partial_json():
    """The live token counter estimates from tool arguments too, so they must
    stream as `delta.partial_json` exactly like the Anthropic SDK."""
    events, acc = _drain([
        _chunk(tool_calls=[_delta_tool_call(0, call_id="call_1", name="create_table")]),
        _chunk(tool_calls=[_delta_tool_call(0, arguments='{"name":')]),
        _chunk(tool_calls=[_delta_tool_call(0, arguments=' "Orders"}')]),
        _chunk(finish_reason="tool_calls"),
        _chunk(usage=SimpleNamespace(prompt_tokens=50, completion_tokens=12)),
    ])

    # Read them the way the loop does: switch on the event type first.
    json_deltas = [
        e for e in events
        if e.type == "content_block_delta" and e.delta.type == "input_json_delta"
    ]
    assert [e.delta.partial_json for e in json_deltas] == ['{"name":', ' "Orders"}']

    final = acc.final_message()
    assert final.stop_reason == "tool_use"
    block = final.content[0]
    assert (block.type, block.id, block.name) == ("tool_use", "call_1", "create_table")
    assert block.input == {"name": "Orders"}


def test_parallel_tool_calls_are_assembled_by_index_in_order():
    _events, acc = _drain([
        _chunk(tool_calls=[
            _delta_tool_call(0, call_id="call_a", name="list_tables"),
            _delta_tool_call(1, call_id="call_b", name="run_sql"),
        ]),
        _chunk(tool_calls=[_delta_tool_call(1, arguments='{"sql": "select 1"}')]),
        _chunk(tool_calls=[_delta_tool_call(0, arguments="{}")]),
        _chunk(finish_reason="tool_calls"),
    ])

    blocks = acc.final_message().content
    assert [b.name for b in blocks] == ["list_tables", "run_sql"]
    assert blocks[1].input == {"sql": "select 1"}


def test_interleaved_text_and_tool_call_survive_into_the_final_message():
    _events, acc = _drain([
        _chunk(content="Creating that table."),
        _chunk(tool_calls=[_delta_tool_call(0, call_id="call_1", name="create_table",
                                            arguments='{"name": "Orders"}')]),
        _chunk(finish_reason="tool_calls"),
    ])
    blocks = acc.final_message().content
    assert [b.type for b in blocks] == ["text", "tool_use"]
    assert blocks[0].text == "Creating that table."


def test_stream_with_no_content_still_yields_an_indexable_message():
    _events, acc = _drain([_chunk(finish_reason="stop")])
    assert acc.final_message().content[0].text == ""
