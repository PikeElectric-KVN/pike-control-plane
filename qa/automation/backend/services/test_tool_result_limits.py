"""Tool results stay small enough for the model — `agent_loop_service`.

An App Builder turn failed outright with "prompt is too long: 1537419 tokens >
1000000 maximum" after four inspection calls. Every tool result stays in the
turn's message list, and one `query_records` on an invoice processing log
returned each row's invoice PDF as ~890,000 characters of base64. The model
can't read base64 as a document anyway; it only filled the window.

Results now reach the model (and chat history, and run history) with files
described rather than pasted, and capped in size with a hint to narrow the
query.
"""
from __future__ import annotations

import base64
import json

from app.services.agent_loop_service import (
    _TOOL_RESULT_MAX_CHARS, ToolInvocation, _invocation_to_json, _serialize_tool_output,
)

PDF_B64 = base64.b64encode(b"%PDF-1.4\n" + b"\x00scan" * 200_000).decode()  # ~1.3 MB of base64


def _log_rows(n: int) -> dict:
    """What query_records returns for a log table with a PDF column."""
    return {
        "records": [
            {"id": f"r{i}", "invoice_number": "4370492", "status": "Failed",
             "invoice_file": f"data:application/pdf;base64,{PDF_B64}"}
            for i in range(n)
        ],
        "total": n, "returned": n,
    }


def test_files_in_a_tool_result_are_described_not_pasted():
    text = _serialize_tool_output(ToolInvocation("t1", "ai_builder_query_records", {}, output=_log_rows(7)))
    assert PDF_B64[:200] not in text
    assert len(text) < 5_000, f"seven log rows came back as {len(text):,} characters"
    rows = json.loads(text)["records"]
    assert rows[0]["invoice_number"] == "4370492" and rows[0]["status"] == "Failed"
    assert rows[0]["invoice_file"].startswith("[binary data")


def test_a_connector_style_file_dict_is_described_too():
    out = {"attachment": {"filename": "4-370492 FT 186307.pdf", "content_base64": PDF_B64}}
    text = _serialize_tool_output(ToolInvocation("t2", "ai_builder_get_workflow_run", {}, output=out))
    assert PDF_B64[:200] not in text and "4-370492 FT 186307.pdf" in text


def test_an_oversized_result_is_capped_with_a_way_forward():
    rows = {"records": [{"id": i, "notes": "x" * 500} for i in range(2_000)]}  # ~1 MB of real text
    text = _serialize_tool_output(ToolInvocation("t3", "ai_builder_query_records", {}, output=rows))
    assert len(text) < _TOOL_RESULT_MAX_CHARS + 500
    assert "tool result truncated" in text and "smaller `limit`" in text


def test_a_huge_error_is_capped_too():
    text = _serialize_tool_output(ToolInvocation("t4", "x", {}, error="E" * 500_000))
    assert len(text) < _TOOL_RESULT_MAX_CHARS + 500


def test_saved_chat_history_does_not_store_the_file():
    saved = _invocation_to_json(ToolInvocation("t5", "ai_builder_query_records", {}, output=_log_rows(3)))
    assert PDF_B64[:200] not in json.dumps(saved)
    assert saved["output"]["records"][2]["status"] == "Failed"
