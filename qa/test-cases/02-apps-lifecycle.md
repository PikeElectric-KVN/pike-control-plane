# 02 — App Lifecycle

Covers app create / list / get / archive, draft vs. published state, and the end-to-end org → app → table → field → record lifecycle.

## TC-app-001: Super admin can create an org
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_orgs.py::test_create_org_provisions_schema
- **Expected:** POST `/api/v1/orgs` returns 201 with the new org id.

## TC-app-002: Org owner can create an app in the org
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_apps.py::test_create_app
- **Expected:** App created with `status: draft`.

## TC-app-003: Create a table inside an app
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_tables.py::test_create_table_provisions_real_postgres_table
- **Expected:** Physical table is provisioned; metadata row returned.

## TC-app-004: Add a field to a table
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_fields.py::test_create_field
- **Expected:** ALTER TABLE issued; field metadata persisted.

## TC-app-005: Insert and list a record
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_records.py::test_create_record, qa/automation/backend/modules/test_records.py::test_list_records
- **Expected:** POST `/records` returns 201; GET `/records` includes the new record id.

## TC-app-006: Delete a record
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_records.py::test_delete_record
- **Expected:** HTTP 204; subsequent list does not include the id.

## TC-app-007: Outsider cannot fetch a private app
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_apps.py::test_get_app_forbidden_for_non_member
- **Expected:** HTTP 403.

## TC-app-008: Outsider cannot fetch a private org
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_orgs.py::test_get_org_forbidden_for_non_member
- **Expected:** HTTP 403.

## TC-app-009: Logged-in user can visit /apps page
- **Priority:** P1
- **Type:** e2e
- **Automation:** qa/automation/e2e/journeys/home-after-login.spec.ts:"logged-in user can visit /apps without 500"
- **Expected:** No 500 / Internal Server Error.

## TC-app-010: Archive an app (manual)
- **Priority:** P2
- **Type:** manual
- **Automation:** manual
- **Expected:** Archived apps disappear from the default list but remain in audit history.

## TC-app-011: Restore archived app (manual)
- **Priority:** P2
- **Type:** manual
- **Automation:** manual

## TC-app-012: Import remaps forward page references (link widget + form success_config)
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_export_import.py::test_a_forward_link_widget_points_at_the_copys_own_page, qa/automation/backend/modules/test_export_import.py::test_a_forms_success_page_is_remapped
- **Expected:** After import, a link widget's `target_dashboard_id` and a form's `success_config.dashboard_id` point at the CLONE's page ids even when the target page appears later in the bundle; no source id survives.

## TC-app-013: Import remaps UUIDs embedded in AI-generated code strings
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_export_import.py::test_a_uuid_embedded_in_page_code_is_remapped, qa/automation/backend/modules/test_export_import.py::test_the_prompt_and_chat_history_keep_the_original_text
- **Expected:** A page id inside `custom_content.js` (e.g. `Pike.navigate('<uuid>')`) is rewritten to the clone's id; `chat_history`/`ai_prompt` keep the original text.

## TC-app-014: Import remaps section content
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_export_import.py::test_section_content_is_remapped
- **Expected:** Section `content.js` referencing a page id is remapped (was previously copied verbatim).

## TC-app-015: Export → import round-trip carries no source page ids
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_export_import.py::test_no_source_page_id_survives_anywhere_in_the_copy
- **Expected:** No source dashboard id appears anywhere in the imported app's `layout`/`custom_content`.

## TC-app-016: sync_app recreates pages without source ids
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_export_import.py::test_update_mode_remaps_the_same_way_an_import_does
- **Expected:** The `_recreate_derived` (sync/update) path gives the same guarantees as import.

## TC-app-017: Dashboard item routes are app-scoped
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_dashboards.py::test_a_dashboard_cannot_be_reached_through_another_app
- **Expected:** GET/PATCH/DELETE/publish on `/api/v1/apps/{other_app}/dashboards/{id}` is refused with the row untouched; correct app → 200; unknown id → 404.

## TC-app-018: Export/import carries workflow_triggers
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_export_import_contract.py::TestWorkflowTriggers, qa/automation/backend/modules/test_export_import.py -k trigger
- **Expected:** `workflow_triggers` rows (the only table record dispatch and the scheduler read) survive both create-mode import and update-mode sync: `table_id`, `watch_fields` and `depends_on_workflow_id` are remapped to clone ids (dangling refs drop to None), `is_active`/`concurrency_policy`/`timeout_minutes`/`initial_context`/`cron_expression` are preserved, `runtime_id` is None, and after activating the imported workflow the exact dispatcher query matches the trigger. Bundles without a `triggers` key import with zero trigger rows.

## TC-app-019: An app keeps the same version wherever it is imported
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_export_import.py -k version
- **Expected:** The bundle carries the source app's published version number. Create-mode import lands the copy on that same number (and `published`, not `draft`); update-mode sync moves the target onto it. An update is refused with 409 `APP_VERSION_CONFLICT` when the target is already at or past the bundle's version, leaving the target physically untouched. Bundles with no version (v1.0, or an unpublished source) are not gated.

## TC-app-020: Imported workflow Agent/Tool nodes bind the copy's own agent and tool
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_export_import.py::test_an_agent_node_points_at_the_copys_own_agent, ::test_a_tool_node_points_at_the_copys_own_tool, ::test_the_flow_graph_copy_is_remapped_the_same_way, ::test_no_source_agent_or_tool_id_survives_anywhere_in_the_workflow, ::test_update_mode_rebinds_agent_and_tool_nodes_too
- **Expected:** A workflow step's `action_config.agent_id` / `tool_id` — and the copies inside the workflow's `flow_graph` node data — are remapped to the imported app's own agent/tool ids on both create-mode import and update-mode sync. No source agent or tool id survives anywhere in the copied workflow. (Previously the workflow remap ran before agents/tools entered the id map, so Agent nodes kept the source app's id: the builder rendered them as "Just an LLM" and the step failed at run time, while Tool nodes silently ran the source app's tool.)

## TC-app-021: An import that loses rows says so, loudly and durably
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_export_import_contract.py::TestImportCompletenessGuard
- **Expected:** After the create-mode insert pass (and after a sync's wipe+recreate), the import compares every list the bundle carried — pages, sections, forms, reports, views, workflows, lookups, data grids, tools, MCP servers, agents, roles — against the rows that actually landed, by name. Any gap produces an `import_incomplete` issue (severity `error`) naming the missing items, returned in the result's `issues[]`; the `APP_IMPORTED` / `APP_SYNCED` audit event carries the full issue bodies in `issue_list`, not just a count. (On 2026-10-12 an asyncpg flush under the Windows selector event loop silently dropped the tail of a page INSERT batch; the import reported success and the pages were simply gone — see docs/wip/import-page-drop-2026-10-12/.)
