"""Rebuilding an attached HTML app — `app/services/html_app_import.py` plus the
`load_html_dataset` / `create_custom_page(source_import_id=…)` tools.

The feature rests on one mechanical step: splitting a single-file app into its
code and its embedded data, so the data can be moved server-side instead of
being retyped by the model. Most of what can go wrong is in that split — a `]`
inside a string ending the literal early, a config array mistaken for data, a
commented-out array resurrected — so the parser cases come first and need no
database. The rest assert on the database, as `test_ai_builder_handlers.py`
does and for the same reason: the tool's summary is what the model narrates,
the rows are what the user gets.

The fixture is synthetic, modelled on a real generated dashboard (one
`const RECORDS = [...]` literal, Chart.js from a CDN, Google Fonts); the real
file carries employee names and stays out of the repo.
"""
from __future__ import annotations

import base64
import json
import uuid

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

import app.system_tools  # noqa: F401 — importing registers every @register handler
from app.core.errors import ValidationError
from app.models.app import App
from app.models.html_app_import import HtmlAppImport
from app.models.org import Org
from app.models.report import Dashboard
from app.models.table import Table
from app.models.user import User
from app.schemas.app import AppCreate
from app.services import html_app_import
from app.services.app_service import AppService
from app.services.attachment_parser import build_content_with_attachments
from app.services.custom_page_service import CustomPageService
from app.system_tools import registry


# ── Fixture document ─────────────────────────────────────────────────────────

def _rows(n: int = 3, payment: float = 182.27) -> list[dict]:
    rows = []
    for i in range(n):
        rows.append({
            "key": f"INTUNE-{1000 + i}",
            "bu": "Pike Engineering, LLC" if i % 2 else "Pike Electric, LLC",
            "payment": payment if i == 0 else None,
            "papercut": i % 2,
            "leaseEnd": "2027-08-10" if i else None,
            "created": f"2024-12-0{i + 1} 20:27",
            "notes": "Moved from PEX 1/15/2026\nDisposed 4/2026" if i == 0 else None,
        })
    return rows


def _doc(rows: list[dict] | None = None, records_literal: str | None = None) -> str:
    literal = records_literal if records_literal is not None else json.dumps(rows or _rows())
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>Fleet  Dashboard</title>
<script src="https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.0/chart.umd.min.js"></script>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;600&display=swap" rel="stylesheet">
<link rel="icon" href="favicon.ico">
<style>
  :root{{ --amber:#f0a53c; }}
  body{{ margin:0; background:#12161d; }}
</style>
</head>
<body>
<h1>Printer Fleet</h1>
<div id="kpi"></div>
<canvas id="statusChart"></canvas>
<script>
const TODAY = new Date('2026-10-13');
const RECORDS =
{literal};
const STATUS_ORDER = ['Production','Assigned','Disposed'];
const CSV_COLUMNS = [['serial','Serial Number'],['key','Key']];
// const OLD_RECORDS = [{{"a":1,"b":2}},{{"a":3,"b":4}}];
function render(){{
  document.getElementById('kpi').textContent = RECORDS.length;
  new Chart(document.getElementById('statusChart'), {{type:'doughnut', data:{{}}}});
}}
render();
</script>
</body>
</html>"""


# ── Parser (no database) ─────────────────────────────────────────────────────


def test_dataset_literal_is_lifted_out_of_the_code():
    parsed = html_app_import.parse_html_app(_doc())
    assert [d.var for d in parsed.datasets] == ["RECORDS"]
    assert len(parsed.datasets[0].rows) == 3
    assert "const RECORDS =\n/*PIKE_DATASET:RECORDS*/[];" in parsed.js
    assert "INTUNE-1000" not in parsed.js, "row data left in the code would be shipped twice"
    assert "function render()" in parsed.js and "render();" in parsed.js
    assert parsed.title == "Fleet Dashboard"


def test_brackets_quotes_and_comment_markers_inside_strings_do_not_end_the_literal():
    """A naive bracket count stops at the first `]` — here inside a value — and
    either fails to parse or truncates the dataset."""
    rows = [
        {"name": 'Unit ] "A" [x]', "url": "https://example.com/a//b", "note": "/* not a comment */"},
        {"name": "Unit B", "url": "http://x", "note": "it's } fine"},
    ]
    parsed = html_app_import.parse_html_app(_doc(rows))
    assert parsed.datasets[0].rows == rows


def test_js_object_literal_syntax_is_accepted():
    """Generated apps don't always emit JSON: bare keys, single quotes, trailing
    commas and `undefined` are all valid JS and all appear in the wild."""
    literal = """[
      {key: 'K-1', bu: 'Ops', payment: 12.5, active: true, extra: undefined,},
      {key: 'K-2', bu: "Field", payment: .5, active: false, /* note */ extra: null},
    ]"""
    parsed = html_app_import.parse_html_app(_doc(records_literal=literal))
    rows = parsed.datasets[0].rows
    assert rows[0] == {"key": "K-1", "bu": "Ops", "payment": 12.5, "active": True, "extra": None}
    assert rows[1]["payment"] == 0.5


def test_config_arrays_and_commented_out_data_stay_in_the_code():
    parsed = html_app_import.parse_html_app(_doc())
    assert "STATUS_ORDER = ['Production','Assigned','Disposed']" in parsed.js
    assert "CSV_COLUMNS = [['serial','Serial Number'],['key','Key']]" in parsed.js
    assert '// const OLD_RECORDS = [{"a":1,"b":2},{"a":3,"b":4}];' in parsed.js
    assert [d.var for d in parsed.datasets] == ["RECORDS"]


def test_a_literal_with_expressions_is_left_alone():
    """Only pure data is lifted; code that computes its values must keep running."""
    literal = '[{"a": 1, "b": TODAY.getTime()}, {"a": 2, "b": 3}]'
    parsed = html_app_import.parse_html_app(_doc(records_literal=literal))
    assert parsed.datasets == []
    assert "TODAY.getTime()" in parsed.js


def test_json_data_island_becomes_a_dataset():
    doc = _doc().replace(
        "<h1>Printer Fleet</h1>",
        '<h1>Printer Fleet</h1>\n<script type="application/json" id="sites">'
        '[{"code":"MAR","city":"Marietta"},{"code":"CLE","city":"Clearwater"}]</script>',
    )
    parsed = html_app_import.parse_html_app(doc)
    sites = next(d for d in parsed.datasets if d.var == "sites")
    assert sites.rows[1] == {"code": "CLE", "city": "Clearwater"}
    assert 'data-pike-dataset="sites">[]</script>' in parsed.html


def test_cdn_chart_js_is_dropped_and_font_links_are_kept():
    parsed = html_app_import.parse_html_app(_doc())
    assert parsed.libs == ["chartjs"]
    assert "cdnjs.cloudflare.com" not in parsed.html + parsed.js
    assert "fonts.googleapis.com/css2" in parsed.html
    assert "favicon.ico" not in parsed.html
    assert "--amber:#f0a53c" in parsed.css
    assert "<script" not in parsed.html


def test_columns_are_profiled_for_the_agent():
    rows = _rows(4)
    for r in rows:
        r["id"] = r["key"]  # collides with Pike's own id column
    parsed = html_app_import.parse_html_app(_doc(rows))
    ds = parsed.datasets[0]
    cols = {c["key"]: c for c in ds.columns}
    assert cols["leaseEnd"]["field"] == "lease_end" and cols["leaseEnd"]["type"] == "date"
    assert cols["created"]["type"] == "datetime"
    assert cols["payment"]["type"] == "number"
    assert cols["papercut"]["type"] == "bigint" and "0/1 flag" in cols["papercut"]["note"]
    assert cols["notes"]["type"] == "text" and cols["notes"]["note"] == "multi-line"
    assert cols["id"]["field"] == "src_id"
    assert cols["leaseEnd"]["label"] == "Lease End"
    assert ds.key_candidate == "key"


def test_sandbox_incompatibilities_are_reported():
    doc = _doc().replace("render();", "localStorage.setItem('x', 1); alert('hi'); render();")
    warnings = " ".join(html_app_import.parse_html_app(doc).warnings)
    assert "localStorage" in warnings
    assert "alert" in warnings


# ── Database fixtures ────────────────────────────────────────────────────────


@pytest.fixture
async def seeded(db_session: AsyncSession) -> tuple[str, str]:
    uid = uuid.uuid4().hex[:8]
    org = Org(id=str(uuid.uuid4()), name=f"Import Org {uid}", slug=f"import-{uid}")
    user = User(id=str(uuid.uuid4()), email=f"import-{uid}@example.com",
                hashed_password="x", full_name="Import User")
    db_session.add_all([org, user])
    await db_session.flush()
    app_row = await AppService(db_session).create_app(
        org.id, AppCreate(name=f"Import App {uid}"), creator_user_id=user.id
    )
    return app_row.id, user.id


async def _call(db: AsyncSession, tool: str, app_id: str, actor_id: str, **input_data):
    return await registry.dispatch(
        tool_name=f"ai_builder.{tool}", db=db, app_id=app_id, actor_id=actor_id,
        input_data=input_data,
    )


async def _stage(db: AsyncSession, app_id: str, doc: str) -> HtmlAppImport:
    imp, _ = await html_app_import.stage(db, app_id=app_id, name="fleet.html", raw=doc.encode())
    return imp


async def _assets_table(db: AsyncSession, app_id: str, actor_id: str) -> Table:
    """The table an agent would design from the profile — with the types it is
    told to adjust (0/1 flag → boolean, money → decimal)."""
    await _call(
        db, "create_table_with_fields", app_id, actor_id,
        name="printer_assets", display_name="Printer Assets",
        fields=[
            {"name": "key", "field_type": "text"},
            {"name": "bu", "field_type": "text"},
            {"name": "payment", "field_type": "decimal"},
            {"name": "papercut", "field_type": "boolean"},
            {"name": "lease_end", "field_type": "date"},
            {"name": "created", "field_type": "datetime"},
            {"name": "notes", "field_type": "text"},
        ],
    )
    return (await db.execute(
        select(Table).where(
            Table.org_id == select(App.org_id).where(App.id == app_id).scalar_subquery(),
            Table.name == "printer_assets",
        )
    )).scalar_one()


async def _physical_rows(db: AsyncSession, table: Table) -> list[dict]:
    rows = await db.execute(text(f"SELECT * FROM {table.physical_table_name} ORDER BY key"))
    return [dict(r._mapping) for r in rows]


# ── Staging + chat hand-off ──────────────────────────────────────────────────


async def test_reattaching_the_same_file_reuses_the_staged_import(db_session, seeded):
    app_id, _ = seeded
    first = await _stage(db_session, app_id, _doc())
    second = await _stage(db_session, app_id, _doc())
    assert first.id == second.id
    changed = await _stage(db_session, app_id, _doc(_rows(payment=999.0)))
    assert changed.id != first.id


async def test_html_attachment_reaches_the_model_as_code_and_profile_not_truncated_text(
    db_session, seeded
):
    """The old path inlined the first 20,000 characters, which for a real app
    is a slice of its data array and none of its code."""
    app_id, _ = seeded
    rows = _rows(400)
    raw = _doc(rows).encode()
    assert len(raw) > 20_000
    content, betas = await build_content_with_attachments(
        "build this", [{"name": "fleet.html", "type": "text/html",
                        "data": base64.b64encode(raw).decode()}],
        db=db_session, app_id=app_id,
    )
    block = next(b["text"] for b in content if b["type"] == "text" and "HTML app attachment" in b["text"])
    imp = (await db_session.execute(
        select(HtmlAppImport).where(HtmlAppImport.app_id == app_id)
    )).scalars().one()
    assert f"import_id: {imp.id}" in block
    assert "Dataset `RECORDS`: 400 rows" in block
    assert "render();" in block, "the app's code must reach the model in full"
    assert "INTUNE-1399" not in block, "rows past the sample must stay server-side"
    assert betas == []


# ── load_html_dataset ────────────────────────────────────────────────────────


async def test_load_html_dataset_fills_typed_columns(db_session, seeded):
    app_id, actor_id = seeded
    imp = await _stage(db_session, app_id, _doc())
    table = await _assets_table(db_session, app_id, actor_id)

    result = await _call(
        db_session, "load_html_dataset", app_id, actor_id,
        import_id=imp.id, dataset="RECORDS", table_name="Printer Assets", upsert_key="key",
    )
    assert result["rows_written"] == 3
    assert "column_errors" not in result and "skipped_keys" not in result

    rows = await _physical_rows(db_session, table)
    assert [r["key"] for r in rows] == ["INTUNE-1000", "INTUNE-1001", "INTUNE-1002"]
    first = rows[0]
    assert float(first["payment"]) == 182.27
    assert first["papercut"] is False and rows[1]["papercut"] is True
    assert first["lease_end"] is None and str(rows[1]["lease_end"]) == "2027-08-10"
    assert str(first["created"]) == "2024-12-01 20:27:00"
    assert first["notes"].startswith("Moved from PEX")


async def test_reloading_with_an_upsert_key_updates_rows_instead_of_duplicating(db_session, seeded):
    """A newer export of the same app is loaded into the same table: the rows
    it shares with the old one must be updated in place."""
    app_id, actor_id = seeded
    table = await _assets_table(db_session, app_id, actor_id)
    old = await _stage(db_session, app_id, _doc())
    await _call(db_session, "load_html_dataset", app_id, actor_id,
                import_id=old.id, dataset="RECORDS", table_name="printer_assets", upsert_key="key")

    new = await _stage(db_session, app_id, _doc(_rows(4, payment=200.0)))
    result = await _call(db_session, "load_html_dataset", app_id, actor_id,
                         import_id=new.id, dataset="RECORDS", table_name="printer_assets", upsert_key="key")
    assert result["rows_written"] == 4

    rows = await _physical_rows(db_session, table)
    assert len(rows) == 4
    assert float(rows[0]["payment"]) == 200.0


async def test_values_that_do_not_fit_their_field_are_reported_per_column(db_session, seeded):
    app_id, actor_id = seeded
    await _call(
        db_session, "create_table_with_fields", app_id, actor_id,
        name="strict_assets", fields=[
            {"name": "key", "field_type": "text"},
            {"name": "bu", "field_type": "bigint"},
        ],
    )
    imp = await _stage(db_session, app_id, _doc())
    result = await _call(db_session, "load_html_dataset", app_id, actor_id,
                         import_id=imp.id, dataset="RECORDS", table_name="strict_assets")
    assert result["rows_written"] == 3
    assert "bu" in result["column_errors"]
    assert set(result["skipped_keys"]) == {"payment", "papercut", "leaseEnd", "created", "notes"}


async def test_field_map_must_name_real_fields(db_session, seeded):
    app_id, actor_id = seeded
    await _assets_table(db_session, app_id, actor_id)
    imp = await _stage(db_session, app_id, _doc())
    with pytest.raises(ValidationError) as exc:
        await _call(db_session, "load_html_dataset", app_id, actor_id,
                    import_id=imp.id, dataset="RECORDS", table_name="printer_assets",
                    field_map={"bu": "business_unit"})
    assert "business_unit" in exc.value.message


# ── Page tools ───────────────────────────────────────────────────────────────


@pytest.fixture
def captured_generate(monkeypatch):
    """Stand in for the LLM: record what the page tools asked for and hand back
    the code it was given with the placeholder filled, as an edit would."""
    calls: list[dict] = []

    async def fake_generate(self, **kwargs):
        calls.append(kwargs)
        base = kwargs.get("current_content") or {}
        return {
            "html": base.get("html", ""),
            "css": base.get("css", ""),
            "js": (base.get("js") or "").replace(
                "/*PIKE_DATASET:RECORDS*/[]", "[] /* loaded via Pike.queryAll */"),
        }

    monkeypatch.setattr(CustomPageService, "generate", fake_generate)
    return calls


async def test_create_custom_page_from_an_import_starts_from_the_original_code(
    db_session, seeded, captured_generate
):
    app_id, actor_id = seeded
    imp = await _stage(db_session, app_id, _doc())
    await _assets_table(db_session, app_id, actor_id)

    await _call(db_session, "create_custom_page", app_id, actor_id,
                name="Fleet Dashboard", source_import_id=imp.id,
                data_sources=[{"dataset": "RECORDS", "table_name": "Printer Assets"}])

    (call,) = captured_generate
    assert call["variant"] == "import"
    assert call["current_content"] == imp.code
    assert 'table "printer_assets"' in call["prompt"]
    assert "leaseEnd ← lease_end (date)" in call["prompt"]
    assert "papercut ← papercut (boolean)" in call["prompt"]

    page = (await db_session.execute(
        select(Dashboard).where(Dashboard.app_id == app_id, Dashboard.name == "Fleet Dashboard")
    )).scalar_one()
    assert page.custom_content["source"] == {
        "kind": "html_import", "import_id": imp.id, "file": "fleet.html",
    }
    assert "--amber:#f0a53c" in page.custom_content["css"], "the app's own styles must survive"


async def test_refining_an_imported_page_keeps_it_in_import_mode(db_session, seeded, captured_generate):
    """Refined under the ordinary page rules, the model is told to convert the
    page to pk-* components and theme colours — restyling the app the user
    asked to keep."""
    app_id, actor_id = seeded
    imp = await _stage(db_session, app_id, _doc())
    await _assets_table(db_session, app_id, actor_id)
    await _call(db_session, "create_custom_page", app_id, actor_id,
                name="Fleet Dashboard", source_import_id=imp.id,
                data_sources=[{"dataset": "RECORDS", "table_name": "printer_assets"}])

    await _call(db_session, "update_custom_page", app_id, actor_id,
                name="Fleet Dashboard", prompt="make the header amber")
    assert captured_generate[-1]["variant"] == "import"

    page = (await db_session.execute(
        select(Dashboard).where(Dashboard.app_id == app_id, Dashboard.name == "Fleet Dashboard")
    )).scalar_one()
    assert page.custom_content["source"]["kind"] == "html_import"


async def test_an_import_needs_a_table_for_every_dataset(db_session, seeded, captured_generate):
    app_id, actor_id = seeded
    imp = await _stage(db_session, app_id, _doc())
    with pytest.raises(ValidationError) as exc:
        await _call(db_session, "create_custom_page", app_id, actor_id,
                    name="Fleet Dashboard", source_import_id=imp.id)
    assert "RECORDS" in exc.value.message
    assert captured_generate == []
    page = (await db_session.execute(
        select(Dashboard).where(Dashboard.app_id == app_id, Dashboard.name == "Fleet Dashboard")
    )).scalar_one_or_none()
    assert page is None, "a rejected import must not leave an empty page behind"


# ── Follow-ups from the first end-to-end import ──────────────────────────────


async def test_a_turn_with_an_html_app_saves_its_import_reference_in_history(db_session):
    """Plan mode then build mode are two turns, and history replays only the
    saved text. Before this the build turn could not find the import and asked
    for the file again."""
    from collections import deque

    from app.models.agent_chat_message import AgentChatMessage
    from app.services.agent_loop_service import AgentLoopService

    from ..planes import data_for_app
    from .test_agent_loop import (
        _fake_response, _make_user, _seed_app_with_anthropic_key, _text_block, patch_anthropic,
    )
    from .test_agent_shared_history import _make_app_builder

    app_id, _ = await _seed_app_with_anthropic_key(db_session)
    agent = await _make_app_builder(db_session)
    actor_id = await _make_user(db_session)

    patcher, _ = patch_anthropic(deque([_fake_response([_text_block("Here's the plan.")], "end_turn")]))
    with patcher:
        await AgentLoopService(db_session).run(
            agent=agent, tools=[], app_id=app_id, actor_id=actor_id,
            user_input="build app using the html attached",
            attachments=[{"name": "fleet.html", "type": "text/html",
                          "data": base64.b64encode(_doc().encode()).decode()}],
        )

    imp = (await db_session.execute(
        select(HtmlAppImport).where(HtmlAppImport.app_id == app_id)
    )).scalars().one()
    data = await data_for_app(db_session, app_id)
    saved = (await data.execute(
        select(AgentChatMessage.content).where(
            AgentChatMessage.app_id == app_id, AgentChatMessage.role == "user",
        )
    )).scalars().one()
    assert saved.startswith("build app using the html attached")
    assert f"[Attached HTML app: fleet.html — import_id: {imp.id}]" in saved


async def test_inspect_schema_lists_recent_imports_and_marks_imported_pages(
    db_session, seeded, captured_generate
):
    app_id, actor_id = seeded
    imp = await _stage(db_session, app_id, _doc())
    await _assets_table(db_session, app_id, actor_id)
    await _call(db_session, "create_custom_page", app_id, actor_id,
                name="Fleet Dashboard", source_import_id=imp.id,
                data_sources=[{"dataset": "RECORDS", "table_name": "printer_assets"}])

    schema = await _call(db_session, "inspect_schema", app_id, actor_id)
    (listed,) = schema["html_imports"]
    assert listed["import_id"] == imp.id and listed["file"] == "fleet.html"
    (ds,) = listed["datasets"]
    assert ds["name"] == "RECORDS" and ds["rows"] == 3 and ds["key_candidate"] == "key"
    assert {"key": "leaseEnd", "field": "lease_end", "type": "date"} in ds["columns"]
    page = next(p for p in schema["custom_pages"] if p["name"] == "Fleet Dashboard")
    assert page["imported_from"] == "fleet.html"


async def test_audit_counts_a_table_read_only_by_a_custom_page(db_session, seeded, monkeypatch):
    """Every imported app's table is shown only by its custom page. The audit
    used to skip custom pages and call that table unreachable."""
    app_id, actor_id = seeded
    imp = await _stage(db_session, app_id, _doc())
    await _assets_table(db_session, app_id, actor_id)

    async def fake_generate(self, **kwargs):
        base = kwargs["current_content"]
        return {**base, "js": base["js"].replace(
            "/*PIKE_DATASET:RECORDS*/[]", "await Pike.queryAll('printer_assets')")}

    monkeypatch.setattr(CustomPageService, "generate", fake_generate)
    await _call(db_session, "create_custom_page", app_id, actor_id,
                name="Fleet Dashboard", source_import_id=imp.id,
                data_sources=[{"dataset": "RECORDS", "table_name": "printer_assets"}])

    audit = await _call(db_session, "audit_app", app_id, actor_id)
    unreachable = [f["resource"]["name"] for f in audit["findings"] if f["kind"] == "table_unreachable"]
    assert "printer_assets" not in unreachable


def test_import_mode_explains_how_to_adopt_the_app_theme():
    """'Apply the KBase theme' on an imported page must restyle it; without
    this rule import mode preserves the hardcoded colors and nothing changes."""
    from app.services.custom_page_service import _constraints

    rules = _constraints("import")
    assert "ADOPTING THE APP THEME" in rules
    assert "KBase" in rules and "var(--pk-" in rules
