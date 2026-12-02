"""The workflow agent step and files — `app/workflow/actions/agent_action.py`.

A real invoice run (Oracle Fusion attachment → "Extract invoice data") used
813,641 input tokens on a 2-page scan and extracted nothing: the step had no
way to hand the model a document, and it pasted the whole run context — the
PDF's base64 included — into the agent's prompt. The next agent step, which
needed no file at all, paid the same 814k tokens.

These pin both halves: files named in `attachments` reach the model as
document/image blocks, and files never reach the prompt as text.
"""
from __future__ import annotations

import base64
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.workflow.actions import agent_action as agent_mod
from app.workflow.attachments import file_attachments, grounding_context

# A small but real-looking PDF, padded past the blob threshold like a scan.
PDF_BYTES = b"%PDF-1.4\n" + b"\x00scanned-page-bytes" * 400
PDF_B64 = base64.b64encode(PDF_BYTES).decode()
PNG_B64 = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\x00" * 3000).decode()

# What an Oracle-style connector step leaves in the context.
ORACLE_FILE = {
    "filename": "4-370492 FT 186307.pdf",
    "content_type": "application/pdf",
    "content_base64": PDF_B64,
    "attachment_id": "300004288151293",
}


# ── Finding files ────────────────────────────────────────────────────────────


def test_a_connector_style_file_dict_becomes_an_attachment():
    (f,) = file_attachments(ORACLE_FILE)
    assert f == {"name": "4-370492 FT 186307.pdf", "type": "application/pdf", "data": PDF_B64}


def test_a_data_uri_and_bare_base64_are_files_too():
    (uri,) = file_attachments(f"data:image/png;base64,{PNG_B64}")
    assert uri["type"] == "image/png" and uri["data"] == PNG_B64
    (bare,) = file_attachments(PDF_B64, label="scan")
    assert bare["type"] == "application/pdf", "type is read from the bytes when not given"
    assert bare["name"] == "scan"


def test_a_list_of_files_and_non_files():
    files = file_attachments([ORACLE_FILE, {"filename": "x.png", "data": PNG_B64}, {"ok": True}, 42])
    assert [f["name"] for f in files] == ["4-370492 FT 186307.pdf", "x.png"]
    assert file_attachments({"invoice_number": "4370492"}) == []


# ── Keeping files out of the prompt ──────────────────────────────────────────


def test_grounding_context_describes_files_instead_of_pasting_them():
    ctx = {
        "pending": {"invoices": [{"invoice_number_fw": "4370492"}]},
        "attachment": ORACLE_FILE,
        "raw": PDF_B64,
        "note": "short text stays",
    }
    safe = grounding_context(ctx)
    dumped = json.dumps(safe)
    assert PDF_B64[:200] not in dumped
    assert len(dumped) < 1000, f"grounding is {len(dumped)} chars — a file leaked into it"
    assert safe["attachment"]["filename"] == "4-370492 FT 186307.pdf"
    assert "4-370492 FT 186307.pdf" in safe["attachment"]["file"] and "KB" in safe["attachment"]["file"]
    assert safe["raw"].startswith("[binary data")
    assert safe["pending"] == ctx["pending"] and safe["note"] == "short text stays"


# ── The step itself ──────────────────────────────────────────────────────────


def _context():
    return {"_app_id": "app-1", "attachment": ORACLE_FILE,
            "pending": {"invoices": [{"invoice_number_fw": "4370492"}]}}


async def test_raw_model_mode_sends_the_pdf_as_a_document_block():
    calls: list[dict] = []

    async def create(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(content=[SimpleNamespace(type="text", text='{"lines": []}')],
                               usage=SimpleNamespace(input_tokens=2100, output_tokens=40))

    msgs = SimpleNamespace(create=create)
    llm = SimpleNamespace(
        client=SimpleNamespace(messages=msgs, beta=SimpleNamespace(messages=msgs)),
        supports_files_api=True, supports_pdf=True, label="Anthropic", name="Anthropic",
        model_for=lambda *_a, **_k: "fake-model",
    )
    ctx = _context()
    with patch.object(agent_mod, "resolve_llm", AsyncMock(return_value=llm)):
        out = await agent_mod.agent_action(
            {"prompt": "Extract the invoice lines.", "attachments": "{{context.attachment}}",
             "parse_json": True, "result_key": "extracted"},
            {}, ctx, db=None,
        )

    (call,) = calls
    assert "pdfs-2024-09-25" in call.get("betas", []), "inline PDFs go through the PDF beta"
    blocks = call["messages"][0]["content"]
    doc = next(b for b in blocks if b["type"] == "document")
    assert doc["source"] == {"type": "base64", "media_type": "application/pdf", "data": PDF_B64}
    assert any(b["type"] == "text" and b["text"] == "Extract the invoice lines." for b in blocks)
    assert ctx["extracted"] == {"lines": []}
    assert "Attached: 4-370492 FT 186307.pdf (application/pdf" in out["logs"]


async def test_saved_agent_mode_passes_the_file_and_keeps_it_out_of_the_prompt():
    seen: dict = {}

    async def run(self, **kwargs):
        seen.update(kwargs)
        return SimpleNamespace(status="complete", response_text="{}", input_tokens=2100,
                               output_tokens=40, pending_items=[])

    agent = SimpleNamespace(id="ag-1", app_id="app-1", name="Invoice extractor")
    with patch("app.services.agent_service.AgentService.get_agent_with_tools",
               AsyncMock(return_value=(agent, []))), \
         patch("app.services.agent_loop_service.AgentLoopService.run", run):
        await agent_mod.agent_action(
            {"agent_id": "ag-1", "prompt": "Extract.", "attachments": ["attachment"]},
            {"id": "58054"}, _context(), db=None,
        )

    (f,) = seen["attachments"]
    assert f["name"] == "4-370492 FT 186307.pdf" and f["data"] == PDF_B64
    grounding = json.dumps(seen["extra_context"])
    assert PDF_B64[:200] not in grounding, "the file was pasted into the agent's prompt"
    assert len(grounding) < 1500
    assert seen["extra_context"]["pending"]["invoices"][0]["invoice_number_fw"] == "4370492"


async def test_an_attachments_path_that_finds_no_file_fails_the_step():
    """Running on without the file is how the model ended up 'reading' a PDF
    it was never shown."""
    with pytest.raises(RuntimeError) as exc:
        await agent_mod.agent_action(
            {"prompt": "Extract.", "attachments": "{{context.pending}}"}, {}, _context(), db=None,
        )
    assert "'{{context.pending}}' resolved to an object with keys: invoices" in str(exc.value)


# ── Inside a loop: the list being looped over stays out of the grounding ─────

INVOICES = [{"invoice_number_fw": str(4369000 + i), "third_party_vendor_name_fw": "Forrest Brothers",
             "odc_record_number_fw": 57000 + i} for i in range(233)]


async def _saved_agent_grounding(context: dict) -> dict:
    seen: dict = {}

    async def run(self, **kwargs):
        seen.update(kwargs)
        return SimpleNamespace(status="complete", response_text="{}", input_tokens=1,
                               output_tokens=1, pending_items=[])

    agent = SimpleNamespace(id="ag-1", app_id="app-1", name="Invoice extractor")
    with patch("app.services.agent_service.AgentService.get_agent_with_tools",
               AsyncMock(return_value=(agent, []))), \
         patch("app.services.agent_loop_service.AgentLoopService.run", run):
        await agent_mod.agent_action({"agent_id": "ag-1", "prompt": "Extract."}, {}, context, db=None)
    return seen["extra_context"]


async def test_an_agent_in_a_loop_gets_the_item_not_the_whole_list():
    """Each invoice's agent call carried all 233 pending invoices — 110k+
    tokens a call where a 3-invoice test had used 6k."""
    from app.workflow.loop_state import LOOP_STACK_KEY

    pending = {"ok": True, "count": len(INVOICES), "invoices": INVOICES}
    context = {
        "_app_id": "app-1", "pending": pending, "inv": INVOICES[84],
        LOOP_STACK_KEY: [{"loop_step_id": "loop-1", "items": list(INVOICES), "index": 84,
                          "item_var": "inv", "body_step_id": "b", "after_step_id": None}],
    }
    grounding = await _saved_agent_grounding(context)

    assert grounding["inv"] == INVOICES[84], "the invoice in hand is still there"
    assert grounding["pending"]["count"] == 233, "the rest of the step's output is kept"
    assert isinstance(grounding["pending"]["invoices"], str)
    assert "233 items" in grounding["pending"]["invoices"] and "`inv`, item 85 of 233" in grounding["pending"]["invoices"]
    assert len(json.dumps(grounding)) < 2000
    assert context["pending"]["invoices"] is INVOICES, "the run's own context is untouched"


async def test_outside_a_loop_the_grounding_is_unchanged():
    grounding = await _saved_agent_grounding({"_app_id": "app-1", "pending": {"invoices": INVOICES}})
    assert grounding["pending"]["invoices"] == INVOICES


async def test_other_lists_in_a_loop_are_kept():
    from app.workflow.loop_state import LOOP_STACK_KEY

    lines = [{"line": 1}, {"line": 2}]
    grounding = await _saved_agent_grounding({
        "_app_id": "app-1", "extracted": {"lines": lines}, "inv": INVOICES[0],
        LOOP_STACK_KEY: [{"items": INVOICES, "index": 0, "item_var": "inv"}],
    })
    assert grounding["extracted"]["lines"] == lines
