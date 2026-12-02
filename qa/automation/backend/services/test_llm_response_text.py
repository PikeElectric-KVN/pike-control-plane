"""Unit tests for `app.llm.response_text`.

Newer Claude models run adaptive thinking by default, so a response's content
often opens with a thinking block (no `.text`) before the text block. Every
single-shot AI call site reads its reply through this helper; indexing
`content[0].text` directly is exactly the AttributeError this guards against.
"""
from __future__ import annotations

from types import SimpleNamespace

from app.llm import response_text


def _message(*blocks):
    return SimpleNamespace(content=list(blocks))


def test_skips_thinking_block_before_text():
    msg = _message(
        SimpleNamespace(type="thinking", thinking="let me reason…"),
        SimpleNamespace(type="text", text='{"intent": "query"}'),
    )
    assert response_text(msg) == '{"intent": "query"}'


def test_joins_multiple_text_blocks_in_order():
    msg = _message(
        SimpleNamespace(type="text", text="A"),
        SimpleNamespace(type="thinking", thinking="…"),
        SimpleNamespace(type="text", text="B"),
    )
    assert response_text(msg) == "AB"


def test_tool_use_blocks_contribute_nothing():
    msg = _message(
        SimpleNamespace(type="tool_use", id="t1", name="search", input={}),
        SimpleNamespace(type="text", text="done"),
    )
    assert response_text(msg) == "done"


def test_empty_and_missing_content_are_empty_string():
    assert response_text(_message()) == ""
    assert response_text(SimpleNamespace(content=None)) == ""
    assert response_text(SimpleNamespace()) == ""


def test_none_text_on_a_text_block_is_tolerated():
    msg = _message(SimpleNamespace(type="text", text=None))
    assert response_text(msg) == ""
