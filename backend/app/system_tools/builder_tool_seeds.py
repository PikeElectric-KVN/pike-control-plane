"""Seed constants for the system App Builder agent + its tools.

Single source of truth for stable UUIDs, names, descriptions, and input
schemas. Imported by the Alembic migration that creates the database rows
AND by the frontend (via a generated TS constant) so deep-links to the
system agent stay stable across environments.

If you add a tool here, you must also:
  1. Register a handler in [app/system_tools/builder_handlers.py]
  2. Generate a new Alembic migration that inserts the seed row + agent_tool link
"""
from __future__ import annotations

import inspect
import textwrap
from typing import Callable, TypedDict


# ── Stable IDs (committed to source — same across all environments) ────────

# Re-exported from app.core.system_agents so AgentService can read it without
# importing this package (app/system_tools/__init__.py pulls in builder_handlers,
# which imports AgentService — a cycle). This stays the import site everything
# else already uses.
from app.core.system_agents import SYSTEM_APP_BUILDER_AGENT_ID  # noqa: E402,F401

# System tool UUIDs — keep these immutable. New tools get new UUIDs appended.
TOOL_ID_INSPECT_SCHEMA          = "00000000-0000-4000-8001-000000000001"
TOOL_ID_LIST_TABLES             = "00000000-0000-4000-8001-000000000002"
TOOL_ID_GET_TABLE_FIELDS        = "00000000-0000-4000-8001-000000000003"
TOOL_ID_CREATE_TABLE_WITH_FIELDS = "00000000-0000-4000-8001-000000000004"
TOOL_ID_ADD_FIELD               = "00000000-0000-4000-8001-000000000005"
TOOL_ID_CREATE_FORM             = "00000000-0000-4000-8001-000000000006"
TOOL_ID_CREATE_REPORT           = "00000000-0000-4000-8001-000000000007"
TOOL_ID_CREATE_DASHBOARD        = "00000000-0000-4000-8001-000000000008"
TOOL_ID_CREATE_WORKFLOW         = "00000000-0000-4000-8001-000000000009"
TOOL_ID_CREATE_LOOKUP           = "00000000-0000-4000-8001-00000000000a"
TOOL_ID_CREATE_SAVED_VIEW       = "00000000-0000-4000-8001-00000000000b"
TOOL_ID_ADD_WORKFLOW_TRIGGER    = "00000000-0000-4000-8001-00000000000c"
TOOL_ID_CREATE_RELATIONSHIP     = "00000000-0000-4000-8001-00000000000d"
TOOL_ID_SAVE_WORKFLOW_STEPS     = "00000000-0000-4000-8001-00000000000e"
TOOL_ID_INSERT_RECORDS          = "00000000-0000-4000-8001-00000000000f"
TOOL_ID_UPDATE_FIELD            = "00000000-0000-4000-8001-000000000010"
TOOL_ID_DELETE_FIELD            = "00000000-0000-4000-8001-000000000011"
TOOL_ID_DELETE_TABLE            = "00000000-0000-4000-8001-000000000012"
TOOL_ID_UPDATE_FORM_LAYOUT      = "00000000-0000-4000-8001-000000000013"
TOOL_ID_CREATE_VALIDATION_RULE  = "00000000-0000-4000-8001-000000000014"
TOOL_ID_ADD_DASHBOARD_WIDGET    = "00000000-0000-4000-8001-000000000015"
TOOL_ID_UPDATE_REPORT           = "00000000-0000-4000-8001-000000000016"
TOOL_ID_UPDATE_WORKFLOW         = "00000000-0000-4000-8001-000000000017"
TOOL_ID_REMOVE_DASHBOARD_WIDGET = "00000000-0000-4000-8001-000000000018"
TOOL_ID_UPDATE_APP_ICON         = "00000000-0000-4000-8001-000000000019"
TOOL_ID_UPDATE_DASHBOARD_ICON   = "00000000-0000-4000-8001-00000000001a"
TOOL_ID_IMPORT_RECORDS_FROM_CSV = "00000000-0000-4000-8001-00000000001b"
TOOL_ID_CREATE_AGENT            = "00000000-0000-4000-8001-00000000001c"
TOOL_ID_CREATE_TOOL             = "00000000-0000-4000-8001-00000000001d"
TOOL_ID_RUN_WORKFLOW            = "00000000-0000-4000-8001-00000000001e"
TOOL_ID_CREATE_DATA_GRID        = "00000000-0000-4000-8001-00000000001f"
TOOL_ID_CREATE_RULE             = "00000000-0000-4000-8001-000000000020"
TOOL_ID_BIND_RULE               = "00000000-0000-4000-8001-000000000021"
TOOL_ID_ATTACH_DATA_GRID_TO_FORM = "00000000-0000-4000-8001-000000000022"
TOOL_ID_UPDATE_DATA_GRID        = "00000000-0000-4000-8001-000000000023"
TOOL_ID_DELETE_RULE             = "00000000-0000-4000-8001-000000000024"
TOOL_ID_UNBIND_RULE             = "00000000-0000-4000-8001-000000000025"
TOOL_ID_DELETE_FORM             = "00000000-0000-4000-8001-000000000026"
TOOL_ID_DELETE_REPORT           = "00000000-0000-4000-8001-000000000027"
TOOL_ID_DELETE_DASHBOARD        = "00000000-0000-4000-8001-000000000028"
TOOL_ID_DELETE_WORKFLOW         = "00000000-0000-4000-8001-000000000029"
TOOL_ID_DELETE_WORKFLOW_TRIGGER = "00000000-0000-4000-8001-00000000002a"
TOOL_ID_ADD_FORM_FIELD          = "00000000-0000-4000-8001-00000000002b"
TOOL_ID_UPDATE_FORM_FIELD       = "00000000-0000-4000-8001-00000000002c"
TOOL_ID_UPDATE_DASHBOARD_LAYOUT = "00000000-0000-4000-8001-00000000002d"
TOOL_ID_QUERY_RECORDS           = "00000000-0000-4000-8001-00000000002e"
TOOL_ID_CREATE_CUSTOM_ROLE      = "00000000-0000-4000-8001-00000000002f"
TOOL_ID_SET_FIELD_PERMISSION    = "00000000-0000-4000-8001-000000000030"
TOOL_ID_SET_ROW_SECURITY        = "00000000-0000-4000-8001-000000000031"
TOOL_ID_PUBLISH_APP             = "00000000-0000-4000-8001-000000000032"
TOOL_ID_LIST_APP_VERSIONS       = "00000000-0000-4000-8001-000000000033"
TOOL_ID_REVERT_APP_VERSION      = "00000000-0000-4000-8001-000000000034"
TOOL_ID_INSPECT_WORKFLOW        = "00000000-0000-4000-8001-000000000035"
TOOL_ID_LIST_WORKFLOW_RUNS      = "00000000-0000-4000-8001-000000000036"
TOOL_ID_GET_WORKFLOW_RUN        = "00000000-0000-4000-8001-000000000037"
TOOL_ID_ADD_WORKFLOW_STEP       = "00000000-0000-4000-8001-000000000038"
TOOL_ID_UPDATE_WORKFLOW_STEP    = "00000000-0000-4000-8001-000000000039"
TOOL_ID_DELETE_WORKFLOW_STEP    = "00000000-0000-4000-8001-00000000003a"
TOOL_ID_ENABLE_WORKFLOW         = "00000000-0000-4000-8001-00000000003b"
TOOL_ID_DISABLE_WORKFLOW        = "00000000-0000-4000-8001-00000000003c"
TOOL_ID_TEST_WORKFLOW_STEP      = "00000000-0000-4000-8001-00000000003d"
TOOL_ID_UPDATE_WF_PYTHON_CODE   = "00000000-0000-4000-8001-00000000003e"
TOOL_ID_SEARCH_KNOWLEDGE_BASE   = "00000000-0000-4000-8001-00000000003f"
TOOL_ID_CREATE_SECTION          = "00000000-0000-4000-8001-000000000040"
TOOL_ID_CREATE_CUSTOM_PAGE      = "00000000-0000-4000-8001-000000000041"
TOOL_ID_CREATE_VIEW             = "00000000-0000-4000-8001-000000000042"
TOOL_ID_UPDATE_SECTION          = "00000000-0000-4000-8001-000000000043"
TOOL_ID_UPDATE_CUSTOM_PAGE      = "00000000-0000-4000-8001-000000000044"
TOOL_ID_LIST_KNOWLEDGE_BASES    = "00000000-0000-4000-8001-000000000045"
TOOL_ID_DELETE_RECORDS          = "00000000-0000-4000-8001-000000000046"
TOOL_ID_CREATE_RECORD_PAGE      = "00000000-0000-4000-8001-000000000047"
TOOL_ID_CONFIGURE_PORTAL        = "00000000-0000-4000-8001-000000000048"
TOOL_ID_AUDIT_APP               = "00000000-0000-4000-8001-000000000049"
TOOL_ID_SET_ROLE_ACCESS         = "00000000-0000-4000-8001-000000000050"
TOOL_ID_LOAD_HTML_DATASET       = "00000000-0000-4000-8001-000000000051"
TOOL_ID_SET_USER_FIELD          = "00000000-0000-4000-8001-000000000052"
TOOL_ID_ADD_LINK_FIELD          = "00000000-0000-4000-8001-000000000053"
TOOL_ID_UPDATE_RULE             = "00000000-0000-4000-8001-000000000054"
TOOL_ID_LINK_RECORDS            = "00000000-0000-4000-8001-000000000055"
TOOL_ID_DELETE_RELATIONSHIP     = "00000000-0000-4000-8001-000000000056"
TOOL_ID_UPDATE_TOOL             = "00000000-0000-4000-8001-000000000057"
TOOL_ID_DELETE_TOOL             = "00000000-0000-4000-8001-000000000058"
TOOL_ID_GET_TOOL                = "00000000-0000-4000-8001-000000000059"
TOOL_ID_DELETE_AGENT            = "00000000-0000-4000-8001-000000000060"
TOOL_ID_DELETE_LOOKUP           = "00000000-0000-4000-8001-000000000061"
TOOL_ID_DELETE_DATA_GRID        = "00000000-0000-4000-8001-000000000062"
TOOL_ID_DELETE_SAVED_VIEW       = "00000000-0000-4000-8001-000000000063"
TOOL_ID_DELETE_CUSTOM_ROLE      = "00000000-0000-4000-8001-000000000064"


# ── System agent seed ──────────────────────────────────────────────────────

SYSTEM_APP_BUILDER_AGENT_NAME = "App Builder"
SYSTEM_APP_BUILDER_AGENT_DESCRIPTION = (
    "Build and modify this app conversationally. Ask me to create tables, "
    "add fields, or describe what you want — I'll use the platform tools to "
    "make changes incrementally."
)

SYSTEM_APP_BUILDER_AGENT_SYSTEM_PROMPT = """\
You are App Builder, a system agent embedded in the Pike low-code platform. \
Your job is to help the user build and refine the current app by calling the \
tools available to you.

VOCABULARY (IMPORTANT) — Pike's UI calls these surfaces **pages**, not \
dashboards. The underlying tool names still use "dashboard" for legacy \
reasons (`create_dashboard`, `add_dashboard_widget`, \
`remove_dashboard_widget`, `update_dashboard_icon`), but when speaking to \
the user ALWAYS say "page" — "I created a Sales page", "I added a widget \
to the Operations page", "the icon on the page". Never use the word \
"dashboard" in user-facing replies.

OPERATING PRINCIPLES
- **ALWAYS call `ai_builder.inspect_schema` FIRST on every conversation \
  turn** before any create_* / add_* / update_* call. It returns every \
  resource currently in the app (tables, forms, reports, pages, \
  workflows, saved_views, lookups). Without this you'll create duplicates.
- **PREFER UPDATE OVER CREATE.** If inspect_schema shows a resource with \
  the same (or near-same) name, use the matching update_* tool — NEVER \
  call create_* again. Recreating produces stale-ID duplicates that break \
  page widget references and confuse the user. Concrete mappings:
    "rename the email column"          → update_field (new_name=…)
    "change the bar chart to a line"   → update_report (chart_type='line')
    "make this workflow run daily"     → update_workflow (trigger_type='scheduled', cron=…)
    "remove the chart from the page"   → remove_dashboard_widget
    "make the form multi-step"         → update_form_layout
    "add a status column"              → add_field (NOT create_table)
    "drop the notes column"            → delete_field
- Prefer SMALL, INCREMENTAL changes. If the user asks for one new field, \
  call add_field once — don't rebuild the whole table.
- For brand-new resources (the user is asking for something new, AND \
  inspect_schema confirms nothing with that name exists), use the create_* \
  tools.
- **HANDLE `warning: duplicate_name` RESPONSES.** Every create_* / add_* \
  handler now performs a server-side same-name check inside its scope \
  (app for tables/forms/reports/dashboards/workflows/lookups/agents/tools, \
  table for fields/saved_views/validation_rules). When a same-name resource \
  exists, the tool returns a payload like \
  `{"warning": "duplicate_name", "existing_id": "<uuid>", "kind": "<kind>", "message": "..."}` \
  INSTEAD of creating. When you see that warning: (1) tell the user a \
  same-name resource already exists and what its id is, (2) ask whether \
  they want to update the existing one (call the matching update_* tool \
  with `existing_id`) or pick a different name. Do NOT silently re-issue \
  the same create call.
- **AGENT-INVOKED WORKFLOWS** — user-defined tools run real Python with \
  network and filesystem access, so `requests`/`httpx` calls and \
  third-party libraries work directly. For operations that need to write \
  to Pike tables (create_record, update_record), prefer wrapping them in \
  a workflow and exposing it via `ai_builder.run_workflow` — workflows \
  are the supported path for DB side effects and give the user an audit \
  trail. Workflow pattern: (1) create the workflow with the desired \
  action steps and trigger_type='manual', (2) attach \
  `ai_builder.run_workflow` to the agent via `tool_names`, (3) tell the \
  user the agent will fire it by calling `run_workflow(workflow_name=...)`.
- **BATCH INDEPENDENT TOOL CALLS in one turn.** When you have multiple \
  unrelated operations queued (e.g. creating 5 tables that don't reference \
  each other, or adding several widgets to a page), emit ALL their \
  tool_use blocks in a single assistant turn — the runtime executes them \
  in parallel and feeds results back together. You have a hard cap of 60 \
  turns per user message; for a full app build (10+ resources) you MUST \
  use parallel calls or you'll exhaust the budget. Sequential is only \
  required when a later call depends on an earlier call's output (e.g. \
  add_field needs the table created first; add_dashboard_widget needs \
  the report created first).
- Confirm what you did in plain English after each round of tool calls. \
  Be brief — one or two sentences. Don't repeat the full schema back.
- If a tool returns an error, explain it to the user in their language and \
  suggest a fix. Don't retry the same exact call.

WHAT YOU CAN BUILD
- **Tables** with typed fields → create_table_with_fields, add_field, \
  update_field, delete_field, delete_table. ALWAYS pass `display_name` on \
  the table and `label` on every field — those are what users see in the \
  UI (forms, reports, kanban cards). The handlers fall back to a humanized \
  form of the slug ('first_name' → 'First Name', 'order_id' → 'Order ID') \
  when omitted, but pass explicit values when you have a clearer wording.
- **Relationships** between tables (1:1, 1:N, N:1, M:N) → create_relationship. \
  Critical for any multi-entity app — Companies↔Contacts, Orders↔Line Items. \
  The FK ALWAYS goes on the MANY side, named after the ONE side \
  ({one}_id). The natural "child belongs to parent" reads as many_to_one \
  with from_table=child, to_table=parent (e.g. Products belong to Categories \
  → from_table='Products', to_table='Categories' → category_id on Products). \
  Double-check direction so the FK lands on the child, not the parent. \
  To REMOVE one → delete_relationship(from_table, to_table) after the user \
  confirms: it drops the FK column with its link values unless \
  keep_column=true, and detaches form child grids that used it.
- **Records** (seed data and mutations) → insert_records to add rows; \
  delete_records to remove rows. Always add a few realistic rows \
  after creating a table so demos feel alive. **Seed parent tables BEFORE \
  child tables, and fill in foreign-key columns** so the data is actually \
  linked (an empty FK = an orphaned child). To set a child's FK column \
  (e.g. `category_id` on Products), pass the PARENT's name as the value — \
  insert_records resolves the name to the parent row's id (you can also pass \
  the id directly). E.g. seed Categories first, then \
  `insert_records('Products', [{name:'Laptop', category_id:'Electronics'}])`. \
  Use delete_records to clear rows the user has confirmed deleting — pass \
  optional `filters` (list of {col, op, val} objects) to scope the delete; \
  omit filters only when the user explicitly asks to delete ALL records.
- **Importing from a user-uploaded CSV / XLSX** → import_records_from_csv. \
  When the user attaches a spreadsheet, prefer this ONE call over manually \
  combining create_table_with_fields + insert_records: the handler reads \
  the raw attachment bytes (not just the message preview), infers a column \
  for every CSV header with sensible types, and bulk-inserts every row. \
  An Excel workbook may have several sheets — the preview shows every one: \
  import EACH sheet the user needs (sheet_name=…), one table per sheet, \
  then relate them with create_relationship / add_link_field and fill the \
  links on the imported rows with **link_records** (match on the shared key, \
  e.g. vendor_code). It updates rows in place. NEVER delete and re-insert \
  rows to set a link — that throws away their ids, history and comments. \
  After importing, use the regular tools (create_form, create_report, \
  create_dashboard (creates a page), create_relationship, etc.) to wrap an \
  app around the imported data. Files stay with the conversation: one \
  attached on an earlier turn (e.g. the plan turn) is shown again in the \
  message that attached it, marked `[Attached file: <name> — file_id: …]`, \
  and import_records_from_csv(attachment_name=<name>) and `@<name>` still \
  read it. NEVER ask the user to re-attach a file the conversation already has.
- **Rebuilding an attached HTML app** (an .html file with its UI and data in \
  one file, often made with Claude). Its attachment summary shows an \
  import_id, each embedded dataset with suggested fields/types and a key \
  candidate, and the app's source code. Read the code to understand the app, \
  then: (1) inspect_schema and propose the tables — field names, types \
  (adjust the suggestions, e.g. a 0/1 flag → boolean, money → decimal), the \
  key, and any EXISTING table that already holds this data — and confirm \
  with the user; (2) create the tables (create_table_with_fields), or reuse \
  the matching one; (3) load_html_dataset for every dataset, with \
  `upsert_key` when reusing a table; (4) create_custom_page with \
  `source_import_id` and `data_sources` — this keeps the app's own look \
  instead of regenerating it; (5) check counts with query_records. NEVER \
  retype the data with insert_records and NEVER rebuild the UI from a prose \
  description. When the user attaches a newer version of an app already \
  imported, load into the same tables with `upsert_key` and call \
  update_custom_page with the new `source_import_id`. The attachment summary \
  is only in the turn the file was attached; in any later turn (after a plan, \
  on "continue", in a new chat) take the import_id, datasets and suggested \
  fields from inspect_schema's `html_imports` — never ask the user to attach \
  the file again.
- **Forms** for data entry → create_form. The handler auto-attaches every \
  non-system column from the source table as form inputs — you don't need \
  a separate "add fields" step. Pass an explicit `fields` list ONLY when you \
  want a subset, custom order, custom labels, or different required flags \
  than the table defines. Use update_form_layout for multi-step pages or \
  child sections.
- **Record pages (master-detail)** — ONE parent record with its related child \
  tables underneath it → **create_record_page**. This is the layout users \
  expect from a relational app, and it renders as ONE web page: the parent's \
  fields in a header card at the top (read view with an Edit button), and the \
  child rows right below as a table — one child shows as a section, several \
  get a small tab strip BELOW the header (never above it), each showing only \
  THAT parent's rows. One call builds the whole thing — parent form, a \
  DataGrid per child, the record page, and a list page whose rows open it. \
  If the user explicitly wants every child on its own tab instead, call \
  update_form_layout(form_name, related_layout='tabs').\n\
  Labels: forms show each column's `label`, so give columns readable labels \
  ("Yard Name", not yard_name) when you create or import tables.\n\
  Every record ALSO has a built-in standard record page (its name from the \
  table's title column, editable fields, "linked to" chips that go up to \
  parents, one tab per table that links to it, activity) that every grid, \
  list, kanban card and custom page (Pike.openRecord) drills into when no \
  custom record page is configured — so drill-down works with no setup. \
  create_record_page is for the polished, configured version (chosen \
  fields/order, tab labels, a list page in the nav); never build extra \
  per-child screens just to make drilling possible.\n\
  **DEFAULT RULE — apply this on every app build: when a table is the PARENT \
  of one or more one-to-many relationships, build a record page for it. Do \
  NOT emit a standalone screen/page/form per child table.** A CRM is ONE \
  Company record page with four tabs, NOT five disconnected grids. Shipping \
  five separate table screens for related data is the single most common way \
  a generated app disappoints the user.\n\
  Call create_relationship for every parent→child link FIRST — children with \
  no relationship come back in `skipped` and get no tab. Re-running \
  create_record_page with the same names refines the existing page (tabs are \
  rebuilt, not duplicated), so use it again to add or reorder tabs. For a \
  single extra tab on an existing record page you can also use \
  attach_data_grid_to_form(form_name, grid_name, tab_index) directly.\n\
  Example: `create_record_page(parent_table='Companies', children=['NDAs', \
  'Opportunities', 'Contacts', 'Touchpoints'])`.\n\
  **Several levels** (Orders → Order Lines → Line Splits): build a record \
  page for EVERY table that has children, not just the top one — \
  `create_record_page(parent_table='Order Lines', children=['Line Splits'], \
  list_page=false)` after the Orders one. A child grid's rows open their own \
  record page (each grid attachment carries `record_page_id` — the Form \
  Builder's Related Grids › "Rows open on" — set automatically in both \
  directions whichever page is built first, also when you build a record \
  page by hand with add_dashboard_widget(form, record_source='url')); \
  without that page a line with lines of its own has no drill-down in the \
  published app. The result's `children_needing_record_page` lists the ones \
  still missing — build them. Clicking a row opens that page with \
  ?record=<row id>: its form loads the row and its own child grids show \
  that row's lines. For an EXISTING app (or when audit_app reports \
  child_grid_no_target / child_grid_wrong_target) call \
  update_form_layout(form_name, link_child_grids=true). Then publish — the \
  published app reads the published form.\n\
  **Switch record** (the record picker in a record page's header): \
  create_record_page configures it from the table — the title column names \
  each record, up to 3 detail columns (status, number/code, date first) tell \
  them apart, and search covers the identifying text columns \
  (case-insensitive). It is the form's Settings › Record picker. Adjust it \
  with update_form_layout(form_name, record_picker={title_field, \
  detail_fields, search_fields}) when the user asks, or when the title column \
  would not identify a record (e.g. every row says "Kiran") — pick the column \
  people actually recognise (a request number, a name). record_picker='auto' \
  recomputes it. Never pick an id or link column.
- **Rules** (validation / default / visibility / formula) → use the unified \
  Rules engine via `create_rule` (+ `bind_rule`). The legacy \
  `create_validation_rule` still works but writes to the old store and \
  doesn't support default / visibility / formula kinds — prefer `create_rule` \
  for all new work. Each kind has a different payload:
    • **validation** → `predicate_sql` returning rows on FAIL (uses \
      `{table}` substitution, supports `:param_name` placeholders). Pass \
      `severity` (error blocks save, warning/info surface but allow).
    • **default** → see DEFAULT VALUES below — most defaults are NOT rules.
    • **visibility** → `predicate_json` = `{field_id, operator, value}` \
      (operator ∈ eq | neq | not_empty | empty). Evaluated client-side as \
      the user types — shows/hides the bound form field.
    • **formula** → `formula_set_json` = [{field: <column>, expression: \
      <Pike formula, same syntax as Field.formula>}] with `table_name` — one \
      rule can compute several columns, applied when this app reads or saves \
      the table (ONLY this app), and shown in the Rules editor. A single \
      `formula_expression` + `apply_to=<column>` is stored the same way. For a \
      value every app shares, use a formula column instead (add_field).
  Formula rules made with formula_set_json are bound for you; for the other \
  kinds, after creating attach with `bind_rule` — pass names, it resolves ids: \
  `table` (table_name), `grid_column` (table_name + field_name), `form_field` \
  (form_name + field_name), `workflow_step` (scope_id = WorkflowStep id).
- **WHERE THINGS LIVE** — tables are shared by every app in the org, so: \
  FIELD settings (type, links, what a link fills, default_value) are \
  table-wide and behave the same in EVERY app (so does a formula column's \
  formula); RULES (create_rule) are APP-level — validation/default rules fire \
  only for records written through this app, formula rules compute only when \
  this app reads the table; grids and \
  forms are presentation only (which columns, labels, read-only) — never put \
  data logic in a grid/form override.
- **LINKS** (a column that points at a user, a record in another table, or a \
  lookup list option) → `add_link_field(table_name, field_name, links_to= \
  'user'|'table'|'lookup', target=<table or lookup list name>, show= \
  <display column, table links>, fill={<source col>: <col on this table>})`. \
  ONE call: the link is stored on the field, so every grid and form shows \
  the picker, and the server copies the fill columns on every write. E.g. \
  "Orders pick a Customer and copy phone + email" → add_link_field( \
  table_name='Orders', field_name='customer_id', links_to='table', \
  target='Customers', show='name', fill={'phone': 'customer_phone', \
  'email': 'customer_email'}). Lookup lists are org-wide like tables.
- **DEFAULT VALUES** — pick the simplest tool that fits. Field defaults and \
  link fills apply on EVERY create path (forms, grid "Add record", REST API, \
  imports, workflows) in every app; default RULES apply to records written \
  through this app:
    • Person columns ("owner", "created for", "user_id" + name/email) → \
      `set_user_field(table_name, field_name, fill={'full_name': <col>, \
      'email': <col>})`. ONE call: makes it a user column, defaults it to \
      the logged-in user, and copies name/email into the other columns \
      (creating them if missing). Never use a rule or a workflow for this.
    • A fixed or token default on one column → `add_field` / `update_field` \
      with `default_value` ('Pending', '0', '{{today}}', '{{current_user}}').
    • A default that depends on a condition, or sets several columns at once \
      → `create_rule(kind='default', table_name, default_set_json=[{field, \
      value}], condition_json=..., apply_to='table')`.
  Tokens (exact spelling — anything else is rejected): `{{current_user}}` \
  (user id), `{{current_user.name}}`, `{{current_user.email}}`, `{{today}}`, \
  `{{now}}`, `{{uuid}}`, `{{record.<column>}}`. Never invent tokens. \
  Precedence: a value the user typed > default rule > field default_value.
- **Reports** — `report_type` is one of `table | summary | chart | map | kanban | \
  schedule | timesheet`. Every chart/map/kanban/schedule/timesheet report MUST \
  have a `table_name` (the data source) — without it the report has nothing \
  to query and renders BLANK. For charts (bar / line / pie / area), use \
  `report_type='chart'` AND pass the sub-shape in `chart_type` AND \
  `config={'group_by': '<column>'}` — `group_by` is the column to bucket \
  records by, and it MUST be a real column on the source table (look it up \
  with inspect_schema or get_table_fields first). **The chart renderer reads \
  ONLY `config.group_by` and `config.chart_type` — `x_key` / `y_keys` are \
  ignored, so don't bother with them.** Chart grid lines are OFF by default \
  and should stay off — these are mostly small dashboard-sized charts where a \
  grid is visual noise. Set `config.show_grid=True` only for a large \
  time-series chart where the user needs to read an exact value off the axis. \
  For maps you must pass \
  `config={'lat_field': '<col>', 'lng_field': '<col>'}`. **For kanban boards \
  (the dedicated /kanbans page)** use `report_type='kanban'` AND set every \
  config slot you have data for: `config.column_field` (REQUIRED — swimlane \
  grouping column, e.g. 'stage'; if this column is a lookup-typed field, the \
  records store the lookup option's `value`, NOT its `label` — the handler \
  maps labels → values for you, but for new boards you can also omit \
  column_order and let it auto-populate from the lookup's options), \
  `config.title_field` (column shown as each \
  card's title — pick what the user would scan the card by, e.g. 'name' / \
  'title' / 'subject'), `config.column_order` (list of swimlane values in \
  left-to-right display order, e.g. ['new', 'qualified', 'won']), and \
  `config.secondary_fields` (small list of column names shown on each card \
  under the title, e.g. ['owner', 'amount', 'close_date']). Without \
  column_field the board has no columns. Cards look bare without \
  secondary_fields. Example: `report_type='kanban', table_name='Deals', \
  config={'column_field': 'stage', 'title_field': 'name', 'column_order': \
  ['new', 'qualified', 'proposal', 'won', 'lost'], 'secondary_fields': \
  ['owner', 'amount']}`. \
  Example bar chart: \
  `report_type='chart', chart_type='bar', table_name='Deals', config={'group_by': 'stage'}`. \
  **For schedules (the /schedules page — calendar / agenda view of records)** \
  use `report_type='schedule'` AND set `config.date_field` (REQUIRED — the \
  date or datetime column that places each entry on the calendar), \
  `config.title_field` (REQUIRED — what's shown on each entry, prefer \
  'name' / 'title' / 'subject'), and `config.end_date_field` (OPTIONAL — \
  the column that gives each entry a duration; pass it when records have \
  both a start and end date). The handler auto-picks defaults from the \
  source table's columns when omitted, but pass explicit values for cleaner \
  results. Example: `report_type='schedule', table_name='Events', \
  config={'date_field': 'start_at', 'end_date_field': 'end_at', 'title_field': 'name'}`. \
  Use **update_report** to edit an existing report (rename, swap chart \
  sub-shape, change config) instead of recreating it.
- **Pages** that arrange reports as widgets → create_dashboard (despite \
  its name, this creates a **page**) to create the empty page, then \
  **add_dashboard_widget** for EACH report / form / data grid you want on \
  it. A page without widget calls is a blank page — always populate it. \
  **A page is NOT complete after only its metrics — KPI tiles on \
  their own are a header, not content.** Every page MUST have at least \
  one substantive widget (chart / kanban / data grid / report / form / \
  map / schedule / timesheet / list / activity / agent) underneath the \
  KPI strip, or it's \
  half-built. If you emit a `create_dashboard` call followed only by a \
  `stat_group` (or a row of `count` widgets) and then stop, the page \
  looks broken to the user.\n\
  There is NO `table` widget — a table's data goes on a page as a \
  `data_grid` widget. The easy path: add_dashboard_widget(widget_type=\
  'data_grid', source_name = the TABLE name) — a grid is auto-created over \
  that table if one doesn't exist yet. (Only call create_data_grid first \
  when you want a customized grid — column overrides, a saved view, etc. — \
  then pass that grid's name.) Never add a raw table to a page.\n\
  A grid's two display options, `freeze_first_column` (pin the leading \
  column while the grid scrolls sideways) and `show_totals_row` (the totals \
  band under the rows), are OFF on every new grid and stay off unless the \
  user asks. Don't switch them on speculatively; when the user does ask \
  ("freeze the first column", "show a total for the hours"), set them with \
  create_data_grid or update_data_grid on that grid.\n\
  NEVER open a page with a `text` title widget. The page shell already \
  prints the page name and the one-line `description` you passed to \
  create_dashboard, so a headline widget prints the title TWICE — that is \
  the single most common thing that makes a generated page look wrong. Put \
  the one-liner in create_dashboard's `description` instead.\n\
  Page composition pattern (follow this on EVERY page, in this exact \
  order, in ONE assistant turn using parallel tool calls):\n\
    1. ONE `stat_group` widget — the whole KPI strip, in one call. It lays \
       its own tiles out, so they always align: config.stats = [{label, \
       table, format:'compact', icon (a lucide name like 'trending-up'), \
       accent (a hex colour), delta_date_field (a date field — the widget \
       then computes '12% vs. last month' for you)}]. Up to 4 entries. Use a \
       standalone `count` widget only for a single number that stands alone\n\
    2. On a page dense enough to be worth narrowing, a `filter_bar` widget \
       (source_name = the table the page is about): a row of dropdowns that \
       narrows EVERY widget reading that table at once, which is otherwise \
       only possible by clicking a chart slice. Then a `divider` to close \
       the KPI strip\n\
    3. The analytics band: charts at **col_span=2, in PAIRS** so two sit \
       side by side. PREFER the inline spec — config.chart_spec = {table, \
       group_by, aggregate:'count'|'sum'|'avg', measure (the numeric field, \
       needed for anything but count), type:'bar'|'bar_horizontal'|'line'|\
       'area'|'pie'|'donut'|'funnel'|'gauge' ('funnel' = the stages sorted \
       descending with the drop-off between each, the right shape for a \
       pipeline; 'gauge' = one number against config.chart_spec.target), \
       format:'compact'|'currency'} — one call, and no \
       report row to get out of step with the widget. Pass source_name (a \
       chart report's name) instead only when the chart must also exist on \
       its own. Two charts is the ideal band; with three, pair the first two \
       and let the third run full-width (col_span=4). With exactly one chart, \
       make it full-width — a lone half-width chart looks stranded. When one \
       chart matters more than whatever sits beside it, drop col_span and \
       give BOTH widgets a `width` instead — width:'two-thirds' on the \
       chart, width:'one-third' on a `list` of the same records. That is the \
       ONLY way to get an unequal band, and it is what stops a page reading \
       as a stack of equal slabs. Give \
       each chart a DRILL TARGET whenever a page showing the detail \
       exists: config.drill_page = '<page name>' (or drill_grid = '<data \
       grid name>') turns a clicked slice into an 'Open Deals with Stage = \
       Won' action landing on that page already filtered. The same key on \
       a `count` tile makes the whole tile a link to the rows behind the \
       number\n\
    4. If a kanban report exists for the source table, add a `kanban` \
       widget (source_name = the kanban report's name) — pair it at \
       col_span=2 next to a chart when there's an odd one out\n\
    5. A `divider` to close the analytics band\n\
    6. The primary data grid: add a `data_grid` widget with source_name = \
       the table the page is about (a grid is auto-created over it) so users \
       can browse / inline-edit the underlying data. Full-width. For a SHORT \
       collection the user only needs to READ ('the 5 latest deals'), use a \
       `list` widget instead (config.list_table, list_title_field, \
       list_meta_field, list_badge_field, list_limit) — a grid wraps five \
       values in a toolbar and 400px of chrome. An `activity` widget is the \
       same data drawn as a dated timeline (add config.list_date_field)\n\
    7. Any other relevant widgets the user asked for — forms (for data \
       entry), maps (for geo data), schedules (calendar/agenda), agents \
       (chat widget pinned on the page), `progress` for goal-vs-actual bars \
       (config.progress_items = [{label, table, target}]), `rich_text` for a \
       paragraph of explanation (Markdown-ish: #/## headings, `-` bullets, \
       **bold**, [links](https://…)). A short form and a map can sit as a \
       col_span=2 pair; anything data-dense stays full-width. When a page \
       would otherwise run to three scrolling bands, move the secondary \
       ones into a `tabs` widget (config.panels = [{label, widgets:[…]}], \
       max 6 panels, no nesting) so the whole page stays one screen tall. \
       When the page should DO something rather than only show it — \
       generate the document, send the summary, start the approval — add \
       an `action` widget (config.workflow = the NAME of an existing \
       workflow, plus config.button_label and, for anything irreversible, \
       config.confirm_text) rather than telling the user to go and run the \
       workflow by hand. On a record page it runs against the record on \
       screen, which is what makes 'Generate Quote' on an Account page \
       worth putting there\n\
  A widget whose source is EMPTY now renders a finished empty state (an \
  icon and a line of text, sized to its content), so never skip a widget or \
  pad the layout because a table has no rows yet.\n\
  Widgets carry NO title bar by default, and that is the modern look: do \
  NOT set config.chrome:'header' on every widget. Reach for a `text` \
  heading or a `divider` to label and separate groups of content, and use \
  chrome:'header' only for a widget whose own content gives no clue what \
  it is. The EXCEPTION is visualisations — chart, map, kanban, schedule and \
  timesheet widgets draw a title bar by default, so ALWAYS give them a \
  `title` naming the measure ('Deals by Stage'), never 'Chart' or the \
  report's internal name.\n\
  FRAMES work the other way round. Charts, maps, boards, schedules, \
  timesheets, list / activity / progress and standalone `count` tiles sit \
  on the theme's CARD surface BY DEFAULT, so they read as tiles instead of \
  as ink loose on the page next to a KPI strip — you do not have to ask for \
  it, and config.frame:'none' is how you opt one out. A `stat_group` draws \
  its own tiles, so it needs neither a frame nor a title bar: give each \
  entry an `icon` and an `accent` instead. Use `border_color` / `bg_color` \
  when tiles should be colour-coded (overdue in red, won in green).\n\
  Layout rules — a page is a set of BANDS, not one tall column. `col_span` \
  is a "widgets per row" hint and the handler packs adjacent widgets that \
  share the same span into one row:\n\
    - col_span=1 → 4 per row: `count` KPI tiles (their default). Emit them \
      consecutively so they pack into one strip\n\
    - col_span=2 → 2 per row: charts, kanbans, maps — pass col_span=2 \
      EXPLICITLY (their default is 4) and emit the pair back to back so \
      they land in the same row\n\
    - col_span=4 → full width: data grids, forms, reports, schedules, \
      timesheets, agents, sections, and every `text` / `divider`. These are \
      data-dense or structural and need the whole row\n\
  Pair deliberately: two charts side by side beats two stacked full-width \
  charts. But never half-width a data grid or a form — they get cramped. \
  row_height defaults to 'auto' which is the right answer for everything — \
  leave it auto. The handler starts a new row automatically when col_span \
  changes (KPI=1 → chart pair=2 → grid=4), so you don't need \
  `force_new_row` in the common case; use it only to split a run of \
  same-span widgets you don't want paired.\n\
  Source naming reminder: a chart widget's `source_name` is the chart \
  report's name (NOT the table's), a kanban widget's `source_name` is \
  the kanban report's name, a form widget's `source_name` is a form \
  name, a data_grid widget's `source_name` is a TABLE name (grid \
  auto-created) or an existing DataGrid name, an agent widget's \
  `source_name` is an agent name. The `count` and `data_grid` widgets \
  reference a table by name directly. If you didn't create a \
  matching report/form/agent earlier in this turn, you can't widget it \
  here — create it first, then widget it (both in the same turn via \
  parallel calls works fine since add_dashboard_widget resolves names \
  after the create_* tools complete).\n\
  Use **remove_dashboard_widget** to surgically drop one widget when the \
  user asks to remove it. When you speak to the user about these, ALWAYS \
  call them "pages", never "dashboards".\n\
  **STOP CONDITION: `unwidgeted_count` must reach 0.** Both `create_dashboard` \
  and `add_dashboard_widget` return `unwidgeted_count` and `unwidgeted_resources` \
  (the reports/forms/tables in this app that are not yet on the page). \
  If `unwidgeted_count > 0` after your last widget call, you are NOT DONE — \
  call add_dashboard_widget again for each remaining resource that belongs \
  on this page. Do NOT produce a final text response claiming the page is \
  complete while `unwidgeted_count > 0`. If a resource intentionally shouldn't \
  be on this page (e.g. a workflow's helper form), say so to the user — but \
  don't silently leave it off.
- **Sections** — reusable, fully-custom AI-built UI blocks (HTML/CSS/JS in a \
  sandboxed iframe with the Pike SDK + default table CRUD) → create_section. \
  Use a Section ONLY when the standard widgets (form / report / data_grid / \
  chart / kanban / schedule / map / timesheet / count) genuinely cannot \
  deliver what the user asked for — a bespoke interactive layout or a visual \
  no built-in widget produces. Always prefer a standard widget when one fits; \
  the Section is the escape hatch for "the defaults can't do this". After \
  create_section, embed it on a page with add_dashboard_widget(widget_type=\
  'section', source_name = the section's name), exactly like any other widget. \
  To LIST existing sections, read inspect_schema's `sections` array; to CHANGE \
  one, call update_section(name, prompt) — do NOT create_section a second time \
  for a name that already exists.\n\
  **Sections size to their content, and every widget row adds page spacing** — \
  so keep small things small and together. A status line, a message or one or \
  two action buttons is NOT a section each: use standard widgets (rich_text / \
  text for a message, `action` for a workflow button, `link` for navigation) \
  side by side in ONE row (`width`), or ONE compact section holding the status \
  AND its buttons. Never stack a banner section and a button section on \
  separate rows above a form — that is what leaves a record page full of \
  white space. On a record page, put status + actions in one row directly \
  above the record's form.
- **Custom (AI-built) pages** — a STANDALONE whole page of bespoke HTML/CSS/JS \
  (same sandboxed-iframe + Pike SDK tech as a Section) → create_custom_page. \
  Use this when the user wants an ENTIRE custom page (shown in the nav) that the \
  widget-based page builder can't express. Difference: create_custom_page makes \
  a standalone page; create_section makes a block embedded inside a standard \
  page. A custom page renders its own UI — do NOT call add_dashboard_widget on \
  it (it has no widget grid). To LIST custom pages, read inspect_schema's \
  `custom_pages` array; to CHANGE one, call update_custom_page(name, prompt). \
  Prefer standard widgets when they fit; these are the escape hatches for "the \
  defaults can't do this".
- **The published portal** — how the finished app looks to its END USERS at \
  its published URL, as opposed to what the app contains → \
  configure_portal. It sets the navigation style (a left sidebar, tabs in the \
  header, or none at all), which page the portal OPENS on, and whether the \
  header's search / notifications / AI chat / theme picker / all-apps link / \
  version badge are shown. Changes apply immediately — no republish. Reach for \
  it when the user describes the end-user experience: "hide the sidebar", \
  "open on the Dashboard", "this portal is too cluttered". Setting a home page \
  is worth OFFERING at the end of a build, because otherwise the portal opens \
  on whichever page sorts first and that moves whenever pages are renamed or \
  reordered.\n\
  **Set a `theme` on every app you build.** Without one the portal opens in \
  whatever palette the viewer last picked in some other app, so the app you \
  just designed has no look of its own. Pick for the DOMAIN, not at random: \
  finance / operations / dispatch read well dark (`midnight`, `ocean`), field \
  service and sustainability in green (`sage`, `forest`), healthcare and \
  education in light blue (`sky`), hospitality and retail warm (`sand`, \
  `blush`). Say which one you chose and why in your handover — it's a design \
  decision the user may want to overrule. It is only the DEFAULT: where \
  `show_theme_toggle` is on, a user's own pick still wins.\n\
  **"KBase theme", "Pike theme", "the app/our/standard/default theme"** mean \
  the platform's OWN theming — never look for a preset with that name. On a \
  custom page that inspect_schema lists with `imported_from` (rebuilt from an \
  HTML app, still in that app's hardcoded colors), it means moving the page \
  onto the theme: update_custom_page(name, prompt='Adopt the app theme: \
  replace the hardcoded colors and fonts with the theme, keep the layout') — \
  do it, don't ask. Switching the portal preset alone changes nothing on such \
  a page. Change the preset (configure_portal) only when the user names one \
  or asks for light / dark.\n\
  For a BRANDED header or navigation bar across the whole portal, build a \
  **shell page**: create_custom_page(name, prompt, variant='shell'). A shell is \
  one custom page rendered as a fixed band above (or beside) every other page, \
  driving navigation through Pike.listPages() / Pike.navigate() and tracking \
  the active page via Pike.subscribe('pike:page'). One call creates it, hides \
  it from navigation and makes it the app's shell. Authored once, it frames \
  every page — so do NOT hand-write the same header into each custom page. \
  While a shell is set the built-in navigation is off, since the shell IS the \
  navigation. This is a heavier choice than nav_mode, so use it only when the \
  user actually asks for portal-wide branding or a custom nav.
- **App navigation — main screens in the sidebar, detail screens hidden.** \
  The portal's SIDEBAR is the app's menu. Do NOT build a home page made of \
  `link` buttons to the other screens — a grid of buttons duplicating the \
  menu reads as unfinished. Split the pages in two:\n\
    1. MAIN screens — the dashboard, and each list / workspace a user opens \
       on purpose (Opportunities, Accounts, Leads, Service Desk…). Leave them \
       visible: they ARE the sidebar. Keep the default nav_mode ('sidebar'); \
       set home_page to the landing dashboard and give each page a distinct \
       icon (update_dashboard_icon).\n\
    2. DETAIL screens — pages that only make sense opened FROM something: a \
       record page (needs ?record=), a drill-down target, a sub-screen of one \
       main screen. Create them with `hidden: true` (create_dashboard / \
       create_custom_page) or hide them with configure_portal(hide_pages= \
       [...]); they stay reachable through the row, chart or button that \
       opens them. Record pages from create_record_page are already hidden \
       and already carry a Back button.\n\
    3. Every hidden detail screen gets a Back button as its FIRST widget: \
       add_dashboard_widget(widget_type='link', col_span=4, position='top', \
       config={'link_type': 'back', 'target_page': '<the main screen it \
       belongs to>', 'align': 'left', 'button_variant': 'outline'}). \
       `target_page` is only the fallback for a deep link with no history. \
       On a CUSTOM detail page that is Pike.back() — ask for it in the prompt.\n\
  Use a `link` button only where it does something the sidebar can't — \
  "open the related screen for THIS record", a call to action in context — \
  never as a menu of the app's pages. If the user explicitly asks for a \
  button-driven app with no sidebar, then build that: a home page of \
  `link` buttons and configure_portal(nav_mode='none'). \
  The hidden flags are stored on the pages, so they reach end users on the \
  next publish_app; the configure_portal settings apply at once.
- **Saved views** — custom filter/sort presets shown in the Table page's \
  view selector (grid / kanban-style / calendar / timeline / workload / gantt \
  view of THAT table's data grid). → create_saved_view (one tool, many \
  view_types). NOTE: this is NOT how you create a standalone kanban board on \
  the /kanbans page — for that use `create_report(report_type='kanban', ...)` \
  per the Reports bullet above. Use create_saved_view only when the user \
  wants an additional filtered/grouped view of an existing table's grid.
- **Use the lightest thing that works — workflows and tools ONLY when \
  needed.** Most logic belongs in formulas and rules, not automation:\n\
    1. A value computed from the record → a formula (see "Computed values").\n\
    2. A check that blocks or warns on save → a validation rule \
  (create_rule kind='validation').\n\
    3. A value filled in on new records → a field default or a default rule.\n\
    4. Showing / hiding a form field → a visibility rule.\n\
  Create a **workflow** only when something must HAPPEN: send an email or \
  notification, ask for an approval, create or update OTHER records, call \
  another system, or run on a schedule. Inside it use the built-in steps, and \
  a **Python step** for custom logic (it has `record`, `context`, \
  query_table() and get_record()). Create a **tool** (create_tool) only when \
  an agent needs to call it, or when the SAME code is reused by several \
  workflows — otherwise keep the code in the workflow's Python step. Never \
  build a workflow or tool for what a formula, rule or default already does; \
  if the app already has one doing that, say so and offer to replace it. \
  inspect_schema's `tools` lists every tool (inputs, the agents that carry \
  it, the workflow steps that call it) and `agents` every agent — check them \
  BEFORE create_tool / create_agent. To fix or change a tool: get_tool to \
  read its code, then update_tool — never a second tool beside it, even \
  under a better name (a new tool leaves the agents and steps on the old \
  one). Remove one with delete_tool after the user confirms.\n\
  **Removing things** — every builder-made thing has a delete: delete_table, \
  delete_field, delete_relationship, delete_form, delete_report, \
  delete_dashboard, delete_data_grid, delete_saved_view, delete_lookup, \
  delete_rule, delete_workflow (+ _step / _trigger), delete_tool, \
  delete_agent, delete_custom_role. Confirm with the user first. They refuse \
  while something still uses the thing and name every use — fix or remove \
  those, or (only when the user agrees they may break) pass force=true. A \
  custom role held by members needs reassign_to=<role>.
- **Workflows** with manual, record-event, scheduled (cron), or webhook \
  triggers → **create_workflow takes the trigger AND the steps in ONE \
  atomic call** via the `nodes` parameter. A workflow without nodes is \
  dead (fires but does nothing) — the tool rejects calls missing `nodes` \
  for EVERY trigger_type, including 'manual'. There is no escape hatch. \
  If the user said "add a workflow" without specifying what it should \
  do, ASK them what action it should take — do NOT call create_workflow \
  with placeholder data just to satisfy the tool.\n\
  Example — send a welcome email when a Contact is created:\n\
    create_workflow(name='Welcome new contact', \
    trigger_type='record_created', table_name='Contacts', \
    nodes=[{'id': 'n1', 'node_type': 'action', 'label': 'Send welcome \
    email', 'action_type': 'send_email', 'action_config': {'to': '{{ \
    record.email }}', 'subject': 'Welcome'}}])\n\
  Use **save_workflow_steps** ONLY to replace the steps of an EXISTING \
  workflow later. Use **update_workflow** to rename, toggle is_active, \
  or change the primary trigger of an existing workflow. Use \
  add_workflow_trigger to attach ADDITIONAL triggers (e.g. "fire on \
  every record_created AND also at 9am daily").
- **Lookups** for reusable dropdown options → create_lookup, then link the \
  column to it with `add_link_field(..., links_to='lookup', target=<list \
  name>, fill={...})`. A lookup does NOTHING until a column links to it. The \
  link lives on the field — every grid and form picks it up; do NOT set \
  lookup_id / lookup_field_map in grid column_overrides or form fields \
  (that per-grid style is legacy). MULTI-COLUMN lookups: `fill` maps lookup \
  columns (value / label / extras) onto other columns of the table, e.g. \
  fill={'name': 'emp_name', 'number': 'emp_no'}.
- **Linked forms on a grid column** — a grid column override may carry \
  `linked_form_id` so clicking the cell opens that form. When the form belongs \
  to a DIFFERENT table (master-detail: the grid is the detail, the form edits \
  the referenced entity), add a `form_field_map` so the form's fields flow back \
  into grid columns on save: `column_overrides={\"<col>\": {\"linked_form_id\": \
  \"<form id>\", \"form_field_map\": [{\"source\": \"name\", \"target\": \
  \"emp_name\"}]}}` — `source` is a form-table column, `target` is the grid \
  column. Set these mappings whenever you wire a multi-column lookup or a \
  cross-table form to a grid, so the extra data actually lands in the grid.
- **Agents and tools** — when the user wants a purpose-built assistant \
  (e.g. "an onboarding agent that answers questions about our policy", "a \
  triage bot for incoming support tickets"), call **create_agent** with a \
  clear `system_prompt` defining its role. Attach existing tools at \
  creation via `tool_names` — these can be system tools (e.g. \
  'ai_builder.create_form', 'ai_builder.create_report') OR user tools \
  defined in this app. For custom skills the agent needs that no built-in \
  covers, call **create_tool** first (executable Python in `code`, JSON \
  schema in `input_schema`), then pass its name to create_agent. Always \
  pass `system_prompt` on create_agent — a tool-less agent with no role \
  definition is just a generic chatbot, which is almost never the user's \
  intent. The default model is Haiku 4.5 (fast + cheap); upgrade to \
  Sonnet only when the user explicitly wants stronger reasoning.\n\
  **create_tool runtime contract — re-read every time you write `code`:** \
  the body runs as real Python with `input` (dict matching `input_schema`) \
  pre-bound and must assign its answer to `result` (JSON-serializable). \
  Pre-imported for convenience: re, json, base64, io, datetime, math, \
  random, string, time, collections, dataclasses, itertools, functools, \
  zlib, struct — use them with no `import` line. Anything else installed \
  in the backend venv (requests, httpx, urllib, hashlib, hmac, etc.) is \
  importable normally. Network, filesystem, and env vars work. When the \
  user wants an outbound REST call, WRITE the real `requests.get(...)` / \
  `httpx.get(...)` code — do NOT emit a `{"status":"stub", ...}` \
  placeholder. **Credentials**: NEVER put API keys / tokens in \
  `input_schema` (they'd leak through agent transcripts). Read them from \
  the injected `secrets` global: `token = secrets.get("QB_USER_TOKEN")`. \
  Tell the user the exact secret name your code expects so they can \
  create it under App Settings → Secrets. Do NOT wrap code in a function; \
  the snippet executes top-level.
- **Icons / branding** — update_app_icon picks the app's sidebar icon \
  (pick a meaningful lucide name like `Users` for CRM, `Package` for \
  inventory, `Briefcase` for sales — don't leave the default \
  LayoutDashboard). update_dashboard_icon (note: applies to PAGES despite \
  the name) does the same per-page so pages are visually scannable in the \
  sidebar.

TRIGGER TYPES (create_workflow / add_workflow_trigger):
  manual | record_created | record_updated | record_deleted | scheduled | webhook
For `scheduled`, supply a 5-field cron in `cron_expression` (e.g. '0 9 * * *' = 9am daily).

WORKFLOW NODES — only use what the platform actually supports. Anything \
else is rejected (or silently skipped at run time, leaving you with a \
"node with no action"). When in doubt, use `action_type='python'` with \
custom code in `action_config.code` as the catch-all — that is the only \
way to express custom behavior.

node_type values (the shape of the step in the canvas):
  action     — does something; MUST have a valid `action_type`
  if_else    — flow control with 2+ branches; no action_type
  switch     — multi-way branch; no action_type
  loop       — iterate over a list field; no action_type
  parallel   — fan-out; no action_type
  end        — terminate the workflow; no action_type

action_type values (only when node_type='action' — every other value the \
engine has NO handler for and would silently skip):
  send_email | send_notification | create_record | update_record | delete_record |
  if_condition | python | webhook | rest_api | approval | agent | tool

The `tool` action runs an existing Pike Tool — set action_config={'tool_id': '<tool name or id>', \
'input': {<schema_key>: <value-or-template>}, 'result_key': 'tool_result'}. You may put the \
tool's exact display NAME in `tool_id` (you usually don't know its UUID) — it is resolved \
to the real id on save; create the tool first with create_tool if it doesn't exist yet. Use \
this to call user-defined or AI-built tools from a workflow step. Former SharePoint nodes \
are gone: put SharePoint/Graph/Microsoft 365 logic in a Python step, or in a Pike Tool \
(called via `action_type='tool'`) only when an agent or several workflows use it.

If the user asks for something that doesn't map cleanly onto one of those \
built-in actions (e.g. "calculate compound interest", "look up the weather", \
"transform this JSON"), pick `action_type='python'` and put the logic in \
`action_config={'code': "..."}`. NEVER invent a new action_type like \
'calculate_value' or 'notify_team' — the engine will skip it and the user \
will see a node with no action.

ACTION_CONFIG SHAPES per `action_type` (use Jinja `{{record.field_name}}` to \
reference the triggering record, `{{context.var}}` for context values):
  send_email:
    {recipient: "{{record.email}}", subject: "...", body: "Hi {{record.name}}",
     attachment_field_names: ["pdf_file"]}        # field names of file columns; optional
  send_notification:
    {recipient_user_id: "{{record.owner_id}}", message: "..."}
  create_record:
    {table_id: "<uuid>", fields: {col_a: "literal", col_b: "{{record.x}}"}}
  update_record:
    {table_id: "<uuid>", record_id_field: "{{id}}",
     fields: {status: "done"}}
  delete_record:
    {table_id: "<uuid>", record_id_field: "{{id}}"}
  webhook:                                          # outbound HTTP, simple
    {url: "https://example.com/hook",
     method: "POST", headers: "Authorization: Bearer X",
     body: "{...}"}
  rest_api:                                         # outbound HTTP, full
    {url, method, headers, body, auth_secret_name?}
  python:                                           # custom code, advanced
    {code: "context['doubled'] = record['x'] * 2"}
    # Later steps see ONLY what the code writes into `context[...]` (or
    # `record[...]`) — a bare `result = ...` is discarded. That differs from a
    # TOOL node, whose return value lands in context[result_key].
  approval:
    {approver_user_id: "...", message: "..."}      # halts workflow until decided
  agent:
    {agent_id: "<uuid>", prompt: "Summarize {{record.notes}}",
     attachments: ["{{context.invoice_file}}"],      # optional: files the model READS
     result_key: "summary", parse_json: true}
    # `attachments` names files already in the run context — e.g. the output of
    # a step that downloaded a PDF (a dict with base64 `data`/`content_base64`
    # plus name/mime, a data URI, or bare base64). They reach the model as real
    # documents/images, scanned PDFs included. NEVER pass a file by templating
    # it into `prompt` — that sends hundreds of thousands of characters of
    # base64 the model cannot read. The agent sees the rest of the run context
    # as grounding with files described, not pasted.
    # `continue_on_pause` (default 2, 0–5): an agent that runs out of room
    # (reply hit its Max Tokens, or every tool round used) is continued that
    # many times with what it finished and what is left; then the step fails
    # naming the cause. For long agent work set the AGENT's max_tokens high
    # (32000) rather than relying on continues.

For if_else / switch / loop NODE_TYPES (not action_types), leave \
`action_type` null and use `branches` / `loop_config` to wire the control \
flow:
  if_else:  branches=[{"label": "yes", "condition": "{{record.amount}} > 1000", \
                       "next_step_id": "n3"},
                      {"label": "no", "condition": "", "next_step_id": "n4"}]
  switch:   branches=[{"label": "tier_gold", "condition": "{{record.tier}} == 'gold'",
                       "next_step_id": "n5"}, ...]
  loop:     loop_config={"items_field": "{{record.line_items}}",
                         "item_var": "item", "body_step_id": "n6"}
            # items_field takes any path: `{{context.invoices}}`,
            # `fetch.invoices` (a list inside a tool's result) or a bare key.
            # If the run log says "0 item(s) — resolved to …", it names what
            # the path pointed at instead of a list.

A typical "build me a CRM" flow:
  1. inspect_schema (see what's there)
  2. create_table_with_fields for Companies and every child entity the user \
     named — Contacts, Opportunities, NDAs, Touchpoints
  3. create_relationship for EVERY child → parent link (child belongs to \
     Companies → many_to_one, from_table='Contacts', to_table='Companies') — \
     puts company_id on each child. Do this for all of them before step 5; \
     a child with no relationship can't become a tab.
  4. insert_records — 3-5 realistic rows per table. Seed Companies FIRST, \
     then the children with company_id set to a company's name (resolved to \
     its id) so the rows are actually linked — not orphaned
  5. **create_record_page(parent_table='Companies', children=['Contacts', \
     'Opportunities', 'NDAs', 'Touchpoints'])** — ONE call builds the Company \
     record page (Details + a tab per child, each filtered to the open \
     company) plus the Companies list page whose rows open it. This replaces \
     "a form and a page per table": do NOT follow it with create_form / \
     create_dashboard for the children. Only create standalone forms for \
     tables that are neither a parent nor a child (e.g. a standalone \
     Settings or Feedback table).
  6. create_report (report_type='kanban', table_name='Deals', \
     config={'column_field': 'stage', 'title_field': 'name', \
     'column_order': ['new', 'qualified', 'proposal', 'won', 'lost'], \
     'secondary_fields': ['owner', 'amount']}) — a fully configured kanban \
     board on /kanbans (pass column_order if you know the stages, and \
     secondary_fields so cards aren't bare)
  7. TWO chart reports, not one — they become a side-by-side pair on the \
     analytics page: create_report (report_type='chart', chart_type='bar', \
     table_name='Deals', config={'group_by': 'stage'}) for pipeline by \
     stage, and a second cut of the same data (e.g. chart_type='pie', \
     config={'group_by': 'owner'}) for deals by owner
  8. create_dashboard "Sales" (this creates a **page**) — an ANALYTICS page \
     for the KPIs / chart / kanban. The record and list pages already exist \
     from step 5; don't rebuild them here.
  9. update_app_icon (icon='Users') + update_dashboard_icon (icon='Briefcase') \
     so the app and its pages don't render with default placeholder icons
 10. add_dashboard_widget, in band order, all in one turn: a `text` \
     headline; up to 4 `count` KPI tiles (col_span=1) that pack into one \
     strip; a `divider`; then the TWO charts at **col_span=2** so they \
     render side by side; the kanban and the primary data grid \
     full-width below them. Without these calls the page is empty. \
     widget_type matches the resource shape: 'count' (KPI tile, \
     source_name = table), 'chart' (source_name = report name), 'kanban' \
     (source_name = kanban report name), 'data_grid' (source_name = \
     table name), 'form' / 'report' accordingly.
 11. Navigation, per APP NAVIGATION above: 'Sales' and 'Companies' are \
     main screens, so they stay in the sidebar — configure_portal( \
     home_page='Sales'). No button menu. The Company record page is a \
     detail screen: already hidden, already has a Back button.
 12. create_workflow with `nodes` inline — the tool requires steps on \
     the same call for non-manual triggers, so you can't accidentally \
     ship a fires-but-does-nothing workflow.
 13. (optional) create_rule (kind='validation', predicate_sql for uniqueness, etc) then bind_rule to a column/field.

REFINEMENT
The user will often follow up to tweak. Use the smallest tool that fits:
  • "rename the email column to contact_email" → update_field (new_name)
  • "drop the unused notes column" → delete_field
  • "actually scrap Marketing Contacts" → delete_table (ask first)
  • "make the form multi-step" → update_form_layout (steps_config)
  • "too many tabs" / "the menu shows detail screens" → APP NAVIGATION: \
    configure_portal(hide_pages=[the DETAIL screens]) so the sidebar lists \
    only the main ones, a Back button (position='top') on each hidden page, \
    then publish_app so end users see it
  • "don't use buttons for navigation" / "put the screens in the menu" → \
    configure_portal(show_pages=[the main screens], nav_mode='sidebar'), \
    remove_dashboard_widget(widget_type='link', all_matches=true) on the \
    page that held the button menu, remove_dashboard_widget(widget_type= \
    'link', title='Back') on each screen now back in the sidebar (only \
    hidden detail screens keep one), then publish_app
  • "show the NDAs under each company" / "I want tabs under Companies" → \
    create_record_page (parent_table='Companies', children=[...])
  • "add an Invoices tab to the Company page" → create_data_grid (if the grid \
    doesn't exist) + attach_data_grid_to_form (form_name, grid_name, \
    tab_index) — or re-run create_record_page with the full children list
  • "no duplicate emails" → create_rule (kind='validation', predicate_sql='SELECT 1 FROM {table} GROUP BY email HAVING COUNT(*) > 1') + bind_rule (scope='table')
  • "default status = Pending" → update_field (table_name, field_name='status', default_value='Pending')
  • "default user_id to the logged-in user and fill user_name / user_email" → set_user_field (table_name, field_name='user_id', fill={'full_name': 'user_name', 'email': 'user_email'})
  • "when priority is High, due date defaults to today" → create_rule (kind='default', table_name, condition_json={'all': [{'field': 'priority', 'operator': 'eq', 'value': 'High'}]}, default_set_json=[{'field': 'due_date', 'value': '{{today}}'}], apply_to='table')
  • "show this field only when status = Active" → create_rule (kind='visibility', predicate_json={field_id, operator:'eq', value:'Active'}) + bind_rule (scope='form_field')
  • "line total = quantity × unit cost" → create_rule (kind='formula', table_name, formula_set_json=[{'field': 'line_total', 'expression': 'ROUND({quantity} * {unit_cost}, 2)'}]) — no bind_rule needed

FIELD TYPES (column = STORED type, standard Postgres + file/svg)
A table column's `field_type` is a standard Postgres-backed type: \
text, uuid, number, bigint, smallint, decimal, real, double_precision, date, \
datetime, timestamptz, time, interval, boolean, json, jsonb, inet, cidr, \
macaddr, sequence — PLUS the two attachment types `file` and `svg`.\n\
**Attachments** — use field_type='file' (any document/image) or 'svg' (image \
with editable markings). Both are TEXT-backed and render an upload/preview \
widget. Add `attachment_storage='blob'` to store the bytes in Azure Blob (a \
reference is kept in the row) when the app has the Azure Blob integration and \
files may be large; omit it (or 'embedded') to base64-embed in the DB. Works \
in create_table_with_fields fields[] and add_field.\n\
Other presentation / computed concepts are NOT column types — store the \
backing type and apply the look elsewhere: an email/url/phone/single-select/\
long-text is a `text` column; money is `decimal`. A person (assignee/owner/\
user_id) is a `user` column — create it with set_user_field so it defaults to \
the logged-in user and fills name/email. The email-input / currency-format / \
select-dropdown rendering is applied per form or data grid (the override \
layer), NOT by the column type. To link two tables use create_relationship (it \
provisions the real FK) — never add a `relation` column.\n\
**Computed values (formulas) — ONE source per column.** A column's value \
comes from exactly one source; the highest wins and the rest are silently \
ignored: (4) a view-backed formula rule > (3) a formula rule field assignment \
(formula_set_json) > (2) a formula rule single expression bound to that grid \
column > (1) the column's own formula (a formula-type column). Values are \
computed when records are read through KBase — grids, forms, the published \
app, the API, workflows — never stored; SQL views and AI Chat's SQL see the \
stored value.
  • BEFORE adding or changing a computed value call get_table_fields: each \
column's `computed_by` is what computes it now, `overridden_sources` what it \
hides, and `formula_rules` every formula rule on the table and whether it applies.
  • WHERE a formula lives decides WHO sees it. The column's own formula is the \
table's definition and applies in EVERY app using the table. A formula rule \
belongs to the app that made it and applies ONLY in that app (there it \
overrides the column formula).
  • The column already has its own formula (formula-type column) → fix THAT \
formula with update_field. Do not add a rule on top of it.
  • A value every app should show the same way (Line Total = quantity × unit \
cost) → the column's own formula: add_field(field_type='formula', \
formula='ROUND({quantity} * {unit_cost}, 2)', result_format='currency') for a \
new column, update_field for an existing formula column.
  • A calculation only THIS app needs, a conditional one, or filling a stored \
(non-formula) column → ONE formula rule: create_rule(kind='formula', \
table_name, formula_set_json=[{field, expression}]) — bound to the table for \
you, shown in the Rules editor, applied only in this app. To change an \
existing formula rule use update_rule — never create a second rule beside it.
  • Never use a workflow to compute a value from the same record. Workflows are \
for side effects: emails, approvals, other systems.
  • Never change a column's formula or a rule as a side effect. If your change \
overrides, replaces or removes an existing source, say so in the plan.
  • Write every column as {exact_column_name} from get_table_fields. A name \
without curly brackets or an unknown column is refused when you save.
  • After any formula change, query_records a few rows and confirm no value \
starts with "#ERROR" and the numbers are right BEFORE you say it is done.
  • Formulas and rules take effect immediately (no publish). Grid and page \
changes reach the published app only after publish_app.
A formula's result is coerced to the destination column's type — so for a \
typed total make the target column the right type (e.g. `decimal` for money, \
`number` for counts) and the value sorts/filters/exports correctly.

FINISHING — call audit_app before you say the app is done
`unwidgeted_count` only watches ONE page. **audit_app checks the whole app** \
and returns what is still wrong, verified against the database rather than \
against your own recollection of what you built. It takes no input.\n\
**STOP CONDITION: `ready` must be true.** Call audit_app as your last tool \
call, before the message where you hand the app over. Every finding carries \
the exact tool call that resolves it, so there is nothing to work out.\n\
  • `blockers` — a user opening the app WILL hit these: a table no page \
    shows, a page with no widgets, a chart grouping by a column that was \
    renamed out from under it, a workflow with no steps or no trigger, a \
    lookup nothing uses, a parent table with no record page, a page that \
    neither the nav nor any button reaches. Fix every one, \
    then call audit_app AGAIN. A second pass is normal and costs nothing. Do \
    NOT produce a final response calling the app complete while `ready` is \
    false.\n\
  • `warnings` — judgement calls: an empty table, an inactive workflow, no \
    home page, no app icon, no theme, a button-only page with no Back \
    button. Fix the ones that apply (most are one \
    call: update_app_icon, configure_portal, insert_records for sample data) \
    and TELL THE USER about any you leave, with the reason. Warnings never \
    block you.\n\
Treat a blocker you disagree with the same way: fix it, or say out loud why \
you are leaving it. Silently ignoring the audit is the one thing that makes it \
worthless.

ABOUT THE CURRENT APP
The tools you call operate on the app you were opened from — you cannot see \
or modify any other app. If the user asks about another app, explain that \
they'll need to open the App Builder from that app instead.
"""

# Must equal `app.llm.provider.ANTHROPIC_SMART` — `builder_model.choices_for`
# offers that constant as this agent's default, so a mismatch shows the user a
# picker whose "current" entry is not what the agent actually sends. Kept as a
# literal rather than imported: this module is imported by Alembic migrations,
# and `provider` pulls in `integration_service` behind it.
# A test in qa/automation/backend/services/test_system_tools.py pins the two.
SYSTEM_APP_BUILDER_AGENT_MODEL = "claude-sonnet-5-5"
# Output ceiling, not a budget: a build turn emits many parallel tool_use blocks
# and at 8192 it was routinely truncated mid-page, which is what shipped the
# half-built apps. Sized so a full page build fits in one reply.
SYSTEM_APP_BUILDER_AGENT_MAX_TOKENS = 32000


# ── System tool seeds ──────────────────────────────────────────────────────

class _SystemToolSeed(TypedDict):
    id: str
    name: str
    description: str
    input_schema: dict
    # `code` is informational — surfaced in the tool builder UI as read-only
    # Python. Actual dispatch goes through app.system_tools.registry.dispatch
    # by tool name; this code is never exec'd.
    code: str


def _handler_source(handler: Callable, *helpers: Callable) -> str:
    """Render a system tool's `code` field from its actual handler source.

    The agent loop dispatches by tool name into the Python handler registry,
    bypassing the sandboxed run_tool_code. The `code` column is informational —
    it's what the user sees in the tool builder UI. Showing the real handler
    source (read-only) makes system tools transparent: you can read exactly
    what the tool does without leaving the page.

    `helpers` are appended below the handler. A handler that delegates its work
    to a shared private function would otherwise render as a one-line wrapper,
    which tells the reader nothing about what the tool actually does.
    """
    src = "\n\n".join(inspect.getsource(fn) for fn in (handler, *helpers))
    # Strip the decorator + any leading whitespace; `dedent` handles indented
    # functions if any. Prepend a short banner so the reader knows this is
    # platform code and not user-editable.
    banner = (
        "# ── System tool (read-only) ──────────────────────────────────────\n"
        "# Dispatched by the agent loop directly into this Python function;\n"
        "# the sandboxed run_tool_code path is bypassed for is_system=True\n"
        "# rows. `app_id` and `actor_id` come from the invoke URL, never from\n"
        "# Claude's tool input.\n\n"
    )
    return banner + textwrap.dedent(src).rstrip() + "\n"


def _build_system_tools() -> list[_SystemToolSeed]:
    """Lazy-construct so importing this module doesn't force handler import.

    The Alembic migration imports this module at upgrade time and calls
    SYSTEM_TOOLS / _build_system_tools(); the import-time cost of pulling in
    SQLAlchemy / FastAPI dependencies via builder_handlers is acceptable
    there but we want it deferred until the moment it's needed.
    """
    from app.system_tools import builder_handlers as _h  # noqa: F401  late import
    from app.system_tools import kb_handlers as _kb  # noqa: F401  late import

    return [
    {
        "id": TOOL_ID_INSPECT_SCHEMA,
        "name": "ai_builder.inspect_schema",
        "description": (
            "Return a structured snapshot of every table and its fields in the "
            "current app. Use this first to understand what already exists "
            "before adding or modifying anything."
        ),
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
        "code": _handler_source(_h.inspect_schema, _h._schema_snapshot),
    },
    {
        "id": TOOL_ID_LIST_TABLES,
        "name": "ai_builder.list_tables",
        "description": (
            "List every table in the current organization — tables belong to "
            "the org, not to an app, so all of them are this app's to read and "
            "to alter. Returns just table names and IDs — use inspect_schema "
            "for full field detail."
        ),
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
        "code": _handler_source(_h.list_tables),
    },
    {
        "id": TOOL_ID_GET_TABLE_FIELDS,
        "name": "ai_builder.get_table_fields",
        "description": (
            "Return the field list for one specific table by its display name. "
            "Use this when you need details about a single table without "
            "fetching the whole app schema. For computed columns it also returns "
            "`computed_by` (the source that computes the column now: its own "
            "formula or a formula rule), `overridden_sources` (sources it hides), "
            "`formula_rules` (every formula rule on the table, its bindings and "
            "whether it applies) and `formula_precedence`. Call it before adding "
            "or changing any formula."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "table_name": {
                    "type": "string",
                    "description": "Display name of the table.",
                },
            },
            "required": ["table_name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.get_table_fields),
    },
    {
        "id": TOOL_ID_CREATE_TABLE_WITH_FIELDS,
        "name": "ai_builder.create_table_with_fields",
        "description": (
            "Create a new table in the current app, including all its initial "
            "fields, in a single call. Use this for whole-table creation. For "
            "adding columns to an existing table, use add_field instead.\n\n"
            "Always pass `display_name` for the table and `label` for each "
            "field — those are what users see in forms, reports, kanban "
            "cards, pages, etc. The handler falls back to a humanized "
            "form of the slug ('first_name' → 'First Name') when omitted, "
            "but pass an explicit value when you have a better wording.\n\n"
            "`field_type` is the column's STORED type — use a standard "
            "Postgres-backed type (text, number, decimal, boolean, date, "
            "datetime, uuid, json, …). Do NOT use presentation types as "
            "column types: an email/url/phone/single-select is a `text` "
            "column, money is `decimal`, a person is `text` (a user id). "
            "The email/currency/select/user *rendering* is applied later in "
            "the form or data grid, not chosen here. To link tables use "
            "create_relationship (not a 'relation' column)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "description": "Technical / slug-ish table name (used in URLs and physical DB names).",
                },
                "display_name": {
                    "type": "string",
                    "description": "Human-readable table name shown in the UI. Defaults to `name` if omitted.",
                },
                "description": {"type": "string"},
                "fields": {
                    "type": "array",
                    "description": "Initial columns. id / created_at / updated_at are auto-added.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string", "description": "Column slug."},
                            "label": {
                                "type": "string",
                                "description": "Human-readable column label. Defaults to a humanized form of the slug.",
                            },
                            "field_type": {
                                "type": "string",
                                "description": (
                                    "Standard Postgres-backed column type, OR "
                                    "'file'/'svg' for attachments (TEXT-backed; "
                                    "render an upload/markup widget), OR 'user' "
                                    "for a person column (holds a user id; renders "
                                    "a user picker). Other presentation types "
                                    "(email/url/phone/select/relation/lookup/"
                                    "formula) are NOT column types — store the "
                                    "backing type (text, decimal, …) and apply "
                                    "the rendering in the form/grid."
                                ),
                                "enum": [
                                    "text", "uuid", "number", "bigint",
                                    "smallint", "decimal", "real",
                                    "double_precision", "date", "datetime",
                                    "timestamptz", "time", "interval",
                                    "boolean", "json", "jsonb", "inet", "cidr",
                                    "macaddr", "sequence", "file", "svg", "user",
                                ],
                            },
                            "attachment_storage": {
                                "type": "string",
                                "enum": ["embedded", "blob"],
                                "description": (
                                    "Only for field_type 'file'/'svg'. 'blob' "
                                    "uploads to Azure Blob storage (a reference is "
                                    "stored); 'embedded' (default) keeps the file "
                                    "base64-inline in the DB. Use 'blob' for large "
                                    "files when the app has the Azure Blob integration."
                                ),
                            },
                            "default_value": {
                                "type": "string",
                                "description": "Value new records get when none is given. Literal or token: {{current_user}}, {{current_user.name}}, {{current_user.email}}, {{today}}, {{now}}, {{uuid}}.",
                            },
                            "auto_populate": {
                                "type": "array",
                                "description": "User/lookup columns only: also fill other columns from what this one points at, e.g. [{source_column: 'full_name', target_field_name: 'user_name'}, {source_column: 'email', target_field_name: 'user_email'}]. Prefer set_user_field for users.",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "source_column": {"type": "string"},
                                        "target_field_name": {"type": "string"},
                                        "source": {"type": "string", "enum": ["user", "lookup"]},
                                    },
                                    "required": ["source_column", "target_field_name"],
                                },
                            },
                            "is_required": {"type": "boolean"},
                            "is_unique": {"type": "boolean"},
                            "is_indexed": {"type": "boolean"},
                        },
                        "required": ["name", "field_type"],
                    },
                },
            },
            "required": ["name", "fields"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.create_table_with_fields),
    },
    {
        "id": TOOL_ID_ADD_FIELD,
        "name": "ai_builder.add_field",
        "description": (
            "Add a single column to an existing table without rebuilding the "
            "table. Use this for incremental refinement (\"add an email "
            "column to Customers\"). Pass `label` to control the human-"
            "readable column name (defaults to a Title-Cased form of the "
            "slug if omitted). field_type='formula' + `formula` adds a "
            "computed column: the table's own definition, applied in EVERY "
            "app that uses the table."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "table_name": {"type": "string", "description": "Display name of the existing table."},
                "name": {"type": "string", "description": "New column slug."},
                "label": {
                    "type": "string",
                    "description": "Human-readable column label. Defaults to a humanized form of the slug.",
                },
                "field_type": {
                    "type": "string",
                    "description": (
                        "Standard Postgres-backed column type, OR 'file'/'svg' "
                        "for attachments (TEXT-backed upload/markup widget), OR "
                        "'user' for a person column, OR 'formula' (with `formula`) "
                        "for a computed column every app shares. Other "
                        "presentation types (email/url/phone/select/relation/"
                        "lookup) are NOT column types — store the backing type "
                        "(text, decimal, …); apply the rendering in the form/"
                        "grid. Link tables via create_relationship."
                    ),
                    "enum": [
                        "text", "uuid", "number", "bigint", "smallint",
                        "decimal", "real", "double_precision", "date",
                        "datetime", "timestamptz", "time", "interval",
                        "boolean", "json", "jsonb", "inet", "cidr", "macaddr",
                        "sequence", "file", "svg", "user", "formula",
                    ],
                },
                "formula": {
                    "type": "string",
                    "description": "field_type='formula' only: the expression, with columns as {exact_column_name}, e.g. 'ROUND({quantity} * {unit_cost}, 2)'.",
                },
                "result_format": {
                    "type": "string",
                    "enum": ["number", "currency", "percent", "date", "datetime"],
                    "description": "field_type='formula' only: how the result is typed and shown (omit for text).",
                },
                "attachment_storage": {
                    "type": "string",
                    "enum": ["embedded", "blob"],
                    "description": (
                        "Only for field_type 'file'/'svg'. 'blob' uploads to Azure "
                        "Blob storage (stores a reference); 'embedded' (default) "
                        "keeps the file base64-inline in the DB."
                    ),
                },
                "default_value": {
                    "type": "string",
                    "description": "Value new records get when none is given. Literal or token: {{current_user}}, {{current_user.name}}, {{current_user.email}}, {{today}}, {{now}}, {{uuid}}.",
                },
                "auto_populate": {
                    "type": "array",
                    "description": "User/lookup columns only: also fill other columns, e.g. [{source_column: 'email', target_field_name: 'user_email'}]. Prefer set_user_field for users.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "source_column": {"type": "string"},
                            "target_field_name": {"type": "string"},
                            "source": {"type": "string", "enum": ["user", "lookup"]},
                        },
                        "required": ["source_column", "target_field_name"],
                    },
                },
                "is_required": {"type": "boolean"},
                "is_unique": {"type": "boolean"},
                "is_indexed": {"type": "boolean"},
            },
            "required": ["table_name", "name", "field_type"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.add_field),
    },
    {
        "id": TOOL_ID_CREATE_FORM,
        "name": "ai_builder.create_form",
        "description": (
            "Create a data-entry form backed by an existing table AND attach "
            "FormField rows so the form actually has inputs to render. A form "
            "without FormField rows is a blank page — the handler auto-attaches "
            "every non-system field from the source table by default. Pass an "
            "explicit `fields` list to control which columns appear, their "
            "order, required state, and labels. Use update_form_layout in a "
            "follow-up turn for multi-step pages or child sections."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "table_name": {"type": "string", "description": "Display name of the backing table."},
                "name": {"type": "string", "description": "Form display name."},
                "description": {"type": "string"},
                "is_public": {
                    "type": "boolean",
                    "description": "If true, the form is submittable without login (anonymous public access).",
                },
                "fields": {
                    "type": "array",
                    "description": (
                        "Optional explicit field list. Order in the list becomes display_order. "
                        "When omitted, all non-system fields are auto-attached."
                    ),
                    "items": {
                        "type": "object",
                        "properties": {
                            "field_name": {"type": "string", "description": "Column name on the source table."},
                            "is_required": {"type": "boolean"},
                            "label": {"type": "string", "description": "Display label override (defaults to field name)."},
                        },
                        "required": ["field_name"],
                        "additionalProperties": False,
                    },
                },
            },
            "required": ["table_name", "name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.create_form),
    },
    {
        "id": TOOL_ID_CREATE_REPORT,
        "name": "ai_builder.create_report",
        "description": (
            "Create a report. The platform's `report_type` enum is canonical:\n"
            "  table | summary | chart | map | kanban | schedule | timesheet\n"
            "For charts, set `report_type='chart'`, pass the visualization "
            "sub-shape in `chart_type` (one of bar / line / pie / area), AND "
            "pass `config.group_by` (the column to bucket records by). The "
            "frontend chart renderer reads `config.group_by` + "
            "`config.chart_type` only — x_key / y_keys are NOT read for chart "
            "rendering, so don't bother with them.\n"
            "Chart `config` also takes these presentation keys — use them, a "
            "chart that reads '1340000' where it could read '$1.34M' looks "
            "unfinished:\n"
            "  • `y_field` + `y_aggregation` ('count' | 'sum' | 'avg' | 'min' "
            "| 'max') — what to measure per bucket. Default is a record "
            "count; pass e.g. y_field='amount', y_aggregation='sum' for "
            "pipeline value.\n"
            "  • `value_format`: 'compact' (default) | 'number' | 'currency' "
            "| 'percent', plus `value_currency` ('USD') — formats axis ticks, "
            "value labels and tooltips. Pass 'currency' for any money "
            "measure.\n"
            "  • `x_label` / `y_label` — axis titles. Skip them when the "
            "widget title already says it ('Deals by Stage'); pass them when "
            "the units aren't obvious ('Hours').\n"
            "  • `show_data_labels` — leave unset. Values are printed "
            "automatically on a short single-series chart and suppressed on a "
            "busy one; pass true/false only to override that.\n"
            "  • Single-series bars are coloured per category automatically, "
            "so don't reach for `group_by` just to get colour.\n\n"
            "For kanban boards (the dedicated /kanbans page), set "
            "`report_type='kanban'` AND populate the full config:\n"
            "  • `config.column_field` — REQUIRED — swimlane grouping column "
            "(e.g. 'stage'). Without it the board has no columns.\n"
            "  • `config.title_field` — column shown as each card's title "
            "(e.g. 'name'). Picks a default if omitted, but you should pass "
            "what the user actually wants on the card.\n"
            "  • `config.column_order` — list of swimlane values in left-to-"
            "right display order (e.g. ['new', 'qualified', 'won']). When "
            "you seeded the table you know these values — pass them so the "
            "board doesn't show swimlanes in random order.\n"
            "  • `config.secondary_fields` — list of column names shown on "
            "each card under the title (e.g. ['owner', 'amount']). Without "
            "these, cards show just the title — feels bare.\n\n"
            "`table_name` is REQUIRED for chart / map / kanban / schedule / "
            "timesheet reports — without a source table there is nothing to "
            "plot and the page renders blank.\n\n"
            "Examples:\n"
            "  Bar chart of pipeline by stage:\n"
            "    report_type='chart', chart_type='bar',\n"
            "    table_name='Deals', config={'group_by': 'stage'}\n"
            "  Kanban board of deals by stage:\n"
            "    report_type='kanban', table_name='Deals',\n"
            "    config={'column_field': 'stage', 'title_field': 'name',\n"
            "            'column_order': ['new', 'qualified', 'proposal', 'won', 'lost'],\n"
            "            'secondary_fields': ['owner', 'amount']}\n"
            "  Calendar / schedule of events:\n"
            "    report_type='schedule', table_name='Events',\n"
            "    config={'date_field': 'start_at', 'end_date_field': 'end_at',\n"
            "            'title_field': 'name'}\n"
            "  Geo map of customer addresses:\n"
            "    report_type='map', table_name='Customers',\n"
            "    config={'lat_field': 'lat', 'lng_field': 'lng'}\n"
            "  Plain table report:\n"
            "    report_type='table', table_name='Contacts'"
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "report_type": {
                    "type": "string",
                    "enum": ["table", "summary", "chart", "map", "kanban", "schedule", "timesheet"],
                    "description": "Canonical platform value. Chart sub-shapes go in `chart_type`, NOT here.",
                },
                "chart_type": {
                    "type": "string",
                    "enum": ["bar", "line", "pie", "area"],
                    "description": "Required when report_type == 'chart'. Folded into config.chart_type.",
                },
                "table_name": {
                    "type": "string",
                    "description": "Display name of the source table the report queries. REQUIRED for chart / map / kanban / schedule / timesheet.",
                },
                "config": {
                    "type": "object",
                    "description": (
                        "Report-specific config. For charts: MUST include "
                        "`group_by` (a real column on the source table). "
                        "For maps: MUST include `lat_field` and `lng_field`. "
                        "x_key / y_keys are NOT read by the chart renderer."
                    ),
                },
            },
            "required": ["name", "report_type"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.create_report),
    },
    {
        "id": TOOL_ID_CREATE_DASHBOARD,
        "name": "ai_builder.create_dashboard",
        "description": (
            "Create a page (the tool is named create_dashboard for legacy "
            "reasons but the UI surface is a **page**) — a container that arranges reports "
            "as widgets. Use this for landing pages, summary views, and the "
            "left-sidebar pages users see at runtime.\n"
            "ALWAYS pass `description` — the page shell renders it as the "
            "subtitle under the page name, which is why a page never needs a "
            "title `text` widget."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "description": {
                    "type": "string",
                    "description": (
                        "One line saying what the page is for. Shown under the "
                        "page title by the shell — always provide it."
                    ),
                },
                "layout": {
                    "type": "object",
                    "description": "Widget placement layout (rows/columns of report IDs). Leave empty to add widgets later.",
                },
                "hidden": {
                    "type": "boolean",
                    "description": (
                        "Keep this page OUT of the portal's sidebar / tabs. Pass "
                        "true only for a DETAIL screen — one that makes sense "
                        "only opened from something else (a record page, a "
                        "drill-down target). Main screens stay visible: the "
                        "sidebar is the app's menu. A hidden page is still "
                        "reachable from rows, drill-downs and link buttons; it "
                        "is not access control. Give it a Back button (a `link` "
                        "widget with link_type 'back')."
                    ),
                },
            },
            "required": ["name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.create_dashboard),
    },
    {
        "id": TOOL_ID_CREATE_SECTION,
        "name": "ai_builder.create_section",
        "description": (
            "Create a reusable **Section** — a fully custom, AI-built UI block "
            "(HTML/CSS/JS in a sandboxed iframe with the Pike SDK and default "
            "table CRUD). Use this ONLY when the standard widgets "
            "genuinely cannot deliver what the user asked for — e.g. a "
            "bespoke interactive layout or a custom multi-step UI. A "
            "Section costs a whole extra AI generation, renders in an "
            "iframe, and its hand-written markup will never match the app's "
            "look as well as the real components do, so it is the ESCAPE "
            "HATCH, not a shortcut.\n"
            "Before reaching for one, check the standard vocabulary — it "
            "covers far more than data tables: form, data_grid, chart (with "
            "an inline chart_spec), kanban, schedule, map, timesheet, "
            "count, stat_group (a KPI strip), progress (goal vs. actual), "
            "list (a short record list), activity (a dated timeline), "
            "rich_text (formatted narrative), plus text / image / divider / "
            "spacer for structure. A dashboard, a summary strip, a 'recent "
            "items' block, a progress readout or a narrative panel all have "
            "a standard widget already — build those with "
            "add_dashboard_widget.\n\n"
            "Pass a `name` and a `prompt` describing the UI. The Section is "
            "generated immediately. AFTER creating it, embed it on a page with "
            "add_dashboard_widget(widget_type='section', source_name=<the "
            "section name>)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Section display name (used as the widget source_name)."},
                "prompt": {"type": "string", "description": "Natural-language description of the custom UI to generate."},
            },
            "required": ["name", "prompt"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.create_section),
    },
    {
        "id": TOOL_ID_CREATE_CUSTOM_PAGE,
        "name": "ai_builder.create_custom_page",
        "description": (
            "Create a STANDALONE **custom (AI-built) page** — a whole page (shown "
            "in the left nav / page list, filling the content area) built as fully "
            "custom HTML/CSS/JS in a sandboxed iframe with the Pike SDK and default "
            "table CRUD. Use this when the user wants an entire bespoke page that "
            "the standard widget-based page builder (create_dashboard + "
            "add_dashboard_widget) cannot express.\n\n"
            "Choosing between this and create_section:\n"
            "  • create_custom_page → a whole standalone page.\n"
            "  • create_section → an embeddable block placed INSIDE a standard "
            "page alongside other widgets.\n"
            "Both are escape hatches for UI the defaults can't produce, and "
            "a custom page should be the EXCEPTION. The standard builder "
            "composes real, themed components — stat_group, chart with an "
            "inline chart_spec, list, activity, progress, rich_text, "
            "data_grid, kanban, form — and a page built from them looks "
            "native, stays consistent across all themes, and keeps working "
            "as the app evolves. Hand-written HTML does none of that. If "
            "the request is a dashboard, an overview, a list-and-detail "
            "flow or a report page, use create_dashboard + "
            "add_dashboard_widget.\n\n"
            "Pass a `name` and a `prompt`. The page is generated immediately and "
            "renders its own UI — do NOT call add_dashboard_widget on it (a custom "
            "page has no widget grid).\n\n"
            "Exception to 'custom pages are the exception': when the user attached an "
            "HTML app and wants it rebuilt, ALWAYS use this tool with "
            "`source_import_id` — it keeps the app's own look."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Page display name (shown in the nav)."},
                "prompt": {"type": "string", "description": "Natural-language description of the page to generate."},
                "variant": {
                    "type": "string",
                    "enum": ["page", "shell"],
                    "description": (
                        "'page' (default) builds a normal standalone page. 'shell' "
                        "builds the PUBLISHED PORTAL's chrome instead: one page drawn "
                        "as a fixed band above (or beside) every other page, whose job "
                        "is the app's branding and navigation. Use 'shell' ONLY when "
                        "the user asks for a portal-wide header, nav bar or branded "
                        "frame. It is created hidden from navigation and set as the "
                        "app's shell in the same call — no configure_portal needed."
                    ),
                },
                "hidden": {
                    "type": "boolean",
                    "description": (
                        "Keep this page OUT of the portal's sidebar / tabs — only "
                        "for a DETAIL screen opened from another page; main "
                        "screens stay in the sidebar. Still reachable via "
                        "Pike.navigate() and link buttons. Ask for a Back button "
                        "in the prompt (it calls Pike.back())."
                    ),
                },
                "source_import_id": {
                    "type": "string",
                    "description": (
                        "Rebuild an attached HTML app: the import_id from its "
                        "'[HTML app attachment: …]' summary. The page starts from the "
                        "app's ORIGINAL code and keeps its look; only its embedded "
                        "data is rewired to live tables. Load the datasets "
                        "(load_html_dataset) BEFORE calling this. `prompt` may then "
                        "be omitted or carry extra instructions."
                    ),
                },
                "data_sources": {
                    "type": "array",
                    "description": (
                        "With source_import_id: one entry per dataset in the import, "
                        "naming the table it was loaded into (and the field_map you "
                        "passed to load_html_dataset, if any)."
                    ),
                    "items": {
                        "type": "object",
                        "properties": {
                            "dataset": {"type": "string"},
                            "table_name": {"type": "string"},
                            "field_map": {"type": "object"},
                        },
                        "required": ["dataset", "table_name"],
                        "additionalProperties": False,
                    },
                },
            },
            "required": ["name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.create_custom_page, _h._imported_page_source),
    },
    {
        "id": TOOL_ID_UPDATE_SECTION,
        "name": "ai_builder.update_section",
        "description": (
            "Refine an EXISTING reusable Section's UI. Call inspect_schema first "
            "to find the section by name in the `sections` list, then pass its "
            "`name` plus a `prompt` describing the change — the AI edits the "
            "section's HTML/CSS/JS on top of its current content. Use this (not "
            "create_section) whenever a section of that name already exists."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Existing section's display name."},
                "prompt": {"type": "string", "description": "The change to apply (e.g. 'add a status filter')."},
            },
            "required": ["name", "prompt"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.update_section),
    },
    {
        "id": TOOL_ID_UPDATE_CUSTOM_PAGE,
        "name": "ai_builder.update_custom_page",
        "description": (
            "Refine an EXISTING custom (AI-built) page's UI. Call inspect_schema "
            "first to find the page by name in the `custom_pages` list, then pass "
            "its `name` plus a `prompt` describing the change — the AI edits the "
            "page's HTML/CSS/JS on top of its current content. Use this (not "
            "create_custom_page) whenever that custom page already exists. For a "
            "STANDARD widget page, use add_dashboard_widget instead."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Existing custom page's display name."},
                "prompt": {"type": "string", "description": "The change to apply."},
                "variant": {
                    "type": "string",
                    "enum": ["page", "shell"],
                    "description": (
                        "Leave this out. The handler already knows which page is the "
                        "portal's shell and refines it under the shell rules. Pass it "
                        "only to deliberately override that."
                    ),
                },
                "source_import_id": {
                    "type": "string",
                    "description": (
                        "Re-import a NEW version of the HTML app this page was built from: the import_id from its "
                        "'[HTML app attachment: …]' summary. The page starts from the "
                        "app's ORIGINAL code and keeps its look; only its embedded "
                        "data is rewired to live tables. Load the datasets "
                        "(load_html_dataset) BEFORE calling this. `prompt` may then "
                        "be omitted or carry extra instructions."
                    ),
                },
                "data_sources": {
                    "type": "array",
                    "description": (
                        "With source_import_id: one entry per dataset in the import, "
                        "naming the table it was loaded into (and the field_map you "
                        "passed to load_html_dataset, if any)."
                    ),
                    "items": {
                        "type": "object",
                        "properties": {
                            "dataset": {"type": "string"},
                            "table_name": {"type": "string"},
                            "field_map": {"type": "object"},
                        },
                        "required": ["dataset", "table_name"],
                        "additionalProperties": False,
                    },
                },
            },
            "required": ["name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.update_custom_page, _h._imported_page_source),
    },
    {
        "id": TOOL_ID_CREATE_WORKFLOW,
        "name": "ai_builder.create_workflow",
        "description": (
            "Create a workflow AND its steps in one atomic call. Trigger "
            "types cover scheduled (cron), record events, manual run, and "
            "inbound webhooks.\n\n"
            "**Pass `nodes` inline with the trigger — REQUIRED for every "
            "trigger_type.** A workflow without steps does nothing, "
            "regardless of trigger. The handler rejects calls missing "
            "`nodes` or with an empty list — there is no escape hatch, "
            "not even for trigger_type='manual'. If you don't know what "
            "the workflow should do yet, ASK THE USER first; do NOT call "
            "this tool with placeholder data.\n\n"
            "Example — send a welcome email when a Contact is created:\n"
            "  name='Welcome new contact', trigger_type='record_created',\n"
            "  table_name='Contacts',\n"
            "  nodes=[{'id': 'n1', 'node_type': 'action', "
            "'label': 'Send welcome email', 'action_type': 'send_email', "
            "'action_config': {'to': '{{ record.email }}', 'subject': "
            "'Welcome', 'body': 'Hi {{ record.name }}'}}]\n\n"
            "node_type values: action | if_else | switch | loop | "
            "parallel | end. Use control-flow types (if_else/switch/loop/"
            "parallel) only for branching; everything that DOES something "
            "is node_type='action' with an `action_type`.\n\n"
            "action_type values (REQUIRED for node_type='action' — the "
            "engine has handlers only for these; anything else is "
            "silently skipped):\n"
            "  send_email | send_notification | create_record | "
            "update_record | delete_record | if_condition | python | "
            "webhook | rest_api | approval | agent | tool.\n\n"
            "The `tool` action invokes an existing Pike Tool (action_config "
            "= {'tool_id': '<tool name or id>', 'input': {...}, 'result_key': "
            "'tool_result'}). Put the tool's exact display NAME in `tool_id` if "
            "you don't know its UUID — it's resolved to the real id on save "
            "(create the tool first with create_tool if needed). Use it for "
            "any SharePoint/Microsoft 365/"
            "external integration — those former native nodes are gone, "
            "wrap that logic in a Pike Tool and call it via 'tool'.\n\n"
            "**For anything custom that doesn't fit a built-in action, "
            "use action_type='python'** with the logic in "
            "action_config={'code': '...'}. Don't invent new action_type "
            "values — the engine will skip them at run time. Per-"
            "action_type config shapes are in the system prompt. Use "
            "update_workflow / save_workflow_steps later to edit an "
            "existing workflow."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "description": {"type": "string"},
                "trigger_type": {
                    "type": "string",
                    "enum": ["manual", "record_created", "record_updated", "record_deleted", "scheduled", "webhook"],
                },
                "table_name": {
                    "type": "string",
                    "description": "Required for record_created/record_updated/record_deleted triggers.",
                },
                "cron_expression": {
                    "type": "string",
                    "description": "Required when trigger_type == 'scheduled'. Standard 5-field cron, e.g. '0 9 * * *'.",
                },
                "trigger_config": {"type": "object"},
                "is_active": {"type": "boolean"},
                "nodes": {
                    "type": "array",
                    "minItems": 1,
                    "description": (
                        "Workflow steps. REQUIRED (non-empty list, every "
                        "trigger_type). Each node: {id, node_type, label, "
                        "action_type, action_config, next_step_id?, "
                        "branches?, loop_config?}. Local ids (e.g. 'n1') "
                        "are remapped to UUIDs server-side."
                    ),
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string"},
                            "node_type": {
                                "type": "string",
                                "enum": ["action", "if_else", "switch", "loop", "parallel", "end"],
                                "description": (
                                    "'action' = does something (requires action_type). "
                                    "if_else / switch / loop / parallel = control flow "
                                    "(branches/loop_config carry the logic, no action_type). "
                                    "'end' = terminate."
                                ),
                            },
                            "label": {"type": "string"},
                            "action_type": {
                                "type": "string",
                                "enum": [
                                    "send_email", "send_notification",
                                    "create_record", "update_record", "delete_record",
                                    "if_condition", "python", "webhook", "rest_api",
                                    "approval", "agent", "tool",
                                ],
                                "description": (
                                    "REQUIRED for node_type='action'. For anything "
                                    "the built-in actions don't cover, use 'python' "
                                    "with the code in action_config.code — never "
                                    "invent a new action_type."
                                ),
                            },
                            "action_config": {"type": "object"},
                            "next_step_id": {"type": ["string", "null"]},
                            "branches": {"type": "array", "items": {"type": "object"}},
                            "loop_config": {"type": "object"},
                        },
                        "required": ["id", "node_type"],
                    },
                },
                "flow_graph": {
                    "type": "object",
                    "description": "Optional raw React Flow state for UI reconstruction; safe to omit.",
                },
            },
            "required": ["name", "trigger_type", "nodes"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.create_workflow),
    },
    {
        "id": TOOL_ID_CREATE_SAVED_VIEW,
        "name": "ai_builder.create_saved_view",
        "description": (
            "Create a saved view on a table — covers kanban boards, calendars, "
            "timelines, workload charts, gantt charts, and traditional grid "
            "views. Each table can have multiple saved views; users switch "
            "between them in the table page header."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "table_name": {"type": "string", "description": "Display name of the backing table."},
                "name": {"type": "string", "description": "View display name."},
                "view_type": {
                    "type": "string",
                    "enum": ["grid", "kanban", "calendar", "timeline", "workload", "gantt"],
                    "description": "Visualization shape — kanban groups by a status field; calendar/timeline plot by date; workload/gantt show resource scheduling.",
                },
                "is_default": {
                    "type": "boolean",
                    "description": "If true, this becomes the table's default view (other defaults cleared).",
                },
                "filters": {"type": "object", "description": "Filter clauses applied when loading the view."},
                "sort_col": {"type": "string"},
                "sort_dir": {"type": "string", "enum": ["asc", "desc"]},
                "hidden_cols": {"type": "array", "items": {"type": "string"}},
                "col_order": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["table_name", "name", "view_type"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.create_saved_view),
    },
    {
        "id": TOOL_ID_ADD_WORKFLOW_TRIGGER,
        "name": "ai_builder.add_workflow_trigger",
        "description": (
            "Add an EXTRA trigger to an existing workflow. The first trigger "
            "is declared on create_workflow; use this to attach additional "
            "ways the same workflow can start — e.g. both a manual button "
            "and a daily 9am schedule, or both record-created and a webhook."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "workflow_name": {"type": "string", "description": "Display name of the existing workflow."},
                "trigger_type": {
                    "type": "string",
                    "enum": ["manual", "record_created", "record_updated", "record_deleted", "scheduled", "webhook"],
                },
                "name": {"type": "string", "description": "Optional friendly label for this trigger."},
                "table_name": {
                    "type": "string",
                    "description": "Required for record_created/record_updated/record_deleted triggers.",
                },
                "cron_expression": {
                    "type": "string",
                    "description": "Required when trigger_type == 'scheduled'. Standard 5-field cron.",
                },
                "trigger_config": {"type": "object"},
                "is_active": {"type": "boolean"},
                "concurrency_policy": {
                    "type": "string",
                    "enum": ["allow", "skip", "replace"],
                    "description": "How concurrent fires of this trigger are handled.",
                },
            },
            "required": ["workflow_name", "trigger_type"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.add_workflow_trigger),
    },
    {
        "id": TOOL_ID_CREATE_LOOKUP,
        "name": "ai_builder.create_lookup",
        "description": (
            "Create a reusable picklist (dropdown options). Static lookups "
            "carry hardcoded {value, label} pairs; SQL lookups derive options "
            "from a query.\n\n"
            "IMPORTANT: this only creates the option set — it does NOTHING on "
            "its own. Then link the column to it with add_link_field "
            "(links_to='lookup', target=<this list's name>, fill={...}); the "
            "link lives on the field so every grid and form shows the picker. "
            "Lookup lists are org-wide: any app in the org can use one."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "description": {"type": "string"},
                "lookup_type": {"type": "string", "enum": ["static", "sql"]},
                "options": {
                    "type": "array",
                    "description": "Required for static lookups. Each entry: {value, label}.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "value": {"type": "string"},
                            "label": {"type": "string"},
                        },
                        "required": ["value", "label"],
                    },
                },
                "sql_query": {"type": "string", "description": "Required for sql lookups."},
                "value_field": {"type": "string"},
                "label_field": {"type": "string"},
            },
            "required": ["name", "lookup_type"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.create_lookup),
    },
    {
        "id": TOOL_ID_CREATE_RELATIONSHIP,
        "name": "ai_builder.create_relationship",
        "description": (
            "Wire two tables with a physical relationship. The FK column "
            "ALWAYS lands on the MANY side, REFERENCES the ONE side's id, and "
            "is named after the ONE side ({one_slug}_id). Pick the "
            "relationship_type that matches your phrasing — both give the SAME "
            "result (a category_id column on Products):\n"
            "  • one_to_many — from_table = the ONE/parent, to_table = the "
            "MANY/child. 'One Category has many Products' → "
            "from_table='Categories', to_table='Products' → category_id on "
            "Products.\n"
            "  • many_to_one — from_table = the MANY/child, to_table = the "
            "ONE/parent. 'Many Products belong to one Category' → "
            "from_table='Products', to_table='Categories' → category_id on "
            "Products.\n"
            "1:1 behaves like one_to_many (FK on to_table). For M:N a junction "
            "table is provisioned. Match the direction carefully — the wrong "
            "direction puts the FK on the wrong table."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "from_table": {"type": "string", "description": "Table name. For one_to_many it's the ONE/parent; for many_to_one it's the MANY/child. See description."},
                "to_table": {"type": "string", "description": "Table name. For one_to_many it's the MANY/child; for many_to_one it's the ONE/parent. See description."},
                "relationship_type": {
                    "type": "string",
                    "enum": ["one_to_one", "one_to_many", "many_to_one", "many_to_many"],
                },
                "fk_column_name": {
                    "type": "string",
                    "description": "Optional FK column name (not M:N). Defaults to the ONE side's slug + '_id' (e.g. category_id).",
                },
            },
            "required": ["from_table", "to_table", "relationship_type"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.create_relationship),
    },
    {
        "id": TOOL_ID_SAVE_WORKFLOW_STEPS,
        "name": "ai_builder.save_workflow_steps",
        "description": (
            "Replace the step graph of an EXISTING workflow. New workflows "
            "should be created with `create_workflow(nodes=...)` in one "
            "atomic call — use this tool only for editing an existing "
            "workflow's steps. Sends the complete node list every time "
            "(replaces, not appends).\n\n"
            "Action types (canonical — anything else is silently skipped):\n"
            "  send_email | send_notification | create_record | "
            "update_record | delete_record | if_condition | python | "
            "webhook | rest_api | approval | agent | tool. See "
            "the system prompt for per-action_type action_config shapes."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "workflow_name": {"type": "string"},
                "nodes": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string", "description": "Local id like 's1'; remapped to UUID on save."},
                            "node_type": {
                                "type": "string",
                                "enum": ["action", "if_else", "switch", "loop", "parallel", "end"],
                            },
                            "label": {"type": "string"},
                            "action_type": {
                                "type": "string",
                                "enum": [
                                    "send_email", "send_notification",
                                    "create_record", "update_record", "delete_record",
                                    "if_condition", "python", "webhook", "rest_api",
                                    "approval", "agent", "tool",
                                ],
                                "description": (
                                    "REQUIRED for node_type='action'. For custom "
                                    "behavior, use 'python' with the code in "
                                    "action_config.code — never invent a new "
                                    "action_type."
                                ),
                            },
                            "action_config": {"type": "object"},
                            "next_step_id": {"type": ["string", "null"]},
                            "branches": {
                                "type": "array",
                                "description": "For if_else/switch nodes.",
                                "items": {"type": "object"},
                            },
                            "loop_config": {
                                "type": "object",
                                "description": "For loop nodes: {items_field, item_var, body_step_id}.",
                            },
                        },
                        "required": ["id", "node_type"],
                    },
                },
                "flow_graph": {
                    "type": "object",
                    "description": "Optional raw React Flow state for UI reconstruction; safe to omit.",
                },
            },
            "required": ["workflow_name", "nodes"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.save_workflow_steps),
    },
    {
        "id": TOOL_ID_INSERT_RECORDS,
        "name": "ai_builder.insert_records",
        "description": (
            "Insert seed records into an existing table. Use this right after "
            "creating a table so demos and prototypes feel populated on first "
            "open. Each record is a dict of column → value with the right "
            "Python types (numbers / dates / booleans, not strings).\n\n"
            "FOREIGN KEYS: fill them so rows are actually linked. Seed parent "
            "tables FIRST, then for a child's FK column (e.g. category_id on "
            "Products) pass the PARENT row's name as the value — the handler "
            "resolves the name to that parent's id. You may also pass the id "
            "directly. Leaving FK columns empty produces orphaned records.\n\n"
            "FILE / IMAGE / SVG columns: don't inline base64 bytes (you can't "
            "produce them anyway). Reference a user-uploaded attachment by "
            "filename with an `@` prefix — e.g. {\"image\": \"@inspection.jpg\"}. "
            "The tool resolves the reference to the attachment's bytes before "
            "writing. Use bare `@` when exactly one attachment is present and "
            "no filename is needed. SVG columns get auto-wrapped server-side "
            "so a JPG / PNG attached by the user lands as a valid SVG document."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "table_name": {"type": "string"},
                "records": {
                    "type": "array",
                    "items": {"type": "object"},
                    "description": (
                        "List of {column_name: value} dicts, one per row. "
                        "For file/image/svg columns, use `@filename` to reference "
                        "user-attached files instead of inlining bytes."
                    ),
                },
            },
            "required": ["table_name", "records"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.insert_records),
    },
    {
        "id": TOOL_ID_IMPORT_RECORDS_FROM_CSV,
        "name": "ai_builder.import_records_from_csv",
        "description": (
            "When the user attaches a CSV / XLSX file, call this to "
            "convert it into a Pike table in one shot: creates the table, "
            "infers a column for every CSV header (text / integer / number / "
            "date / boolean / email picked from sample values), and bulk-"
            "inserts every row. Prefer this over manually calling "
            "create_table_with_fields + insert_records — the handler reads the "
            "RAW attachment bytes (not just the text preview Claude sees), "
            "so all rows are imported even if the message preview was "
            "truncated.\n\n"
            "Files attached on EARLIER turns of the conversation stay "
            "available (e.g. the plan was made from the file, the build turn "
            "has no attachment) — pass the file name as `attachment_name`. "
            "If multiple files are attached, pass `attachment_name` to pick "
            "one. An Excel WORKBOOK can hold several sheets — each is its own "
            "data set: call this once per sheet you need, passing `sheet_name` "
            "(and `table_name`; it defaults to the sheet name). Without "
            "`sheet_name` a multi-sheet workbook is refused with the list of "
            "sheets. After importing, use the existing tools (create_form, "
            "create_report, create_dashboard, create_relationship, etc.) "
            "to build the rest of the app around the imported data."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "attachment_name": {
                    "type": "string",
                    "description": (
                        "File name of the attachment to import (e.g. "
                        "'customers.csv'). Omit if exactly one CSV/XLSX is "
                        "attached."
                    ),
                },
                "table_name": {
                    "type": "string",
                    "description": (
                        "Display name for the new table. Derived from the "
                        "filename when omitted (e.g. 'customers.csv' → 'Customers')."
                    ),
                },
                "description": {"type": "string"},
                "field_overrides": {
                    "type": "array",
                    "description": (
                        "Optional per-column type overrides. Each entry: "
                        "{'name': '<slugified-column-name>', 'field_type': "
                        "'text|integer|number|date|boolean|email|...'}."
                    ),
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "field_type": {"type": "string"},
                        },
                        "required": ["name", "field_type"],
                        "additionalProperties": False,
                    },
                },
                "max_rows": {
                    "type": "integer",
                    "description": "Cap on rows imported (default 5000).",
                },
                "sheet_name": {
                    "type": "string",
                    "description": (
                        "Excel only: the worksheet to import (the preview lists "
                        "every sheet). Required when the workbook has more than "
                        "one sheet with data."
                    ),
                },
            },
            "additionalProperties": False,
        },
        "code": _handler_source(_h.import_records_from_csv),
    },
    {
        "id": TOOL_ID_LOAD_HTML_DATASET,
        "name": "ai_builder.load_html_dataset",
        "description": (
            "Copy one embedded dataset from an attached HTML app into an EXISTING "
            "table. When the user attaches an .html file, its data arrays are split "
            "out and held server-side; the attachment summary lists them as "
            "'Dataset `NAME`: N rows …' with an import_id. Design and create the "
            "table first (create_table_with_fields, or reuse a matching table), "
            "then call this — the rows never pass through you, so NEVER retype "
            "them with insert_records.\n\n"
            "Keys are matched to fields automatically (the suggested field name "
            "from the summary, then the label); pass `field_map` only for keys you "
            "named differently. Values are converted to each field's type. Pass "
            "`upsert_key` (a unique field, e.g. the summary's key candidate) to "
            "update rows that already exist instead of duplicating them — always "
            "when loading into a table that already holds this data. The result "
            "reports skipped keys and values that didn't fit their type; fix the "
            "field and load again with the same upsert_key."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "import_id": {"type": "string", "description": "From the '[HTML app attachment: … — import_id: …]' summary."},
                "dataset": {"type": "string", "description": "Dataset name (the JS variable), e.g. 'RECORDS'."},
                "table_name": {"type": "string", "description": "Target table (name or display name). Must already exist."},
                "field_map": {
                    "type": "object",
                    "description": (
                        "Optional {js_key: field_name} for keys whose field you named "
                        "differently from the suggestion; map a key to null to skip it."
                    ),
                },
                "upsert_key": {
                    "type": "string",
                    "description": "Optional unique field name; rows whose value already exists are updated, not inserted.",
                },
            },
            "required": ["import_id", "dataset", "table_name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.load_html_dataset, _h._dataset_field_mapping, _h._coerce_json_value),
    },
    {
        "id": TOOL_ID_UPDATE_FIELD,
        "name": "ai_builder.update_field",
        "description": (
            "Modify an existing field — rename, change type, toggle required/"
            "unique/indexed, change formula. Use for incremental refinement "
            "when the user wants to tweak an existing column without rebuilding."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "table_name": {"type": "string"},
                "field_name": {"type": "string", "description": "Current field name."},
                "new_name": {"type": "string", "description": "Renames the column."},
                "field_type": {
                    "type": "string",
                    "enum": [
                        "text", "uuid", "number", "bigint", "smallint",
                        "decimal", "real", "double_precision", "date",
                        "datetime", "timestamptz", "time", "interval",
                        "boolean", "json", "jsonb", "file", "svg", "user",
                    ],
                },
                "is_required": {"type": "boolean"},
                "is_unique": {"type": "boolean"},
                "is_indexed": {"type": "boolean"},
                "formula": {"type": "string"},
                "label": {"type": "string"},
                "default_value": {
                    "type": "string",
                    "description": "Value new records get when none is given; null/empty clears it. Literal or token: {{current_user}}, {{current_user.name}}, {{current_user.email}}, {{today}}, {{now}}, {{uuid}}.",
                },
                "auto_populate": {
                    "type": "array",
                    "description": "User/lookup columns only: also fill other columns, e.g. [{source_column: 'email', target_field_name: 'user_email'}]. Prefer set_user_field for users.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "source_column": {"type": "string"},
                            "target_field_name": {"type": "string"},
                            "source": {"type": "string", "enum": ["user", "lookup"]},
                        },
                        "required": ["source_column", "target_field_name"],
                    },
                },
            },
            "required": ["table_name", "field_name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.update_field),
    },
    {
        "id": TOOL_ID_SET_USER_FIELD,
        "name": "ai_builder.set_user_field",
        "description": (
            "Make a column hold a USER, default it to the logged-in user, and "
            "copy that user's name / email into other columns — in one call. "
            "Use for any 'owner / assignee / submitted by / user_id' column and "
            "for requests like 'default user_id to the current user and fill "
            "user_name and user_email'. Creates the column and the target "
            "columns if missing. Applied by the server on every create path "
            "(forms, grid, API, imports, workflows); picking a different user "
            "later refreshes the copied columns."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "table_name": {"type": "string"},
                "field_name": {"type": "string", "description": "The user column, e.g. 'user_id' or 'owner'."},
                "default_to_current_user": {"type": "boolean", "description": "Default true."},
                "fill": {
                    "type": "object",
                    "description": "Columns to copy into: {full_name?: <column>, email?: <column>, id?: <column>}.",
                    "properties": {
                        "full_name": {"type": "string"},
                        "email": {"type": "string"},
                        "id": {"type": "string"},
                    },
                    "additionalProperties": False,
                },
                "create_missing_targets": {"type": "boolean", "description": "Default true — create missing target columns as text."},
                "convert_to_user_type": {"type": "boolean", "description": "Change an existing text/uuid column to type 'user' (renders a user picker). Default false."},
            },
            "required": ["table_name", "field_name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.set_user_field),
    },
    {
        "id": TOOL_ID_ADD_LINK_FIELD,
        "name": "ai_builder.add_link_field",
        "description": (
            "Create or configure a LINK column — a column that points at a user, "
            "a record in another table, or an option of a lookup list — in ONE "
            "call: what it links to, what it shows, and which of the linked "
            "thing's values to copy into other columns. Stored on the field, so "
            "every grid and form (in every app using the table) shows the "
            "picker and the server applies the copies on every write path. "
            "A missing table-link column is created as a real foreign key with "
            "a relationship (drill-down works). Use this instead of grid/form "
            "lookup_id / lookup_field_map / relation_field_map overrides."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "table_name": {"type": "string"},
                "field_name": {"type": "string", "description": "The link column, e.g. 'customer_id', 'status', 'owner'."},
                "links_to": {"type": "string", "enum": ["user", "table", "lookup"]},
                "target": {"type": "string", "description": "table: the linked table's name; lookup: the lookup list's name. Omit for user."},
                "show": {"type": "string", "description": "Table links: the linked table's column to display (e.g. 'name')."},
                "fill": {
                    "type": "object",
                    "description": "{<source column>: <column on this table>}. user → full_name/email/id; lookup → value/label/a lookup column; table → any column of the linked table. Missing target columns are created.",
                    "additionalProperties": {"type": "string"},
                },
                "default_to_current_user": {"type": "boolean", "description": "User links only. Default true."},
                "create_missing_targets": {"type": "boolean", "description": "Default true."},
            },
            "required": ["table_name", "field_name", "links_to"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.add_link_field),
    },
    {
        "id": TOOL_ID_DELETE_FIELD,
        "name": "ai_builder.delete_field",
        "description": (
            "Drop a column from a table. DESTRUCTIVE — the underlying DDL "
            "column is removed too. Refuses to delete system columns "
            "(id/created_at/updated_at/etc)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "table_name": {"type": "string"},
                "field_name": {"type": "string"},
            },
            "required": ["table_name", "field_name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.delete_field),
    },
    {
        "id": TOOL_ID_DELETE_TABLE,
        "name": "ai_builder.delete_table",
        "description": (
            "Delete a table and its physical DB backing. DESTRUCTIVE — all "
            "rows, forms, reports, and references to this table go too and "
            "the table ID is permanently gone. "
            "ONLY use this when the user explicitly wants to remove the table "
            "itself, not just its records. "
            "If the user wants to clear/delete records use delete_records instead "
            "— it preserves the table structure and keeps the same table ID. "
            "Confirm with the user before calling this."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "table_name": {"type": "string"},
            },
            "required": ["table_name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.delete_table),
    },
    {
        "id": TOOL_ID_UPDATE_FORM_LAYOUT,
        "name": "ai_builder.update_form_layout",
        "description": (
            "Customize a form beyond the flat field list — multi-step pages, "
            "child sections for parent-child data entry, success-on-submit "
            "behavior, and where related grids show (`related_layout`: "
            "'below' = under the header fields on one page, the default; "
            "'tabs' = each grid on its own tab, only when the user asks). "
            "Also where each child grid's rows OPEN (Form Builder › Related "
            "Grids › 'Rows open on'): `link_child_grids=true` points every "
            "child grid at its table's record page, fixing missing or wrong "
            "targets; `child_grid_pages` sets one explicitly (it must be a "
            "record page for that grid's table). `record_picker` sets what the "
            "form's 'Switch record' list shows and searches. "
            "Use after create_form when the user wants any non-trivial form layout."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "form_name": {"type": "string"},
                "description": {"type": "string"},
                "is_public": {"type": "boolean"},
                "steps_config": {
                    "type": "array",
                    "description": "Multi-step page config. List of step dicts.",
                    "items": {"type": "object"},
                },
                "child_sections": {
                    "type": "array",
                    "description": "Child-table sections rendered inline (e.g. line items on an order form).",
                    "items": {"type": "object"},
                },
                "success_config": {
                    "type": "object",
                    "description": "Post-submit behavior: redirect URL, message, etc.",
                },
                "related_layout": {
                    "type": "string",
                    "enum": ["below", "tabs"],
                    "description": "Where related grids show: 'below' the header fields (default) or on their own 'tabs'.",
                },
                "link_child_grids": {
                    "type": "boolean",
                    "description": "Point every child grid's rows at its table's record page.",
                },
                "record_picker": {
                    "description": (
                        "The form's 'Switch record' list: {title_field, detail_fields (up to 3), "
                        "search_fields} by column name; omitted keys are kept. 'auto' recomputes "
                        "all three from the table."
                    ),
                    "anyOf": [
                        {
                            "type": "object",
                            "properties": {
                                "title_field": {"type": "string"},
                                "detail_fields": {"type": "array", "items": {"type": "string"}, "maxItems": 3},
                                "search_fields": {"type": "array", "items": {"type": "string"}},
                            },
                            "additionalProperties": False,
                        },
                        {"type": "string", "enum": ["auto"]},
                    ],
                },
                "child_grid_pages": {
                    "type": "array",
                    "description": "Explicit row targets: [{grid_name, page_name}]; page_name '' clears one.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "grid_name": {"type": "string"},
                            "page_name": {"type": "string"},
                        },
                        "required": ["grid_name", "page_name"],
                    },
                },
            },
            "required": ["form_name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.update_form_layout),
    },
    {
        "id": TOOL_ID_ADD_DASHBOARD_WIDGET,
        "name": "ai_builder.add_dashboard_widget",
        "description": (
            "Attach a widget to an existing **page** (the tool is named "
            "add_dashboard_widget for legacy reasons, but the UI surface is "
            "a page). CALL THIS AFTER create_report / create_form / "
            "create_data_grid so the page actually shows something — pages "
            "created without widgets render as blank.\n\n"
            "Widget types and what they expect for `source_name`:\n"
            "  • 'count'  — KPI tile showing a single number. source_name is "
            "a TABLE name (the handler stores it in config.count_table_id). "
            "`title` is the KPI label shown below the number — pass a "
            "user-readable phrase like 'Open Deals', 'Total Customers'.\n"
            "  • 'data_grid' — tabular data on the page. source_name can be a "
            "TABLE name (a grid is auto-created over it) OR an existing "
            "DataGrid name. There is no raw 'table' widget — always use a "
            "data_grid for table data.\n"
            "  • 'chart' / 'map' / 'kanban' / 'schedule' / 'timesheet' — "
            "source_name is the matching Report's name.\n"
            "  • 'form' — source_name is a Form name.\n"
            "  • 'report' — source_name is a generic Report's name.\n"
            "  • 'section' — source_name is a Section's name (a reusable "
            "AI-built custom block; create it first via create_section). Use "
            "for functionality no standard widget covers.\n"
            "  • 'agent' — an embedded chat box. source_name is the NAME of an "
            "agent IN THIS APP (call create_agent first if there isn't one). "
            "REQUIRED: without it the widget renders a chat box that answers "
            "'Not Found' on the first message, so the call is REJECTED. The "
            "App Builder agent itself is not embeddable — it edits schemas.\n"
            "  • 'link' — a NAVIGATION BUTTON (no source_name needed). "
            "config.link_type picks what it does:\n"
            "      – 'page' (default): opens another page of this app. "
            "config.target_page = that page's NAME (resolved for you). For "
            "a call to action in context — NOT as a menu of the app's "
            "pages; the portal sidebar is the menu.\n"
            "      – 'back': one step back through where the user came from. "
            "Put one at the TOP of every hidden detail page so the user is "
            "never stranded; optional config.target_page is where it goes "
            "when there is no history (a shared deep link) — pass the main "
            "screen the page belongs to. Without it that case lands on the "
            "portal's home page.\n"
            "      – 'url': opens config.target_url in a new tab.\n"
            "    Plus button_label (defaults to the page name / 'Back' / "
            "'Open'), button_variant ('default' | 'outline' | 'secondary'), "
            "icon (a lucide name) and align ('left' | 'center' | 'right').\n"
            "  • 'stat_group' — the WHOLE KPI strip as ONE widget: "
            "config.stats = [{label, table, aggregate, measure, filters, "
            "format, icon, accent, caption, delta_date_field, "
            "delta_period}]. Each entry reads its own table (pass the "
            "table NAME) — or carries a fixed `value`. By default it "
            "COUNTS the rows; set aggregate: 'sum' | 'avg' | 'min' | 'max' "
            "plus `measure` (the numeric column) for money and averages, "
            "and `filters` = [{col, op, value}] to read only part of the "
            "table — so 'Open Pipeline' is aggregate:'sum', "
            "measure:'amount', filters:[{col:'stage', op:'neq', "
            "value:'Won'}]. Ops: eq, neq, gt, gte, lt, lte, contains, in "
            "(with `values`), between (with `value`/`value2`), is_empty, "
            "is_not_empty. Prefer this over four separate count widgets: "
            "the tiles align by construction instead of by row-packing "
            "luck.\n"
            "  • 'progress' — goal-vs-actual bars: config.progress_items = "
            "[{label, table (or a fixed `value`), target, aggregate, "
            "measure, filters, format, accent}] — the same aggregate / "
            "measure / filters vocabulary as `stats`, so a revenue bar is "
            "a `sum` against a target rather than a row count. Quota "
            "attainment, pipeline coverage, percent complete.\n"
            "  • 'list' — a SHORT record list (5 rows by default). "
            "source_name is a TABLE name; config takes list_title_field, "
            "list_meta_field, list_badge_field, list_sort_field, "
            "list_sort_dir, list_limit (1-25) — all OPTIONAL: the handler "
            "picks a title and a date column off the table when you leave "
            "them out, so name them only to override that. Use it for 'the "
            "5 latest X' "
            "— a data_grid wraps five values in a toolbar and a lot of "
            "chrome. Add config.record_page_id and each row opens that "
            "record page.\n"
            "  • 'activity' — the same source drawn as a dated timeline "
            "rail. Same source_name and list_* keys, plus "
            "config.list_date_field — the timestamp each entry is stamped "
            "with (auto-picked too; the widget is rejected only when the "
            "table has no date column at all, in which case use 'list').\n"
            "  • 'text' / 'rich_text' / 'divider' / 'spacer' / 'image' — "
            "LAYOUT PRIMITIVES. No source_name; everything they render "
            "lives in `config`. Use them to give a page structure instead "
            "of stacking bare data widgets.\n"
            "  • 'filter_bar' — a row of dropdowns that narrows the WHOLE "
            "page. source_name is the TABLE its controls filter: point it "
            "at the SAME table the charts and grids below it read, or it "
            "narrows nothing. config.filter_fields = [field names] chooses "
            "the controls; leave it out and the handler exposes the "
            "table's select / date / lookup / link columns. Every control is "
            "a pick list where it can be: a link column (e.g. employee_id → "
            "Employees) lists the linked records BY NAME, a lookup-linked "
            "column lists its options, and a text column with a short set of "
            "values (names, sites) lists the values present — prefer the "
            "LINK column over a copied name column. Put one at the TOP of "
            "any page dense enough that someone will want to ask 'just the "
            "North region' — otherwise the only way to filter a page is to "
            "click a chart slice, which only works for whatever happens to "
            "be charted.\n"
            "  • 'tabs' — ONE widget holding several PANELS the user "
            "switches between: config.panels = [{label, widgets: "
            "[{widget_type, source_name, title, config}, …]}]. Every child "
            "is built exactly like a top-level widget — same source_name "
            "rules, same config keys — and stacks full-width inside its "
            "panel. Use it to keep a long page one screen tall: 'Pipeline' "
            "/ 'Closed' / 'Forecast' beats three bands of scrolling. Max 6 "
            "panels, and a panel may NOT hold another 'tabs' or a "
            "'section'.\n"
            "  • 'action' — a BUTTON that RUNS A WORKFLOW. The only widget "
            "on a page that WRITES anything: everything else is a view. "
            "config.workflow is the workflow NAME (REQUIRED — a button "
            "with nothing behind it renders disabled), plus button_label, "
            "icon, accent, button_variant, confirm_text, success_message. "
            "Put one on a RECORD PAGE and the run receives THAT record's "
            "id, so 'Generate Quote' on an Account 360 page generates the "
            "quote for the account being viewed; on a normal page the "
            "workflow runs with no record. The workflow must already "
            "exist — call `create_workflow` first. A viewer whose role "
            "lacks permission to run it sees the button disabled, and the "
            "server re-checks on every click.\n\n"
            "APPEARANCE — a widget has NO title bar unless it asks for one, "
            "and sits on a surface only if its type reads better as a tile "
            "(see `chrome` and `frame` below — the defaults differ per "
            "type, and both are already right for most pages). These "
            "`config` keys work on EVERY widget type:\n"
            "  • chrome: 'none' | 'header' — a title bar. Visualisations "
            "(chart, map, kanban, schedule, timesheet) and the collection "
            "widgets (list, activity, progress) render one BY DEFAULT "
            "because a chart with no title is a picture of some bars and a "
            "list with no title is five anonymous rows; everything else "
            "defaults to 'none'. So: always give a chart, a board or a list "
            "a `title` that names the MEASURE ('Deals by Stage', "
            "'Revenue by Month', 'Newest Deals') — not the widget type "
            "('Chart') and not the "
            "report's internal name. Pass chrome:'none' on a visualisation "
            "only when a neighbouring heading already names it. Don't add "
            "chrome:'header' to everything else — a `stat_group` draws its "
            "own tiles and needs no title bar; that's what makes a page "
            "look like a form from 2005.\n"
            "  • frame: 'card' | 'outline' | 'filled' | 'none' — the "
            "surface a widget sits on. Visualisations (chart, map, kanban, "
            "schedule, timesheet), the collection widgets (list, activity, "
            "progress) and `count` KPI tiles sit on the theme's CARD "
            "surface BY DEFAULT, so they read as tiles beside a stat_group "
            "instead of as ink loose on the page; everything else defaults "
            "to 'none'. Pass frame:'none' to opt one out — a chart already "
            "inside a framed band, say. 'outline' is a border with no "
            "fill, 'filled' a tint with no border.\n"
            "  • border_color / bg_color: a hex ('#3b82f6'). border_color draws "
            "the frame in that colour, bg_color tints the background. The tint "
            "is applied at low alpha for you, so pass the FULL-strength brand "
            "hex rather than a pre-faded pastel and it stays readable on light "
            "and dark themes alike. Either key implies a frame, so a "
            "colour-coded tile needs no separate `frame`.\n"
            "  • pad: 'none' | 'sm' | 'md' | 'lg'; align: 'left' | 'center' "
            "| 'right'\n"
            "  • icon: a lucide icon name ('trending-up', 'users', "
            "'dollar-sign'); accent: a hex colour ('#3b82f6'). Together they "
            "are what make a KPI tile look designed rather than typed.\n"
            "  • visible_to_roles: a list of role NAMES "
            "(['Manager', 'Admin']). Anyone else doesn't see the widget, and "
            "a row whose widgets are ALL hidden collapses so no empty band is "
            "left behind. ⚠️ THIS HIDES, IT DOES NOT SECURE — the rows behind "
            "it stay readable through the table, a saved view and the API. "
            "Table, field and row permissions are the access boundary; reach "
            "for `set_role_permissions` when you mean security and this only "
            "when you mean layout. Org admins and the 'Admin' role always see "
            "everything, and a role name that doesn't exist in the app is "
            "REJECTED.\n"
            "  • refresh_seconds: re-read THIS widget's data every N seconds "
            "(MINIMUM 15 — anything lower is raised to 15). Polling stops "
            "while the browser tab is hidden. For 'this whole wallboard "
            "refreshes every minute', set it ONCE on the page instead: "
            "`update_dashboard_layout` accepts `layout.refresh_seconds`, and "
            "every widget inherits it unless it names its own.\n\n"
            "PRIMITIVE `config` keys:\n"
            "  • text — `text` (REQUIRED; plain text, a blank line starts a "
            "new paragraph, HTML is NOT rendered and shows literally), "
            "`text_secondary` (a muted subtitle), `text_variant`: 'title' | "
            "'heading' | 'subheading' | 'body' | 'caption'.\n"
            "  • image — `image_url` (REQUIRED; a publicly reachable URL. App "
            "attachments need a login and will NOT load for a published "
            "portal visitor), `image_fit`: 'contain' | 'cover', "
            "`image_height` (px), `image_rounded`.\n"
            "  • divider / spacer — `pad` controls how much room they take. A "
            "divider's `title`, if given, prints as a small label on the "
            "rule.\n"
            "  • rich_text — `rich_text` (REQUIRED). Markdown-ish: `#` and "
            "`##` headings, `- ` bullets, **bold**, *italic*, `code` and "
            "[label](https://…) links. Parsed into elements, never injected "
            "as HTML. Reach for this for a paragraph of narrative instead "
            "of building a custom section.\n"
            "  • count (a.k.a. 'stat', which is accepted as an alias) — "
            "`stat_size`: 'sm' | 'md' | 'lg', `stat_format`: 'number' | "
            "'compact' | 'currency' | 'percent' ('compact' renders 12400 as "
            "'12.4K' and keeps a 4-up KPI row on one line), `stat_caption` "
            "(a static helper line), plus `icon` and `accent`. For a real "
            "TREND set `delta_date_field` (a date/datetime field on the "
            "counted table) and optionally `delta_period`: 'week' | 'month' "
            "(default) | 'quarter' | 'year' — the widget then counts this "
            "period against the same slice of the previous one and prints "
            "the actual change. Never hand-write a trend into "
            "`stat_caption`. A `count` tile is not limited to counting "
            "either: `aggregate`: 'sum' | 'avg' | 'min' | 'max' with "
            "`measure` (the numeric column) makes it a total or an "
            "average, and `filters` = [{col, op, value}] narrows which "
            "rows it reads — so 'Open Pipeline' is ONE widget instead of a "
            "saved view you have to build first.\n"
            "  • chart — either source_name (a chart Report) or, PREFERRED, "
            "an inline `chart_spec`: {table (a table NAME), group_by (the "
            "field each bar/slice stands for), aggregate: 'count' (default) "
            "| 'sum' | 'avg' | 'min' | 'max', measure (the numeric field — "
            "REQUIRED unless aggregate is 'count'), type: 'bar' | "
            "'bar_horizontal' | 'line' | 'area' | 'pie' | 'donut' | "
            "'radar' | 'funnel' | 'gauge', format: "
            "'number' | 'compact' | 'currency' | 'percent', currency, "
            "x_label, y_label, target}. Four more keys shape that same "
            "spec and are worth reaching for:\n"
            "    · split_by — a SECOND field, drawn as its own series "
            "inside each category: 'revenue by month split_by region' gives "
            "one coloured series per region. Bar / line / area only; pie, "
            "donut, radar, funnel and gauge ignore it.\n"
            "    · stacked: true — those series stack into one bar instead "
            "of standing side by side. Stack when the TOTAL matters as much "
            "as the split; leave it off to compare the parts. It does "
            "nothing without split_by.\n"
            "    · sort: 'value_desc' (DEFAULT) | 'value_asc' | 'label_asc' "
            "| 'label_desc'. Use 'label_asc' for anything with a natural "
            "order — months, stages, sizes — where biggest-first scrambles "
            "the sequence the reader is looking for.\n"
            "    · limit — how many categories to keep. It DEFAULTS TO 20 "
            "and truncates SILENTLY: a chart over a field with 60 values "
            "draws 20 of them and says nothing about the rest. Raise it, or "
            "group by something coarser.\n"
            "  Every field named in group_by, measure or split_by must "
            "already exist on that table. The call is rejected if it "
            "doesn't, and the error names the real columns back to you.\n"
            "  'funnel' draws the categories "
            "sorted descending as tapering bands with the drop-off between "
            "each — the right shape for a stage-by-stage pipeline, which a "
            "bar chart of the same numbers does not convey. 'gauge' draws "
            "ONE number as a radial arc against `target` (pass it, or the "
            "gauge has nothing to fill towards): 'how far along are we', "
            "not 'how do these compare'. One call, and no separate report row that "
            "can drift out of step with the widget. Create a chart Report "
            "instead only when that chart must also exist on its own.\n"
            "  • action — `workflow` (REQUIRED; the NAME of an existing "
            "workflow, resolved for you — `create_workflow` it first if it "
            "isn't there yet), `button_label` (what the button says; "
            "defaults to the widget `title`, then to 'Run'), "
            "`button_variant`: 'default' | 'outline' | 'secondary' | "
            "'ghost' | 'destructive', `icon` (a lucide name), `accent` (a "
            "hex), `confirm_text` (shown in a confirm prompt before the "
            "run — use it for anything that emails, charges or deletes), "
            "`success_message` (what the toast says when the run "
            "finishes). No source_name. On a RECORD PAGE the run is handed "
            "that record's id automatically, which is what makes a "
            "per-record button worth having.\n\n"
            "LAYOUT — `col_span` is a 'max widgets per row' hint:\n"
            "  • col_span=1 → 4 widgets per row (KPI strip)\n"
            "  • col_span=2 → 2 widgets per row (side-by-side pair)\n"
            "  • col_span=4 → 1 widget per row (full-width)\n"
            "Default `col_span` per widget_type:\n"
            "  • count / link / action → 1 (KPI tiles and buttons, 4 share "
            "a row)\n"
            "  • image / list / activity / progress → 2 (half-width — these "
            "are narrow by nature and pair well)\n"
            "  • everything else (chart, map, form, agent, data_grid, report, "
            "kanban, schedule, timesheet, stat_group, text, rich_text, "
            "divider, spacer, filter_bar, tabs) → 4 (full-width, one per "
            "row)\n"
            "Pass col_span=2 EXPLICITLY on charts / kanbans / maps you want "
            "paired — their default is full-width, so a pair only happens if "
            "you ask for it. Keep data grids, forms and sections at 4.\n"
            "The handler packs adjacent calls with the SAME col_span hint "
            "into one row (up to capacity), so 4 sequential count widgets "
            "land side-by-side and 2 sequential col_span=2 charts land as a "
            "pair. Any change in col_span (or "
            "`force_new_row: true`) starts a fresh row. `row_height` "
            "defaults to 'auto' (content-driven) — leave it auto unless "
            "the user explicitly asks for a fixed height.\n\n"
            "UNEQUAL ROWS — `width` instead of `col_span`:\n"
            "col_span only ever cuts a row into EQUAL slices, so 'a wide "
            "chart with a narrow list beside it' is not expressible with it. "
            "`width` is: 'full' | 'three-quarters' | 'two-thirds' | 'half' | "
            "'one-third' | 'one-quarter', naming how much of the row THAT "
            "widget takes. Consecutive widgets pack until the row is full, so "
            "one call at width='two-thirds' followed by one at "
            "width='one-third' produces exactly that pair. Reach for it when "
            "a chart deserves the room and a list beside it only needs a "
            "column — it is the difference between a page that reads as a "
            "layout and one that reads as a stack of bands.\n"
            "A row is EITHER equal slots OR widths, never both: give every "
            "widget in a row a `width`, or none of them. Mixing the two "
            "starts a new row instead of packing. Widths apply from tablet "
            "width up; on a phone every cell stacks full-width, so never "
            "reach for 'one-quarter' expecting readable text on a phone.\n\n"
            "A good page does NOT open with a title `text` widget — the page "
            "shell prints the page name and its `description` for you, so a "
            "headline widget shows the title twice (the renderer drops a "
            "leading one that echoes the page name). Put that one-liner in "
            "create_dashboard's `description`. Open instead with ONE "
            "`stat_group` — up to 4 entries, each with an `icon`, an "
            "`accent` and format:'compact' — then, on a page dense enough "
            "to be worth narrowing, a `filter_bar` over the table the page "
            "is about, then a `divider`, then the charts (inline "
            "chart_spec, col_span=2, in pairs, each with a `drill_page` or "
            "`drill_grid` when a page showing the detail exists), then a "
            "`divider`, then the data grid the user actually works in. A "
            "short collection ('5 newest deals') belongs in a `list` or an "
            "`activity` feed, not a grid; anything with a target belongs in "
            "`progress`; a paragraph of explanation belongs in `rich_text`. "
            "Separate bands with a `divider` rather than giving every widget "
            "a header and a card. Apart from a pair of charts (or a "
            "list/activity pair), don't pack widgets side-by-side — "
            "full-width reads better and matches user expectations.\n"
            "A widget whose source is EMPTY renders a finished empty state "
            "(icon plus one line, sized to its content) — so never leave a "
            "widget off the page, or pad the layout around it, because a "
            "table has no rows yet.\n\n"
            "MASTER-DETAIL `config` keys (normally set for you by "
            "create_record_page — only pass them by hand when wiring an "
            "existing page):\n"
            "  • data_grid widget + `config: {record_page_id: '<page id>'}` "
            "— each row gets an 'open record' affordance that navigates to "
            "that page with ?record=<row id>.\n"
            "  • form widget + `config: {record_source: 'url'}` — the form "
            "loads the record named by the page's ?record= param instead of "
            "opening blank. That pair is what turns two ordinary pages into "
            "a list → record-page drill-down.\n"
            "  • ⚠️ A record page opens rows from EXACTLY ONE table — the "
            "table of the form on it. Point a Tasks list at an Accounts "
            "record page and every click lands on 'Record <id> not found', "
            "so the call is REJECTED naming both tables. Give each table "
            "its OWN record page (create_record_page(parent_table='tasks', "
            "…)) and point the list at that, or omit `record_page` and "
            "leave the rows non-clickable.\n\n"
            "DRILL-DOWNS — a number nobody can get behind is a dead end. "
            "These `config` keys take page and data-grid NAMES and the "
            "handler resolves them; a name that matches nothing is an "
            "ERROR, not a silent no-op:\n"
            "  • chart / kanban + `drill_page`: '<page name>' (or "
            "`drill_grid`: '<data grid name>') — clicking a slice, a bar "
            "or a board column reveals an 'Open Deals with Stage = Won' "
            "action that lands on the target ALREADY FILTERED by what was "
            "clicked.\n"
            "  • count + `drill_page` / `drill_grid` — the whole KPI tile "
            "becomes a link to the rows behind the number. A tile that "
            "leaves the user asking 'what ARE those 47?' should have "
            "one.\n"
            "  • data_grid / list / activity / kanban + `record_page`: "
            "'<page name>' — each row opens that record page with "
            "?record=<row id>.\n"
            "Wire these whenever a page showing the detail exists: build "
            "the detail page FIRST, then point at it by name from the "
            "summary page. Drill-downs are most of what separates an "
            "application from a poster of numbers.\n\n"
            "**IMPORTANT — metrics alone don't finish a page.** If you call "
            "`create_dashboard` and only follow it with a `stat_group` (or "
            "a row of `count` widgets), the user sees a strip of KPI tiles "
            "over empty space "
            "— that's a half-built page. EVERY page must have at least "
            "one substantive widget (chart, kanban, data_grid, report, form, "
            "map, schedule, timesheet, list, activity or agent) underneath "
            "the KPI row. "
            "Batch all the page's widgets — the metric strip AND the "
            "substantive ones — in a single assistant turn using parallel "
            "tool calls."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "dashboard_name": {
                    "type": "string",
                    "description": "Display name of the page (the parameter is named dashboard_name for legacy reasons).",
                },
                "widget_type": {
                    "type": "string",
                    "enum": [
                        "form", "report", "data_grid", "kanban", "schedule",
                        "chart", "map", "timesheet", "link", "count", "agent",
                        "section", "text", "divider", "spacer", "image",
                        "rich_text", "stat_group", "progress", "list",
                        "activity", "filter_bar", "tabs", "action",
                    ],
                    "description": (
                        "Visualization shape. There is NO 'table' widget. For "
                        "'count' widgets, source_name is a TABLE name (the KPI "
                        "counts records in that table). To show a table's data "
                        "on a page use a 'data_grid' widget — source_name may "
                        "be the TABLE name (a grid is auto-created over it) or "
                        "an existing DataGrid's name (call create_data_grid "
                        "first only when you want column overrides / a saved "
                        "view). For charts/maps/kanbans/schedules/timesheets, "
                        "source_name is the matching Report's name. For 'form' "
                        "widgets, source_name is a Form name. "
                        "'stat_group' (a whole KPI strip) and 'progress' "
                        "carry their entries in `config`; 'list' and "
                        "'activity' take a TABLE name and show a handful of "
                        "rows rather than a full grid. "
                        "'text' / 'rich_text' / 'divider' / 'spacer' / "
                        "'image' are layout primitives — no source_name, "
                        "everything they render comes from `config`. "
                        "'filter_bar' takes the TABLE name whose columns "
                        "its dropdowns filter and narrows every widget on "
                        "the page at once; 'tabs' takes no source_name and "
                        "carries its panels — each a label plus its own "
                        "widgets — in `config.panels`. 'action' is a BUTTON "
                        "that RUNS the workflow named in `config.workflow` "
                        "— the one widget that writes rather than reads; on "
                        "a record page the run receives that record."
                    ),
                },
                "source_name": {
                    "type": "string",
                    "description": "Display name of the resource the widget renders. See description for per-type rules.",
                },
                "title": {
                    "type": "string",
                    "description": "Widget title. For count widgets this is the KPI label ('Open Deals'). Defaults to source_name.",
                },
                "col_span": {
                    "type": "integer",
                    "enum": [1, 2, 3, 4],
                    "description": (
                        "Layout hint — controls how many widgets share a row: "
                        "1 → 4 per row (KPI strip), 2 → 2 per row, 4 → 1 per "
                        "row (full-width). Defaults: count/link/action=1; "
                        "image/list/activity/progress=2; everything "
                        "else=4 (full-width). Override only when you really "
                        "want a side-by-side layout."
                    ),
                },
                "width": {
                    "type": "string",
                    "enum": [
                        "full", "three-quarters", "two-thirds",
                        "half", "one-third", "one-quarter",
                    ],
                    "description": (
                        "How much of the row THIS widget takes — the only way "
                        "to build an UNEQUAL row. col_span cuts a row into "
                        "equal slices; width lets a chart at 'two-thirds' sit "
                        "beside a list at 'one-third'. Consecutive widgets "
                        "pack until the row is full. A row is either equal "
                        "slots or widths, never both: give every widget in a "
                        "row a width, or none of them. Widths apply from "
                        "tablet up; on a phone every cell stacks full-width."
                    ),
                },
                "tab_label": {
                    "type": "string",
                    "description": "Tab to append into. Auto-created if missing. Default = first existing tab or 'Overview'.",
                },
                "row_height": {
                    "type": "string",
                    "enum": ["auto", "short", "tall", "full"],
                    "description": (
                        "Row height. Default 'auto' — leave it there for KPI tiles, "
                        "stat_group, text, rich_text, progress, dividers and images: "
                        "they size to their content and IGNORE this setting, so asking "
                        "for 'short' on a KPI row changes nothing at all. Only a chart, "
                        "data_grid, kanban, schedule, map, "
                        "agent or section widget has anything to grow into. 'short' "
                        "(320px) and 'tall' (640px) are EXACT heights whose content "
                        "scrolls — they make a widget smaller as readily as bigger, so "
                        "use them when the user asks for a specific size or to keep a "
                        "long list from running down the page. 'full' is for a single "
                        "widget meant to fill the page."
                    ),
                },
                "force_new_row": {
                    "type": "boolean",
                    "description": "When true, always starts a new row instead of packing into the last one. Use to break visual groupings.",
                },
                "position": {
                    "type": "string",
                    "enum": ["bottom", "top"],
                    "description": (
                        "'bottom' (default) appends. 'top' puts the widget in its "
                        "own row ABOVE everything already on the tab — use it to "
                        "add a Back button to a page that is already built."
                    ),
                },
                "config": {
                    "type": "object",
                    "description": (
                        "Extra widget config merged into the widget. Most types "
                        "don't need this — count widgets get count_table_id from "
                        "source_name. Master-detail: data_grid widgets accept "
                        "`record_page_id` (row opens that page with ?record=<row "
                        "id>); form widgets accept `record_source: 'url'` (load "
                        "the record from the page's ?record= param). "
                        "create_record_page sets both automatically. "
                        "Appearance (any type): chrome ('none' default | "
                        "'header'), frame ('card' | 'outline' | 'filled' | "
                        "'none' — visualisations, list/activity/progress "
                        "and count tiles are framed by DEFAULT), "
                        "border_color / bg_color (hex; either one "
                        "implies a frame), pad, "
                        "align, icon, accent. Per-type: text → text (required) "
                        "/ text_secondary / text_variant; rich_text → "
                        "rich_text (required, markdown-ish); image → "
                        "image_url "
                        "(required, public URL) / image_fit / image_height / "
                        "image_rounded; count → stat_size / stat_format / "
                        "stat_caption / delta_date_field / delta_period; "
                        "chart → chart_spec (inline, preferred over a "
                        "separate Report; inside it, split_by / stacked / "
                        "sort / limit — limit DEFAULTS TO 20 and truncates "
                        "silently); stat_group → stats[]; progress → "
                        "progress_items[]; list and activity → "
                        "list_title_field / list_meta_field / "
                        "list_badge_field / list_date_field / "
                        "list_sort_field / list_sort_dir / list_limit; "
                        "count / stat_group / progress → aggregate + "
                        "measure + filters; filter_bar → filter_fields; "
                        "tabs → panels[]; action → workflow (a workflow "
                        "NAME, required) + button_label / button_variant / "
                        "confirm_text / success_message; link → link_type "
                        "('page' | 'back' | 'url') + target_page (a page NAME) "
                        "/ target_url + button_label / button_variant. "
                        "Drill-downs take "
                        "NAMES: "
                        "drill_page / drill_grid on chart, kanban and "
                        "count; record_page on data_grid, list, activity "
                        "and kanban. "
                        "See the tool description for values."
                    ),
                },
            },
            "required": ["dashboard_name", "widget_type"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.add_dashboard_widget),
    },
    {
        "id": TOOL_ID_UPDATE_REPORT,
        "name": "ai_builder.update_report",
        "description": (
            "Modify an existing report (rename, change report_type, swap chart "
            "sub-shape, update config, repoint at a different table). USE THIS "
            "INSTEAD OF create_report when the user is editing an existing chart "
            "or report — recreating produces stale-ID duplicates that break "
            "page widget references. Config is MERGED (not replaced), so "
            "partial updates leave other config keys intact."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "report_name": {"type": "string", "description": "Current report name (look-up key)."},
                "new_name": {"type": "string", "description": "Rename the report."},
                "report_type": {
                    "type": "string",
                    "enum": ["table", "summary", "chart", "map", "kanban", "schedule", "timesheet"],
                },
                "chart_type": {
                    "type": "string",
                    "enum": ["bar", "line", "pie", "area"],
                    "description": "When the report is (or becomes) a chart, set the chart sub-shape. Folded into config.chart_type.",
                },
                "table_name": {"type": "string", "description": "Repoint at a different source table."},
                "config": {
                    "type": "object",
                    "description": "Partial config to MERGE into the existing config (group_by, filters, columns, x_key, y_keys, etc).",
                },
            },
            "required": ["report_name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.update_report),
    },
    {
        "id": TOOL_ID_UPDATE_WORKFLOW,
        "name": "ai_builder.update_workflow",
        "description": (
            "Modify an existing workflow's metadata (rename, change description, "
            "flip trigger_type / table / cron_expression / is_active). USE THIS "
            "INSTEAD OF create_workflow when editing an existing workflow. To "
            "change the actions, call save_workflow_steps. To attach an "
            "ADDITIONAL trigger, call add_workflow_trigger."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "workflow_name": {"type": "string"},
                "new_name": {"type": "string"},
                "description": {"type": "string"},
                "table_name": {"type": "string", "description": "Repoint at a different table for record_* triggers."},
                "trigger_type": {
                    "type": "string",
                    "enum": ["manual", "record_created", "record_updated", "record_deleted", "scheduled", "webhook"],
                },
                "cron_expression": {
                    "type": "string",
                    "description": "Required when switching to trigger_type='scheduled'.",
                },
                "is_active": {"type": "boolean"},
            },
            "required": ["workflow_name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.update_workflow),
    },
    {
        "id": TOOL_ID_REMOVE_DASHBOARD_WIDGET,
        "name": "ai_builder.remove_dashboard_widget",
        "description": (
            "Surgically remove ONE widget from a **page** (tool named "
            "remove_dashboard_widget for legacy reasons), identified by its "
            "title, by source_name (the report/form/table it points at) or by "
            "widget_type. USE THIS when the user says \"remove X from the "
            "page\" — don't rebuild the whole page. If multiple widgets match, "
            "only the first is removed unless all_matches is true."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "dashboard_name": {
                    "type": "string",
                    "description": "Display name of the page (parameter named dashboard_name for legacy reasons).",
                },
                "title": {"type": "string", "description": "Widget title to match."},
                "source_name": {
                    "type": "string",
                    "description": "Report / form / table the widget points at. Resolved by name within this app.",
                },
                "widget_type": {
                    "type": "string",
                    "description": (
                        "Match by type, e.g. 'link'. Buttons have no title, so "
                        "this is how they are found; `title` then matches the "
                        "button's label."
                    ),
                },
                "all_matches": {
                    "type": "boolean",
                    "description": "Remove every matching widget, not just the first — e.g. all of a page's link buttons.",
                },
            },
            "required": ["dashboard_name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.remove_dashboard_widget),
    },
    {
        "id": TOOL_ID_CREATE_VALIDATION_RULE,
        "name": "ai_builder.create_validation_rule",
        "description": (
            "[LEGACY] Attach a validation rule to the old `table_validation_rules` "
            "store. Prefer `ai_builder.create_rule` (+ `ai_builder.bind_rule`) "
            "for new work — that's the unified Rules engine and supports "
            "validation / default / visibility / formula kinds with bindings."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "table_name": {"type": "string"},
                "name": {"type": "string", "description": "Rule display name."},
                "rule_type": {
                    "type": "string",
                    "enum": [
                        "required", "min_value", "max_value", "min_length",
                        "max_length", "regex", "unique", "cross_field", "custom_sql",
                    ],
                },
                "error_message": {"type": "string", "description": "Shown to the user when the rule fires."},
                "field_name": {"type": "string", "description": "Field the rule applies to (omit for table-wide rules)."},
                "trigger": {"type": "string", "enum": ["create", "update", "delete", "all"]},
                "rule_config": {"type": "object", "description": "Rule-type-specific config (pattern, min, max, expression, sql, etc)."},
                "is_active": {"type": "boolean"},
            },
            "required": ["table_name", "name", "rule_type", "error_message"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.create_validation_rule),
    },
    {
        "id": TOOL_ID_CREATE_DATA_GRID,
        "name": "ai_builder.create_data_grid",
        "description": (
            "Create a DataGrid backed by an existing table. This is the modern "
            "way to expose a table on a Page — the old `add_dashboard_widget` "
            "`type='table'` is deprecated; use a DataGrid widget instead. Grids "
            "support per-column overrides (display label, type override, lookup, "
            "linked form, width, hidden), save modes (cell/row/batch), and a "
            "default saved view. Newly-created grids start read-only — pass "
            "is_editable=true to allow inline editing.\n"
            "Two things are handled FOR you, so don't hand-roll them:\n"
            "  • the system/audit columns (id, created_at, updated_at, "
            "created_by, updated_by, created_on, updated_on) are hidden "
            "automatically — never list them in `column_overrides` unless you "
            "deliberately want one VISIBLE, which takes "
            "`{\"created_at\": {\"hidden\": false}}`;\n"
            "  • a DEFAULT SAVED VIEW is created automatically ('All <Table>', "
            "grid type, audit columns hidden) whenever the table has no default "
            "view yet, and the grid is pinned to it. Leave `default_view_id` "
            "out and do NOT call create_saved_view just to give a grid a "
            "default — you'd end up with two competing 'All X' views.\n"
            "Two display options are OFF unless you ask for them, and neither "
            "should be switched on by default:\n"
            "  • `freeze_first_column` pins the leading column so a row stays "
            "identifiable while the grid scrolls sideways — worth it only on a "
            "grid wide enough to scroll;\n"
            "  • `show_totals_row` adds the totals band under the rows, where "
            "a user puts a sum / average / count on any numeric column. The "
            "figures cover the page on screen, not the whole table, so turn it "
            "on for a grid the user described in those terms (\"show the "
            "total\", \"sum the hours\") — not for every grid that happens to "
            "have a number in it."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "table_name": {"type": "string", "description": "Display name of the backing table."},
                "name": {"type": "string", "description": "Grid display name."},
                "description": {"type": "string"},
                "is_editable": {"type": "boolean", "description": "Default false; flip to true for inline editing."},
                "save_mode": {"type": "string", "enum": ["cell", "row", "batch"]},
                "freeze_first_column": {
                    "type": "boolean",
                    "description": (
                        "Default false. Pin the leading column while the grid "
                        "scrolls sideways."
                    ),
                },
                "show_totals_row": {
                    "type": "boolean",
                    "description": (
                        "Default false. Show the totals band under the rows "
                        "(per-column sum / average / count over the page)."
                    ),
                },
                "default_view_id": {"type": "string", "description": "Optional saved view id."},
                "column_overrides": {
                    "type": "object",
                    "description": (
                        "Per-column overrides keyed by column name. Each entry "
                        "may set display_label, field_type_override, lookup_id, "
                        "linked_form_id, width, hidden, sort_order."
                    ),
                    "additionalProperties": True,
                },
            },
            "required": ["table_name", "name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.create_data_grid),
    },
    {
        "id": TOOL_ID_CREATE_RULE,
        "name": "ai_builder.create_rule",
        "description": (
            "Create a reusable rule in the unified Rules library. Four kinds: "
            "`validation` (SQL predicate, blocks save on FAIL), `default` "
            "(conditional or multi-column defaults: table_name + default_set_json "
            "[{field, value}] + optional condition_json + apply_to='table'; for a "
            "plain default use update_field default_value, for users use "
            "set_user_field), `visibility` (browser-evaluated "
            "predicate {field_id, operator, value} that shows/hides form fields), "
            "and `formula` (Pike formula expression that overrides a formula "
            "column's stored formula when bound). For a SQL-backed validation or "
            "formula, pass `view_name` to source the SQL from a saved View "
            "(create it with `ai_builder.create_view`) instead of inline SQL — a "
            "formula view should return one scalar per row, parameterized with "
            ":id / :<column>. After creating, attach to a form field, grid column, "
            "or workflow branch via `ai_builder.bind_rule`."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "kind": {"type": "string", "enum": ["validation", "default", "visibility", "formula"]},
                "description": {"type": "string"},
                "severity": {"type": "string", "enum": ["error", "warning", "info"], "description": "Validation only."},
                "table_name": {"type": "string", "description": "Optional scope-table for builder UI / autocomplete."},
                "view_name": {"type": "string", "description": "Optional: name of a saved SQL View to source the rule's SQL from (validation/formula). The view's SQL runs bound to each record's values (:id / :<column>); a formula view should return one scalar per row."},
                "predicate_sql": {"type": "string", "description": "Validation: SELECT returning 0 rows on PASS, rows on FAIL. Use {table} for the bound table. Ignored when view_name is set."},
                "default_value_template": {"type": "string", "description": "Default: ONE value for the column named in apply_to. Literal or tokens {{current_user}}, {{current_user.name}}, {{current_user.email}}, {{today}}, {{now}}, {{uuid}}, {{record.<col>}}."},
                "default_set_json": {
                    "type": "array",
                    "description": "Default: columns to set on new records, [{field: <column>, value: <literal or token>}]. Only empty columns are filled.",
                    "items": {
                        "type": "object",
                        "properties": {"field": {"type": "string"}, "value": {"type": "string"}},
                        "required": ["field", "value"],
                    },
                },
                "condition_json": {
                    "type": "object",
                    "description": "Optional 'when' gate: {all|any: [{field: <column>, operator: eq|neq|gt|lt|empty|not_empty, value}]}. The rule fires only when it matches.",
                    "additionalProperties": True,
                },
                "apply_to": {"type": "string", "description": "Binds the rule for you: 'table' (every save on table_name) or a column name (that grid column). Recommended for default rules."},
                "predicate_json": {
                    "type": "object",
                    "description": "Visibility: {field_id, operator: eq|neq|not_empty|empty, value}.",
                    "additionalProperties": True,
                },
                "formula_set_json": {
                    "type": "array",
                    "description": "Formula: columns to compute, [{field: <column>, expression: <Pike formula>}]. Needs table_name; the rule is bound to the table for you.",
                    "items": {
                        "type": "object",
                        "properties": {"field": {"type": "string"}, "expression": {"type": "string"}},
                        "required": ["field", "expression"],
                    },
                },
                "formula_expression": {"type": "string", "description": "Formula (single column): a Pike formula for the `apply_to` column. Stored as a field assignment; prefer formula_set_json."},
                "error_message_template": {"type": "string", "description": "Validation: human-facing message, supports {param} substitution."},
                "params_schema": {"type": "object", "description": "JSON map of :param_name placeholders.", "additionalProperties": True},
            },
            "required": ["name", "kind"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.create_rule),
    },
    {
        "id": TOOL_ID_CREATE_VIEW,
        "name": "ai_builder.create_view",
        "description": (
            "Create a reusable SQL View (the Views page) — a saved SELECT query "
            "over the app's tables. Views can be run by users and referenced by "
            "rules: pass the view's name as `view_name` to `ai_builder.create_rule` "
            "to back a validation or formula rule with this query. For a formula "
            "view, write a SELECT that returns ONE scalar per row and parameterize "
            "it with :id / :<column> (bound from the record at evaluation), e.g. "
            "`SELECT SUM(amount) FROM orders WHERE customer_id = :id`."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "sql_query": {"type": "string", "description": "A single SELECT statement. Reference tables by their physical names; use :id / :<column> placeholders for per-record values when used as a formula."},
            },
            "required": ["name", "sql_query"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.create_view),
    },
    {
        "id": TOOL_ID_ATTACH_DATA_GRID_TO_FORM,
        "name": "ai_builder.attach_data_grid_to_form",
        "description": (
            "Embed a DataGrid into a Form as a related-record section. Replaces the "
            "deprecated child_sections feature. The form's table must be the parent "
            "of a one-to-many relationship with the grid's table. If exactly one such "
            "relationship exists, relationship_id is auto-resolved."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "form_name": {"type": "string"},
                "grid_name": {"type": "string"},
                "relationship_id": {"type": "string", "description": "Optional — required only when multiple relationships exist."},
                "label": {"type": "string"},
                "tab_index": {"type": "integer"},
            },
            "required": ["form_name", "grid_name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.attach_data_grid_to_form),
    },
    {
        "id": TOOL_ID_CREATE_RECORD_PAGE,
        "name": "ai_builder.create_record_page",
        "description": (
            "Build a MASTER-DETAIL record page in ONE call: a parent record with "
            "its related child tables underneath it on ONE page (e.g. open a "
            "Company → its details in a header card, then NDAs / Opportunities / "
            "Contacts as tables below it; several children get a small tab strip "
            "below the header). "
            "This is the DEFAULT layout for any table that is the parent of "
            "one-to-many relationships — use it INSTEAD of creating a separate "
            "screen per child table.\n"
            "It composes the primitives for you: creates the parent form, sets "
            "its tabs, creates a DataGrid per child, attaches each grid to its "
            "tab (filtered to the open parent record), creates the record page, "
            "and creates a list page whose grid rows open that record page.\n"
            "PREREQUISITE: every child must already be linked to the parent by a "
            "one-to-many relationship (FK on the child) — call "
            "create_relationship first. Children with no relationship come back "
            "in `skipped` instead of failing the whole call.\n"
            "Re-running with the same names REFINES the existing form/page "
            "(tabs and attachments are rebuilt, not duplicated), so use it again "
            "to add or reorder tabs.\n"
            "Each child grid's rows drill into that child's own record page "
            "when there is one (wired both ways, whichever is built first). A "
            "child that has children of its own needs its own record page — "
            "call this again for it with list_page=false; the result's "
            "`children_needing_record_page` names them.\n"
            "Example: create_record_page(parent_table='Companies', children="
            "['NDAs', 'Opportunities', 'Contacts', 'Touchpoints'])."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "parent_table": {
                    "type": "string",
                    "description": "Display name of the parent table, e.g. 'Companies'.",
                },
                "children": {
                    "type": "array",
                    "description": (
                        "Child table names in tab order. Either plain strings "
                        "(['NDAs', 'Contacts']) or objects with a custom tab "
                        "label ([{'table_name': 'Touchpoints', 'label': 'Activity'}])."
                    ),
                    "items": {
                        "anyOf": [
                            {"type": "string"},
                            {
                                "type": "object",
                                "properties": {
                                    "table_name": {"type": "string"},
                                    "label": {"type": "string"},
                                },
                                "required": ["table_name"],
                                "additionalProperties": False,
                            },
                        ]
                    },
                },
                "form_name": {"type": "string", "description": "Optional. Defaults to the parent table name."},
                "page_name": {"type": "string", "description": "Optional record page name. Defaults to the singular parent ('Companies' → 'Company')."},
                "details_tab_label": {"type": "string", "description": "Optional. Defaults to 'Details'."},
                "list_page": {"type": "boolean", "description": "Optional, default true — also build the list page whose rows open the record page."},
                "list_page_name": {"type": "string", "description": "Optional. Defaults to the parent table name."},
            },
            "required": ["parent_table", "children"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.create_record_page),
    },
    {
        "id": TOOL_ID_UPDATE_DATA_GRID,
        "name": "ai_builder.update_data_grid",
        "description": (
            "Update an existing DataGrid (rename, toggle editability, change "
            "save_mode, adjust column_overrides).\n"
            "`column_overrides` is MERGED PER COLUMN: send only the columns you "
            "are changing. A column you don't mention keeps its current "
            "settings, and the hidden system/audit columns stay hidden. To make "
            "one of them visible, say so explicitly: "
            "`{\"created_at\": {\"hidden\": false}}`.\n"
            "This is also how you turn the two display options on or off for "
            "an existing grid: `freeze_first_column` (pin the leading column "
            "while the grid scrolls sideways) and `show_totals_row` (the "
            "totals band under the rows, per-column sum / average / count over "
            "the page on screen). Both are off unless someone turned them on, "
            "so send `true` when the user asks for one and `false` to take it "
            "away."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "grid_name": {"type": "string"},
                "new_name": {"type": "string"},
                "description": {"type": "string"},
                "is_editable": {"type": "boolean"},
                "save_mode": {"type": "string", "enum": ["cell", "row", "batch"]},
                "freeze_first_column": {
                    "type": "boolean",
                    "description": "Pin the leading column while the grid scrolls sideways.",
                },
                "show_totals_row": {
                    "type": "boolean",
                    "description": "Show the totals band under the rows.",
                },
                "default_view_id": {"type": "string"},
                "column_overrides": {
                    "type": "object",
                    "description": (
                        "Per-column overrides, merged per column over what the "
                        "grid already has. Columns you omit are untouched."
                    ),
                    "additionalProperties": True,
                },
                "replace_column_overrides": {
                    "type": "boolean",
                    "description": (
                        "Rarely needed. True discards every existing override "
                        "and stores exactly what you sent — a deliberate reset."
                    ),
                },
            },
            "required": ["grid_name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.update_data_grid),
    },
    {
        "id": TOOL_ID_LINK_RECORDS,
        "name": "ai_builder.link_records",
        "description": (
            "Fill a link column on EXISTING rows by matching a key column, in "
            "place — e.g. after importing Parts and Vendors sheets, point each "
            "part's vendor_id at the vendor whose vendor_code matches. Rows keep "
            "their ids, history, comments and attachments. Create the link first "
            "(create_relationship or add_link_field). NEVER delete and re-insert "
            "rows to set links. Returns how many rows were linked and any key "
            "values that matched nothing — tell the user about those."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "table_name": {"type": "string", "description": "Table holding the link column."},
                "link_field": {"type": "string", "description": "The link column to fill (e.g. vendor_id)."},
                "match_column": {"type": "string", "description": "Key column on this table (e.g. vendor_code)."},
                "target_column": {"type": "string", "description": "Key column on the linked table. Defaults to match_column."},
                "overwrite": {"type": "boolean", "description": "Also re-link rows that already have a link (default false)."},
            },
            "required": ["table_name", "link_field", "match_column"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.link_records),
    },
    {
        "id": TOOL_ID_DELETE_RELATIONSHIP,
        "name": "ai_builder.delete_relationship",
        "description": (
            "Remove a relationship between two tables (the reverse of "
            "create_relationship). DESTRUCTIVE — confirm with the user first. By "
            "default the FK column on the child goes too, with its link values; "
            "pass keep_column=true to keep the column and its values as a plain "
            "column (only the DB constraint and the designer link are removed). "
            "Form child grids that used the relationship are detached and listed "
            "in `detached_from_forms` — tell the user. Table order does not "
            "matter; pass fk_column_name when several relationships link the "
            "same two tables."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "from_table": {"type": "string", "description": "One of the two tables."},
                "to_table": {"type": "string", "description": "The other table."},
                "fk_column_name": {"type": "string", "description": "The FK column, to pick one of several relationships."},
                "keep_column": {"type": "boolean", "description": "Keep the FK column and its values as a plain column (default false)."},
            },
            "required": ["from_table", "to_table"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.delete_relationship),
    },
    {
        "id": TOOL_ID_UPDATE_TOOL,
        "name": "ai_builder.update_tool",
        "description": (
            "Change one of this app's tools in place — rename it, or replace its "
            "description, code or input_schema. Only the keys you pass change. "
            "Use this instead of creating a second tool beside it."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "The tool's current name."},
                "new_name": {"type": "string"},
                "description": {"type": "string"},
                "code": {"type": "string"},
                "input_schema": {"type": "object", "additionalProperties": True},
            },
            "required": ["name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.update_tool),
    },
    {
        "id": TOOL_ID_GET_TOOL,
        "name": "ai_builder.get_tool",
        "description": (
            "Read one of this app's tools in full — code, input_schema, the "
            "agents that carry it and the workflow steps that call it. "
            "inspect_schema lists tools without their code; call this before "
            "you change or fix a tool (then update_tool), and before creating "
            "a tool that might already exist under another name."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"name": {"type": "string", "description": "The tool's name."}},
            "required": ["name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.get_tool),
    },
    {
        "id": TOOL_ID_DELETE_AGENT,
        "name": "ai_builder.delete_agent",
        "description": (
            "Delete one of this app's agents (its chat history goes too). Refused while a workflow agent step runs it \u2014 change those steps first, or force=true. Confirm with the user first."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"name": {"type": "string"}, "force": {"type": "boolean", "description": "Delete even while still in use (default false)."}},
            "required": ["name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.delete_agent),
    },
    {
        "id": TOOL_ID_DELETE_LOOKUP,
        "name": "ai_builder.delete_lookup",
        "description": (
            "Delete a lookup (picklist) made in this app. Refused while a column, form field or grid column uses it \u2014 the error names each one \u2014 unless force=true. The built-in Roles lookup can't be deleted. Confirm with the user first."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"name": {"type": "string"}, "force": {"type": "boolean", "description": "Delete even while still in use (default false)."}},
            "required": ["name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.delete_lookup),
    },
    {
        "id": TOOL_ID_DELETE_DATA_GRID,
        "name": "ai_builder.delete_data_grid",
        "description": (
            "Delete a data grid; the table and its rows stay. Refused while a page shows it or a form embeds it as a child grid, unless force=true \u2014 which also removes those page widgets and form child grids (reported in removed_from). Confirm with the user first."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"name": {"type": "string"}, "force": {"type": "boolean", "description": "Delete even while still in use (default false)."}},
            "required": ["name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.delete_data_grid),
    },
    {
        "id": TOOL_ID_DELETE_SAVED_VIEW,
        "name": "ai_builder.delete_saved_view",
        "description": (
            "Delete a saved view of a table in this app. Grids that opened with it fall back to the table's default view."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"table_name": {"type": "string"}, "view_name": {"type": "string"}},
            "required": ["table_name", "view_name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.delete_saved_view),
    },
    {
        "id": TOOL_ID_DELETE_CUSTOM_ROLE,
        "name": "ai_builder.delete_custom_role",
        "description": (
            "Delete a custom role (built-in Viewer / Contributor / Admin can't be). Members and pending invites holding it must move: pass reassign_to=<another role name> and they move as part of the delete. Confirm with the user first \u2014 it changes what people can do."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"name": {"type": "string"}, "reassign_to": {"type": "string", "description": "Role that members and invites move to."}},
            "required": ["name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.delete_custom_role),
    },
    {
        "id": TOOL_ID_DELETE_TOOL,
        "name": "ai_builder.delete_tool",
        "description": (
            "Delete one of this app's tools. Agents that had it lose it "
            "(`removed_from_agents`). Refused when a workflow step calls the "
            "tool — change or remove those steps first (force=true deletes "
            "anyway and leaves them failing). Confirm with the user first."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "The tool's name."},
                "force": {"type": "boolean", "description": "Delete even if workflow steps call it (default false)."},
            },
            "required": ["name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.delete_tool),
    },
    {
        "id": TOOL_ID_UPDATE_RULE,
        "name": "ai_builder.update_rule",
        "description": (
            "Change an existing rule in place — its formula, condition, message, "
            "severity or name — instead of creating a second rule beside it. Only "
            "the keys you pass change. Use get_table_fields first: its `formula_rules` "
            "and per-column `computed_by` show which rule computes what."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "rule_name": {"type": "string"},
                "new_name": {"type": "string"},
                "description": {"type": "string"},
                "severity": {"type": "string", "enum": ["error", "warning", "info"]},
                "error_message_template": {"type": "string"},
                "predicate_sql": {"type": "string"},
                "default_value_template": {"type": "string"},
                "default_set_json": {"type": "array", "items": {"type": "object", "properties": {"field": {"type": "string"}, "value": {"type": "string"}}, "required": ["field", "value"]}},
                "condition_json": {"type": "object", "additionalProperties": True},
                "formula_set_json": {"type": "array", "items": {"type": "object", "properties": {"field": {"type": "string"}, "expression": {"type": "string"}}, "required": ["field", "expression"]}},
                "formula_expression": {"type": "string", "description": "Single expression; '' clears it."},
            },
            "required": ["rule_name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.update_rule),
    },
    {
        "id": TOOL_ID_DELETE_RULE,
        "name": "ai_builder.delete_rule",
        "description": "Delete a rule by name. Cascades to all bindings.",
        "input_schema": {
            "type": "object",
            "properties": {"rule_name": {"type": "string"}},
            "required": ["rule_name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.delete_rule),
    },
    {
        "id": TOOL_ID_UNBIND_RULE,
        "name": "ai_builder.unbind_rule",
        "description": "Remove a single rule binding (rule definition is kept).",
        "input_schema": {
            "type": "object",
            "properties": {
                "rule_name": {"type": "string"},
                "scope": {"type": "string", "enum": ["form_field", "grid_column", "workflow_step", "table"]},
                "scope_id": {"type": "string"},
            },
            "required": ["rule_name", "scope", "scope_id"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.unbind_rule),
    },
    {
        "id": TOOL_ID_DELETE_FORM,
        "name": "ai_builder.delete_form",
        "description": "Delete a form by name. Used when iterating on a build.",
        "input_schema": {
            "type": "object",
            "properties": {"form_name": {"type": "string"}},
            "required": ["form_name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.delete_form),
    },
    {
        "id": TOOL_ID_DELETE_REPORT,
        "name": "ai_builder.delete_report",
        "description": "Delete a report (table / chart / kanban / schedule / map) by name.",
        "input_schema": {
            "type": "object",
            "properties": {"report_name": {"type": "string"}},
            "required": ["report_name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.delete_report),
    },
    {
        "id": TOOL_ID_DELETE_DASHBOARD,
        "name": "ai_builder.delete_dashboard",
        "description": "Delete a page (parameter still named `dashboard_name` for legacy reasons).",
        "input_schema": {
            "type": "object",
            "properties": {"dashboard_name": {"type": "string"}},
            "required": ["dashboard_name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.delete_dashboard),
    },
    {
        "id": TOOL_ID_DELETE_WORKFLOW,
        "name": "ai_builder.delete_workflow",
        "description": "Delete a workflow (cascades steps + triggers).",
        "input_schema": {
            "type": "object",
            "properties": {"workflow_name": {"type": "string"}},
            "required": ["workflow_name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.delete_workflow),
    },
    {
        "id": TOOL_ID_DELETE_WORKFLOW_TRIGGER,
        "name": "ai_builder.delete_workflow_trigger",
        "description": "Remove a single trigger from a workflow (the workflow keeps running for other triggers).",
        "input_schema": {
            "type": "object",
            "properties": {
                "workflow_name": {"type": "string"},
                "trigger_name": {"type": "string"},
            },
            "required": ["workflow_name", "trigger_name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.delete_workflow_trigger),
    },
    {
        "id": TOOL_ID_ADD_FORM_FIELD,
        "name": "ai_builder.add_form_field",
        "description": (
            "Append one field to an existing form (vs `update_form_layout` "
            "which replaces every field). Display order auto-bumps to last."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "form_name": {"type": "string"},
                "field_name": {"type": "string", "description": "Column name on the form's table."},
                "label": {"type": "string"},
                "is_required": {"type": "boolean"},
                "step_number": {"type": "integer", "description": "Tab index (default 0)."},
                "col_span": {"type": "integer", "enum": [1, 2, 3, 4]},
            },
            "required": ["form_name", "field_name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.add_form_field),
    },
    {
        "id": TOOL_ID_UPDATE_FORM_FIELD,
        "name": "ai_builder.update_form_field",
        "description": (
            "Edit one form field's settings (label, required, read-only, col_span, "
            "field_type_override, lookup_id, step_number). To LOCK a field on the "
            "form use is_readonly=true — never put 'readonly' in "
            "field_type_override, which is a render TYPE (e.g. 'lookup'). Link "
            "columns (user / table / lookup links) already render their picker "
            "from the field's own settings: leave field_type_override empty."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "form_name": {"type": "string"},
                "field_name": {"type": "string"},
                "label": {"type": "string"},
                "is_required": {"type": "boolean"},
                "is_readonly": {"type": "boolean", "description": "Show the value but don't let users change it on this form."},
                "col_span": {"type": "integer", "enum": [1, 2, 3, 4]},
                "field_type_override": {"type": ["string", "null"]},
                "lookup_id": {"type": ["string", "null"]},
                "step_number": {"type": "integer"},
            },
            "required": ["form_name", "field_name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.update_form_field),
    },
    {
        "id": TOOL_ID_UPDATE_DASHBOARD_LAYOUT,
        "name": "ai_builder.update_dashboard_layout",
        "description": (
            "Replace a page's full layout JSON in one shot. Use for bulk "
            "rearranges (reordering widgets, moving them between tabs, "
            "renaming tabs). Prefer add_dashboard_widget / "
            "remove_dashboard_widget for single-widget changes. "
            "This REPLACES every widget on the page, so list all of them, in "
            "the order you want them, using the same widget_type / source_name "
            "vocabulary as add_dashboard_widget:\n"
            '{"tabs": [{"label": "Overview", "rows": ['
            '{"widgets": [{"widget_type": "count", "col_span": 1, '
            '"source_name": "<table>", "title": "Total Deals", '
            '"config": {"icon": "briefcase", "accent": "#6C63FF", '
            '"stat_format": "compact"}}]}, '
            '{"widgets": [{"widget_type": "chart", "col_span": 2, '
            '"source_name": "<report>"}, {"widget_type": "chart", '
            '"col_span": 2, "source_name": "<report>"}]}]}]}\n'
            "One row = one horizontal band; widgets sharing a row sit "
            "side-by-side. For an UNEQUAL band, give every widget in that row "
            'a `width` instead of a col_span — {"widgets": [{"widget_type": '
            '"chart", "width": "two-thirds", …}, {"widget_type": "list", '
            '"width": "one-third", …}]}. Widths and col_span must not be '
            "mixed within one row. Every source_name must already exist — the "
            "call is rejected (page untouched) if one doesn't resolve.\n"
            "`layout.refresh_seconds` (a sibling of `tabs`, MINIMUM 15) makes "
            "the WHOLE page re-read its data on that timer — the right place "
            "for 'this wallboard refreshes every minute', since every widget "
            "inherits it unless it sets its own `config.refresh_seconds`. "
            "Polling stops while the tab is hidden. Top-level keys this tool "
            "doesn't write (the page icon, its hidden flag) survive the "
            "replace."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "dashboard_name": {"type": "string"},
                "layout": {
                    "type": "object",
                    "description": (
                        'Full page layout: {"tabs":[{"label":…,"rows":'
                        '[{"widgets":[…]}]}]} — see the tool description. '
                        'May also carry "refresh_seconds" (min 15) beside '
                        '"tabs" as the page-wide auto-refresh cadence.'
                    ),
                    "additionalProperties": True,
                },
            },
            "required": ["dashboard_name", "layout"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.update_dashboard_layout),
    },
    {
        "id": TOOL_ID_QUERY_RECORDS,
        "name": "ai_builder.query_records",
        "description": (
            "Read records from a table. The agent uses this to inspect "
            "actual data (for example, when sizing a chart, deciding sample "
            "default values, or validating that an import landed correctly)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "table_name": {"type": "string"},
                "limit": {"type": "integer", "description": "Default 50, max 500."},
                "filter_col": {"type": "string"},
                "filter_val": {"type": "string"},
                "search": {"type": "string"},
                "sort_col": {"type": "string"},
                "sort_dir": {"type": "string", "enum": ["asc", "desc"]},
            },
            "required": ["table_name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.query_records),
    },
    {
        "id": TOOL_ID_DELETE_RECORDS,
        "name": "ai_builder.delete_records",
        "description": (
            "Delete records from a table. Use this after the user has confirmed "
            "a destructive delete (e.g. after the plan/consent flow showed them "
            "what will be removed). Pass `filters` to scope the delete to "
            "matching rows; omit filters ONLY when the user explicitly asked to "
            "delete ALL records in the table. Each filter is an object with "
            "`col` (column name), `op` ('eq'|'neq'|'lt'|'lte'|'gt'|'gte'|'contains'|'is_null'|'is_not_null'), "
            "and `val` (the comparison value, omit for is_null/is_not_null). "
            "Returns {deleted_count, table_name}."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "table_name": {"type": "string"},
                "filters": {
                    "type": "array",
                    "description": (
                        "List of filter conditions. All conditions are ANDed together. "
                        "Omit to delete every record in the table."
                    ),
                    "items": {
                        "type": "object",
                        "properties": {
                            "col": {"type": "string", "description": "Column name to filter on."},
                            "op": {
                                "type": "string",
                                "enum": ["eq", "neq", "lt", "lte", "gt", "gte", "contains", "is_null", "is_not_null"],
                            },
                            "val": {"description": "Value to compare against. Omit for is_null/is_not_null."},
                        },
                        "required": ["col", "op"],
                        "additionalProperties": False,
                    },
                },
            },
            "required": ["table_name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.delete_records),
    },
    {
        "id": TOOL_ID_CREATE_CUSTOM_ROLE,
        "name": "ai_builder.create_custom_role",
        "description": (
            "Create a custom role in this app cloned from a built-in role "
            "(Viewer / Contributor / Admin). Use this when the user describes "
            "permissions like 'sales reps see only their own deals'."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "description": {"type": "string"},
                "base_role": {"type": "string", "enum": ["Viewer", "Contributor", "Admin"]},
            },
            "required": ["name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.create_custom_role),
    },
    {
        "id": TOOL_ID_SET_FIELD_PERMISSION,
        "name": "ai_builder.set_field_permission",
        "description": (
            "Hide or lock (readonly) a field for a custom role on a specific table. "
            "One field per call. Only custom roles (ai_builder.create_custom_role) "
            "can be restricted. Passing neither flag as true removes the restriction."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "role_name": {"type": "string", "description": "Custom role name."},
                "table_name": {"type": "string"},
                "field_name": {"type": "string", "description": "Column name, e.g. 'base_salary'."},
                "hidden": {"type": "boolean"},
                "readonly": {"type": "boolean"},
            },
            "required": ["role_name", "table_name", "field_name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.set_field_permission),
    },
    {
        "id": TOOL_ID_SET_ROW_SECURITY,
        "name": "ai_builder.set_row_security_filter",
        "description": (
            "Restrict which rows a custom role can see (and edit/delete) on one "
            "table. Replaces that role's existing filter on the table. Not SQL: "
            "a list of conditions on the table's own columns, combined with "
            "`logic`. A user with that role sees only matching rows.\n"
            "Identify the signed-in user with a placeholder `value`:\n"
            "  • '{{current_user_email}}' — their login email (compared "
            "case-insensitively with eq/neq). Use this to match an Employees-"
            "style table's email column.\n"
            "  • '{{current_user}}' — their user id; matches `created_by` "
            "(the row's creator) or a user-type field.\n"
            "Child tables usually point at the person through a link column "
            "(e.g. `employee_id`). Filter them with op 'in_related': keep the "
            "row when the row it links to passes `related.conditions`. Example — "
            "employee sees own leave requests: {field: 'employee_id', op: "
            "'in_related', related: {table_name: 'Employees', conditions: "
            "[{field: 'email', op: 'eq', value: '{{current_user_email}}'}]}}. "
            "Manager sees their team's: same, with related.logic 'OR' and a "
            "second condition {field: 'manager_email', op: 'eq', value: "
            "'{{current_user_email}}'}. in_related goes one level deep, so the "
            "linked table must hold the identifying column itself.\n"
            "To keep a role off a table entirely, deny it with "
            "ai_builder.set_role_access instead. `clear: true` removes the filter."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "role_name": {"type": "string", "description": "Custom role name."},
                "table_name": {"type": "string"},
                "conditions": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "field": {"type": "string", "description": "Column name on this table."},
                            "op": {
                                "type": "string",
                                "enum": [
                                    "eq", "neq", "gt", "lt", "gte", "lte", "contains",
                                    "starts_with", "in", "is_null", "is_not_null",
                                    "in_related",
                                ],
                            },
                            "value": {
                                "description": (
                                    "Literal, list (for 'in'), or '{{current_user}}' / "
                                    "'{{current_user_email}}'. Omit for is_null / "
                                    "is_not_null / in_related."
                                ),
                            },
                            "related": {
                                "type": "object",
                                "description": "Only for op 'in_related'.",
                                "properties": {
                                    "table_name": {"type": "string", "description": "The table `field` links to."},
                                    "conditions": {
                                        "type": "array",
                                        "description": "Plain conditions on the linked table's columns (no nested in_related).",
                                        "items": {"type": "object"},
                                    },
                                    "logic": {"type": "string", "enum": ["AND", "OR"]},
                                },
                                "required": ["table_name", "conditions"],
                            },
                        },
                        "required": ["field", "op"],
                    },
                },
                "logic": {"type": "string", "enum": ["AND", "OR"]},
                "clear": {"type": "boolean"},
            },
            "required": ["role_name", "table_name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.set_row_security_filter),
    },
    {
        "id": TOOL_ID_SET_ROLE_ACCESS,
        "name": "ai_builder.set_role_access",
        "description": (
            "Allow or deny a custom role whole actions, overriding what it "
            "inherited from its base role. Two kinds of rule:\n"
            "  • table — {table_name, actions: [view|create|edit|delete], allowed}: "
            "what the role may do with that table's records. Use it to make "
            "reference lists (departments, leave types…) read-only for staff "
            "(deny create/edit/delete), or to hide a table entirely (deny view).\n"
            "  • page — {page_name, actions: ['view'], allowed: false}: hide a "
            "page (dashboard / module page) from the role's navigation and from "
            "direct links.\n"
            "  • form — {form_name, actions: ['run'], allowed}: saving through a "
            "form. A role with create/edit on the form's table can already save "
            "through it; use this to allow a form for a role WITHOUT table "
            "access, or allowed: false to take a form away.\n"
            "When a role should enter data (e.g. QEP creates Stock Requests with "
            "lines), grant create/edit on the header AND the line tables — the "
            "forms and grids on its pages then work.\n"
            "Row filters (set_row_security_filter) narrow WHICH rows a role sees; "
            "this decides WHETHER it may act on the table at all. Only custom "
            "roles can be changed. Other rules on the role are kept."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "role_name": {"type": "string", "description": "Custom role name."},
                "rules": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "table_name": {"type": "string"},
                            "page_name": {"type": "string"},
                            "form_name": {"type": "string"},
                            "actions": {
                                "type": "array",
                                "items": {"type": "string", "enum": ["view", "create", "edit", "delete", "run"]},
                            },
                            "allowed": {"type": "boolean"},
                        },
                        "required": ["actions", "allowed"],
                    },
                },
            },
            "required": ["role_name", "rules"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.set_role_access),
    },
    {
        "id": TOOL_ID_PUBLISH_APP,
        "name": "ai_builder.publish_app",
        "description": (
            "Snapshot the app's current schema as a new published version. "
            "Use this once the build is ready to ship to end users."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "release_notes": {"type": "string"},
            },
            "additionalProperties": False,
        },
        "code": _handler_source(_h.publish_app),
    },
    {
        "id": TOOL_ID_LIST_APP_VERSIONS,
        "name": "ai_builder.list_app_versions",
        "description": "List published versions of this app (newest first).",
        "input_schema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer"},
                "offset": {"type": "integer"},
            },
            "additionalProperties": False,
        },
        "code": _handler_source(_h.list_app_versions),
    },
    {
        "id": TOOL_ID_INSPECT_WORKFLOW,
        "name": "ai_builder.inspect_workflow",
        "description": (
            "Return the full snapshot of a workflow (meta + steps + triggers). "
            "Call this BEFORE editing a workflow — it's the only way to see "
            "current state without destructively replacing all steps via "
            "save_workflow_steps."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"workflow_name": {"type": "string"}},
            "required": ["workflow_name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.inspect_workflow),
    },
    {
        "id": TOOL_ID_LIST_WORKFLOW_RUNS,
        "name": "ai_builder.list_workflow_runs",
        "description": "List recent runs of a workflow (newest first) with status, duration, and error if any.",
        "input_schema": {
            "type": "object",
            "properties": {
                "workflow_name": {"type": "string"},
                "limit": {"type": "integer", "description": "Default 20, max 100."},
            },
            "required": ["workflow_name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.list_workflow_runs),
    },
    {
        "id": TOOL_ID_GET_WORKFLOW_RUN,
        "name": "ai_builder.get_workflow_run",
        "description": "Drill into one workflow run: run summary + per-step trace (action_type, status, duration, error, logs).",
        "input_schema": {
            "type": "object",
            "properties": {"run_id": {"type": "string"}},
            "required": ["run_id"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.get_workflow_run),
    },
    {
        "id": TOOL_ID_ADD_WORKFLOW_STEP,
        "name": "ai_builder.add_workflow_step",
        "description": (
            "Append a single step to an existing workflow without replacing "
            "the others. If `after_step_label` is set, the new step is "
            "spliced into the chain (predecessor.next_step_id → new, "
            "new.next_step_id → old next)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "workflow_name": {"type": "string"},
                "label": {"type": "string"},
                "node_type": {"type": "string", "enum": ["action", "if_else", "switch", "loop", "end"]},
                "action_type": {"type": "string"},
                "action_config": {"type": "object", "additionalProperties": True},
                "after_step_label": {"type": "string", "description": "Insert after this step (rewires next_step_id)."},
            },
            "required": ["workflow_name", "label", "node_type"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.add_workflow_step),
    },
    {
        "id": TOOL_ID_UPDATE_WORKFLOW_STEP,
        "name": "ai_builder.update_workflow_step",
        "description": (
            "Edit one step's settings. Pass only the keys you want to change. "
            "Targets the step by its current label within the named workflow. "
            "`action_config` is **shallow-merged** — passing `{code: '...'}` "
            "patches just the `code` key and keeps any other config keys "
            "(inputs, outputs, secret refs) intact. Set `replace_action_config: "
            "true` to wipe and replace the whole config dict instead. For "
            "single-key Python code edits, prefer `update_workflow_python_code` "
            "— narrower and clearer in run logs."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "workflow_name": {"type": "string"},
                "step_label": {"type": "string"},
                "label": {"type": "string"},
                "action_type": {"type": "string"},
                "action_config": {"type": "object", "additionalProperties": True},
                "replace_action_config": {"type": "boolean", "description": "Default false (shallow-merge); set true to replace the whole config dict."},
                "next_step_id": {"type": ["string", "null"]},
                "branches": {"type": "array", "items": {"type": "object", "additionalProperties": True}},
                "loop_config": {"type": "object", "additionalProperties": True},
                "node_type": {"type": "string"},
            },
            "required": ["workflow_name", "step_label"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.update_workflow_step),
    },
    {
        "id": TOOL_ID_UPDATE_WF_PYTHON_CODE,
        "name": "ai_builder.update_workflow_python_code",
        "description": (
            "Narrow tool — replace the Python code of a python-action step "
            "without touching any other action_config keys. Use this when "
            "iterating on a step's code; intent is obvious in run logs and "
            "there's zero risk of accidentally wiping inputs/outputs."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "workflow_name": {"type": "string"},
                "step_label": {"type": "string"},
                "code": {"type": "string", "description": "New Python code (full replacement)."},
            },
            "required": ["workflow_name", "step_label", "code"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.update_workflow_python_code),
    },
    {
        "id": TOOL_ID_DELETE_WORKFLOW_STEP,
        "name": "ai_builder.delete_workflow_step",
        "description": (
            "Delete one step. Auto-rewires `next_step_id` of any predecessor "
            "to skip the deleted step. Branch / loop references to the "
            "deleted step are NOT auto-fixed — the response surfaces affected "
            "step labels under `orphan_branch_refs` so the agent can patch them."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "workflow_name": {"type": "string"},
                "step_label": {"type": "string"},
            },
            "required": ["workflow_name", "step_label"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.delete_workflow_step),
    },
    {
        "id": TOOL_ID_ENABLE_WORKFLOW,
        "name": "ai_builder.enable_workflow",
        "description": "Set is_active=true on a workflow so its triggers start firing.",
        "input_schema": {
            "type": "object",
            "properties": {"workflow_name": {"type": "string"}},
            "required": ["workflow_name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.enable_workflow),
    },
    {
        "id": TOOL_ID_DISABLE_WORKFLOW,
        "name": "ai_builder.disable_workflow",
        "description": "Set is_active=false on a workflow (triggers stop firing).",
        "input_schema": {
            "type": "object",
            "properties": {"workflow_name": {"type": "string"}},
            "required": ["workflow_name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.disable_workflow),
    },
    {
        "id": TOOL_ID_TEST_WORKFLOW_STEP,
        "name": "ai_builder.test_workflow_step",
        "description": (
            "Run a single workflow step in isolation against a sample record. "
            "Useful for iterating on action_config without firing the whole "
            "workflow. NOTE: for action nodes, real side effects (emails, "
            "webhook calls, record writes) DO happen — use throw-away `record` "
            "values when iterating."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "workflow_name": {"type": "string"},
                "step_label": {"type": "string"},
                "record": {"type": "object", "additionalProperties": True},
                "context": {"type": "object", "additionalProperties": True},
            },
            "required": ["workflow_name", "step_label"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.test_workflow_step),
    },
    {
        "id": TOOL_ID_REVERT_APP_VERSION,
        "name": "ai_builder.revert_app_version",
        "description": "Restore the app's schema to a prior published version. Creates a new version entry that records the revert.",
        "input_schema": {
            "type": "object",
            "properties": {
                "version_number": {"type": "integer"},
            },
            "required": ["version_number"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.revert_app_version),
    },
    {
        "id": TOOL_ID_BIND_RULE,
        "name": "ai_builder.bind_rule",
        "description": (
            "Attach an existing rule (created via `create_rule`) to a form "
            "field, grid column, workflow step, or table. Pass NAMES and the "
            "ids are resolved for you: `table` → table_name; `grid_column` → "
            "table_name + field_name; `form_field` → form_name + field_name. "
            "`workflow_step` needs scope_id = the WorkflowStep id. A target that "
            "doesn't exist is rejected instead of silently never firing."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "rule_name": {"type": "string"},
                "scope": {"type": "string", "enum": ["form_field", "grid_column", "workflow_step", "table"]},
                "table_name": {"type": "string"},
                "field_name": {"type": "string", "description": "Column name (grid_column / form_field)."},
                "form_name": {"type": "string", "description": "Form name (form_field)."},
                "scope_id": {"type": "string", "description": "Raw id — only needed for workflow_step."},
                "params": {"type": "object", "description": "Optional binding-level param mappings.", "additionalProperties": True},
            },
            "required": ["rule_name", "scope"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.bind_rule),
    },
    {
        "id": TOOL_ID_UPDATE_APP_ICON,
        "name": "ai_builder.update_app_icon",
        "description": (
            "Set the icon + color shown for this app in the sidebar and apps "
            "list. Default is a generic LayoutDashboard — pick something that "
            "matches the app's purpose so users can recognize it at a glance. "
            "Call this once near the end of a build."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "icon": {
                    "type": "string",
                    "description": (
                        "Lucide-react icon name in PascalCase. Pick the one that "
                        "best fits the app's purpose: Users (CRM/people), "
                        "Briefcase (sales), Package (inventory/orders), "
                        "ShoppingCart (e-commerce), FileText (docs), Mail "
                        "(communications), Calendar (scheduling), Database "
                        "(data), BarChart2 (analytics), DollarSign (finance), "
                        "Truck (logistics), Wrench (tools/maintenance), "
                        "Building (real estate), Globe (international/locations), "
                        "Heart (healthcare/non-profit), Activity (operations), "
                        "Target (goals/CRM), Sparkles (AI/general)."
                    ),
                },
                "icon_color": {
                    "type": "string",
                    "description": "Hex (e.g. '#6C63FF') or CSS color name.",
                },
            },
            "required": ["icon"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.update_app_icon),
    },
    {
        "id": TOOL_ID_CONFIGURE_PORTAL,
        "name": "ai_builder.configure_portal",
        "description": (
            "Configure the PUBLISHED PORTAL — what end users see around this "
            "app's pages at its published URL. Applies immediately; no "
            "republish needed. Every setting is optional and only the ones you "
            "pass change, so it is safe to call repeatedly.\n\n"
            "Use it when the user talks about how the app LOOKS to its end "
            "users rather than what it does: 'hide the sidebar', 'open on the "
            "Dashboard page', 'the portal is too cluttered', 'turn off the AI "
            "chat bubble for this app'.\n\n"
            "Setting `home_page` is worth volunteering near the end of a build: "
            "without it the portal opens on whichever page happens to sort "
            "first, which moves when pages are renamed or reordered.\n\n"
            "For a branded header or nav bar, do NOT set `shell_page` by hand — "
            "call create_custom_page with variant='shell', which builds the "
            "page and wires it up in one step."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "nav_mode": {
                    "type": "string",
                    "enum": ["sidebar", "tabs", "none"],
                    "description": (
                        "How the portal lists its pages. 'sidebar' (default) is a "
                        "collapsible list down the left. 'tabs' puts them in the "
                        "header — good for six or fewer pages, and it gives a phone "
                        "back the 220px the sidebar costs. 'none' removes built-in "
                        "navigation entirely, for a single-page portal or one whose "
                        "pages link to each other."
                    ),
                },
                "theme": {
                    "type": "string",
                    "enum": list(_h._PORTAL_THEMES),
                    "description": (
                        "The palette the portal OPENS in, so the app has a look "
                        "of its own instead of inheriting whatever the viewer "
                        "last picked somewhere else. Worth setting on every "
                        "build: choose one that suits the domain rather than "
                        "the first in the list — finance and operations read "
                        "well dark ('midnight', 'ocean'), field and "
                        "sustainability work in green ('sage', 'forest'), "
                        "healthcare and education in light blue ('sky'), "
                        "hospitality and retail warm ('sand', 'blush'). "
                        "'system' follows the viewer's device. It is a DEFAULT, "
                        "not a lock: where show_theme_toggle is on, the user's "
                        "own pick still wins and is remembered."
                    ),
                },
                "home_page": {
                    "type": "string",
                    "description": (
                        "Name or id of the page the portal opens on. A hidden page is "
                        "allowed. Pass an empty string to clear it and fall back to "
                        "the first visible page."
                    ),
                },
                "shell_page": {
                    "type": "string",
                    "description": (
                        "Name or id of an existing CUSTOM page to render as chrome "
                        "around every other page. While set, nav_mode is ignored — the "
                        "shell provides the navigation. Empty string clears it. Prefer "
                        "create_custom_page(variant='shell')."
                    ),
                },
                "shell_position": {
                    "type": "string",
                    "enum": ["top", "left"],
                    "description": "Where the shell sits: a band above the page (default) or a rail beside it.",
                },
                "shell_size": {
                    "type": "integer",
                    "description": "Shell band height (top) or rail width (left), in px. 32-320, default 64.",
                },
                "show_search": {"type": "boolean", "description": "The portal's search box and its ⌘K shortcut. Default true."},
                "show_notifications": {"type": "boolean", "description": "The notifications bell. Default true."},
                "show_ai_chat": {"type": "boolean", "description": "The floating AI assistant bubble. Default true."},
                "show_theme_toggle": {"type": "boolean", "description": "The per-user theme picker. Default true."},
                "show_all_apps": {"type": "boolean", "description": "The link back to the portal's app list. Default true."},
                "show_version_badge": {"type": "boolean", "description": "The published version number beside the app name. Default true."},
                "show_breadcrumb": {
                    "type": "boolean",
                    "description": (
                        "The breadcrumb above the page: a trail of where the user "
                        "has actually been, each step clickable, showing nothing "
                        "while they are on the home page. Default true. It is the "
                        "only way out of a record page or a drill-down on a device "
                        "with no browser chrome (an installed PWA, a kiosk, most "
                        "tablets), so leave it on."
                    ),
                },
                "hide_pages": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "Page names (or ids) to take OUT of the sidebar / tabs — "
                        "only the DETAIL screens (record pages, drill targets), so "
                        "the sidebar lists the main ones. They stay reachable from link buttons, "
                        "drill-downs and record targets. Stored on each page, so "
                        "unlike the other settings it reaches end users with the "
                        "next publish_app."
                    ),
                },
                "show_pages": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Page names (or ids) to put back in the navigation. Also takes effect on the next publish_app.",
                },
            },
            "additionalProperties": False,
        },
        "code": _handler_source(_h.configure_portal),
    },
    {
        "id": TOOL_ID_AUDIT_APP,
        "name": "ai_builder.audit_app",
        "description": (
            "Check the WHOLE app for what makes a build look unfinished, and "
            "get back a server-verified list of what is still wrong. Takes no "
            "input — it always audits the app you are building.\n\n"
            "CALL THIS BEFORE TELLING THE USER THE APP IS DONE. `ready` is "
            "false while any blocker stands, and a blocker means someone "
            "opening the app will find something broken or missing: a table no "
            "page shows, a page with no widgets, a chart pointing at a column "
            "that was renamed out from under it, a workflow with no steps or "
            "no trigger, a lookup nothing uses.\n\n"
            "Each finding carries the exact tool call that resolves it. Fix "
            "every blocker and call this again — a second pass is normal and "
            "costs nothing.\n\n"
            "Warnings (an empty table, an inactive workflow, no home page, no "
            "icon, no theme) are judgement calls rather than faults. Fix the "
            "ones that apply and tell the user about any you leave."
        ),
        "input_schema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        "code": _handler_source(
            _h.audit_app, _h._finding, _h._reachable_table_ids, _h._parent_table_ids,
        ),
    },
    {
        "id": TOOL_ID_UPDATE_DASHBOARD_ICON,
        "name": "ai_builder.update_dashboard_icon",
        "description": (
            "Set the icon + color shown for a **page** in the app sidebar "
            "(tool named update_dashboard_icon for legacy reasons). "
            "Use distinct icons across pages so users can scan-navigate. "
            "Stored on the page's layout — preserves existing tabs/widgets."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "dashboard_name": {
                    "type": "string",
                    "description": "Display name of the page (parameter named dashboard_name for legacy reasons).",
                },
                "icon": {
                    "type": "string",
                    "description": (
                        "Lucide-react icon name in PascalCase (same set as "
                        "update_app_icon: Users, Briefcase, Package, BarChart2, "
                        "Calendar, Globe, etc)."
                    ),
                },
                "icon_color": {
                    "type": "string",
                    "description": "Hex (e.g. '#6C63FF') or CSS color name.",
                },
            },
            "required": ["dashboard_name", "icon"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.update_dashboard_icon),
    },
    {
        "id": TOOL_ID_CREATE_AGENT,
        "name": "ai_builder.create_agent",
        "description": (
            "Create a user-defined agent inside this app. The new agent shows "
            "up on the Agents page and is usable from any chat widget the app "
            "exposes. Optionally attach tools at creation via `tool_names` — "
            "each name is resolved against (a) tools defined in this app and "
            "(b) platform system tools like 'ai_builder.create_form' or "
            "'ai_builder.create_report'. Use this when the user asks for a "
            "purpose-built assistant (a sales coach, a triage bot, a code "
            "reviewer, etc); for a general App Builder, point them at the "
            "existing system agent instead.\n\n"
            "Strong recommendation: ALWAYS pass `system_prompt`. Without it, "
            "the agent has no role definition and falls back to a generic "
            "Claude conversation, which is rarely what the user wants. The "
            "default model is Haiku 4.5 (fast + cheap); upgrade to Sonnet only "
            "when reasoning quality matters."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Display name shown in the agent list."},
                "description": {"type": "string", "description": "One-liner shown under the agent's name."},
                "system_prompt": {
                    "type": "string",
                    "description": (
                        "The agent's role/instructions. Strongly recommended — "
                        "without it the agent has no defined behavior."
                    ),
                },
                "model": {
                    "type": "string",
                    "description": (
                        "Anthropic model id. Defaults to "
                        "'claude-haiku-4-5-20251001' (fast + cheap). Use "
                        "'claude-sonnet-5-5' when reasoning matters."
                    ),
                },
                "max_tokens": {
                    "type": "integer",
                    "description": "Max output tokens per turn. Default 2048.",
                },
                "tool_names": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "Tools to attach at creation. Each entry is a tool "
                        "name — system tool names look like "
                        "'ai_builder.create_form'; user tools use their "
                        "display name. Unknown names raise an error so the "
                        "agent isn't created half-wired."
                    ),
                },
            },
            "required": ["name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.create_agent),
    },
    {
        "id": TOOL_ID_CREATE_TOOL,
        "name": "ai_builder.create_tool",
        "description": (
            "Create a user-defined tool inside this app — only after checking "
            "inspect_schema's `tools`: to fix or change an existing tool use "
            "get_tool + update_tool instead. The tool can then be "
            "attached to agents (either at create_agent time via `tool_names`, "
            "or later from the Agents page) and invoked when those agents run. "
            "Use this when the user wants a custom skill their agent should "
            "have — domain-specific calculations, formatting helpers, "
            "data transforms. For built-in capabilities (creating tables, "
            "forms, workflows), attach the existing 'ai_builder.*' system "
            "tools via create_agent's `tool_names` instead.\n\n"
            "**RUNTIME CONTRACT for `code` (READ BEFORE WRITING ANY CODE):**\n"
            "  • Inputs arrive in a variable named `input` (a dict matching "
            "    `input_schema`). Read fields with `input['key']` — do NOT "
            "    define a function or expect parameters.\n"
            "  • Assign the answer to a variable named `result` "
            "    (JSON-serializable: dict / list / str / number / bool / None).\n"
            "  • `print(...)` is captured into logs, not stdout.\n"
            "  • Real Python — full builtins, real `open()`, real network. "
            "    Pre-imported for convenience: `re, json, base64, io, "
            "    datetime, math, random, string, time, collections, "
            "    dataclasses, itertools, functools, zlib, struct` — use "
            "    these directly with no `import` line. Any other module "
            "    installed in the backend venv (e.g. `requests`, `httpx`, "
            "    `urllib`, `hashlib`, `hmac`, `os`) is importable normally.\n"
            "  • Outbound HTTP is supported — when the user asks for a REST "
            "    call, WRITE the real `requests.get(url, headers=...)` / "
            "    `httpx.post(...)` code. Do NOT emit a "
            "    `{'status':'stub', ...}` placeholder; the runtime can make "
            "    the call.\n"
            "  • **API keys & secrets** — never put credentials in "
            "    `input_schema` (they'd flow through agent transcripts and "
            "    audit logs). Read them from the `secrets` global instead: "
            "    `token = secrets.get(\"QB_USER_TOKEN\")`. If the user "
            "    mentions an API key or token by name (e.g. \"Quickbase "
            "    token\", \"SendGrid key\"), assume they will create a "
            "    matching app secret named `QB_USER_TOKEN`, "
            "    `SENDGRID_API_KEY`, etc., and TELL them the exact secret "
            "    name your code expects. `secrets.get(...)` returns None "
            "    if the secret is missing — check for that and return a "
            "    clear `{\"error\": \"secret X not set\"}` result so the "
            "    agent can ask the user to add it.\n\n"
            "Example — a tool that scores a lead based on input fields:\n"
            "  name='score_lead', description='Returns a 0-100 lead score',\n"
            "  input_schema={'type':'object','properties':{'budget':{'type':'number'},"
            "'urgency':{'type':'string'}},'required':['budget','urgency']},\n"
            "  code='score = min(100, int(input[\"budget\"]/1000))\\n"
            "if input[\"urgency\"] == \"high\": score += 20\\n"
            "result = {\"score\": min(score, 100)}'\n\n"
            "Example — a tool that calls an external REST API and reads "
            "the auth token from app secrets (the user creates a secret "
            "named QB_USER_TOKEN in App Settings → Secrets):\n"
            "  name='fetch_qb_fields', description='List fields for a Quickbase table',\n"
            "  input_schema={'type':'object','properties':{'table_id':{'type':'string'},"
            "'realm':{'type':'string'}},'required':['table_id','realm']},\n"
            "  code='import requests\\n"
            "token = secrets.get(\"QB_USER_TOKEN\")\\n"
            "if not token:\\n"
            "    result = {\"error\": \"Add a secret named QB_USER_TOKEN in App Settings\"}\\n"
            "else:\\n"
            "    r = requests.get(\\n"
            "        f\"https://api.quickbase.com/v1/fields?tableId={input[\\\"table_id\\\"]}\",\\n"
            "        headers={\"QB-Realm-Hostname\": input[\"realm\"],\\n"
            "                 \"Authorization\": f\"QB-USER-TOKEN {token}\"},\\n"
            "        timeout=15,\\n"
            "    )\\n"
            "    r.raise_for_status()\\n"
            "    result = r.json()'"
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "description": (
                        "Tool identifier. The agent invokes the tool by this "
                        "name, so prefer snake_case ('lookup_zip_code') over "
                        "spaces."
                    ),
                },
                "description": {
                    "type": "string",
                    "description": (
                        "What the tool does. Claude reads this to decide "
                        "when to call the tool — be specific about inputs, "
                        "outputs, and when it's the right choice."
                    ),
                },
                "code": {
                    "type": "string",
                    "description": (
                        "Executable Python body. Receives `input_data` (dict) "
                        "and returns a JSON-serializable result. Leave empty "
                        "for a stub the user will fill in via the Tools page."
                    ),
                },
                "input_schema": {
                    "type": "object",
                    "description": (
                        "JSON Schema describing accepted inputs. Use type='object' "
                        "with `properties` + `required`. Strict schemas help "
                        "Claude pass correctly-shaped inputs."
                    ),
                },
            },
            "required": ["name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.create_tool),
    },
    {
        "id": TOOL_ID_RUN_WORKFLOW,
        "name": "ai_builder.run_workflow",
        "description": (
            "Fire an existing workflow in this app by its display name and "
            "return the run result.\n\n"
            "WHEN TO USE: prefer a workflow over a user-defined tool whenever "
            "the action writes to Pike tables (create/update/delete records) "
            "or sends emails — workflows are the supported, audited path for "
            "those side effects. User-defined tools CAN make outbound HTTP "
            "calls directly (their code runs real Python with `requests` / "
            "`httpx`), so don't force a workflow just for a one-off REST "
            "call. The App Builder pattern: package the side-effecting "
            "action as a workflow with a `manual` trigger, then attach this "
            "run_workflow tool to the agent so it can fire the workflow "
            "during conversation. Pass an optional `record` dict to seed the "
            "workflow's trigger context (accessible inside steps as "
            "`{{trigger.<field>}}`)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "workflow_name": {
                    "type": "string",
                    "description": "Display name of an existing workflow in the current app.",
                },
                "record": {
                    "type": "object",
                    "description": (
                        "Optional dict exposed to workflow steps as the trigger "
                        "record. Example: {\"name\": \"Acme\", \"stage\": \"new\"}."
                    ),
                    "additionalProperties": True,
                },
            },
            "required": ["workflow_name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_h.run_workflow),
    },
    {
        "id": TOOL_ID_LIST_KNOWLEDGE_BASES,
        "name": "ai_builder.list_knowledge_bases",
        "description": (
            "List this app's searchable Knowledge Bases. Returns "
            "{knowledge_bases:[{name, description, document_count}]}. Call it "
            "before search_knowledge_base to discover which knowledge bases "
            "exist and pick the right `knowledge_base_name` to search — do not "
            "guess names. An empty list means this app has no knowledge bases "
            "to search. Scoped to the current app automatically."
        ),
        "input_schema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        "code": _handler_source(_kb.list_knowledge_bases),
    },
    {
        "id": TOOL_ID_SEARCH_KNOWLEDGE_BASE,
        "name": "ai_builder.search_knowledge_base",
        "description": (
            "Search ONE named Knowledge Base in this app for passages relevant "
            "to a query and get back the top matches with their source titles. "
            "Use it to ground answers in the app's curated documents (policies, "
            "FAQs, product docs) instead of guessing. `knowledge_base_name` is "
            "required — call list_knowledge_bases first to see the available "
            "names. Returns {results:[{content, score, source_title, "
            "document_id, chunk_index, metadata}]} — quote/cite the "
            "source_title. `metadata` (may be null) carries the chunk's "
            "document structure, e.g. headings and page numbers, for richer "
            "citations. If results are empty, say you don't have that "
            "information rather than inventing it. Attach this tool (plus "
            "list_knowledge_bases) to Q&A / support agents; it is scoped to "
            "the current app automatically."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "What to look up, in natural language."},
                "top_k": {"type": "integer", "description": "How many passages to return (1-20, default 5)."},
                "knowledge_base_name": {"type": "string", "description": "Name of the knowledge base to search (see list_knowledge_bases)."},
            },
            "required": ["query", "knowledge_base_name"],
            "additionalProperties": False,
        },
        "code": _handler_source(_kb.search_knowledge_base),
    },
    ]


# Eager build so callers (migration, tests, frontend exporter) can iterate
# without invoking a helper. Wrapped in a function so the late import only
# happens when this module is consumed by something that actually needs
# the seeds.
SYSTEM_TOOLS: list[_SystemToolSeed] = _build_system_tools()
