# 14 — AI Builder

Covers every AI-Builder tool handler (`app/system_tools/builder_handlers.py`) driven through the real dispatch path (`registry.dispatch`) against live Postgres — the same entry the App Builder agent loop uses. Each case asserts the physical / metadata result, not just the handler's return value.

## TC-aib-001: create_table_with_fields provisions a real physical table + columns
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_ai_builder_handlers.py::test_create_table_with_fields_provisions_a_real_postgres_table

## TC-aib-002: add / update / delete field + delete table issue real DDL
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_ai_builder_handlers.py::test_add_field_issues_a_real_alter_table, qa/automation/backend/services/test_ai_builder_handlers.py::test_update_field_renames_the_physical_column, qa/automation/backend/services/test_ai_builder_handlers.py::test_delete_field_drops_the_column_and_the_metadata_together, qa/automation/backend/services/test_ai_builder_handlers.py::test_delete_table_drops_the_physical_table

## TC-aib-003: inspect_schema / list_tables / get_table_fields reflect created resources
- **Priority:** P2
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_ai_builder_handlers.py::test_inspect_schema_reports_what_the_builder_created, qa/automation/backend/services/test_ai_builder_handlers.py::test_list_tables_and_get_table_fields_agree_with_the_schema

## TC-aib-004: create_form auto-attaches every non-system field
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_ai_builder_handlers.py::test_create_form_attaches_every_non_system_field

## TC-aib-005: update_form_layout toggles is_public
- **Priority:** P2
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_ai_builder_handlers.py::test_update_form_layout_can_make_a_form_public

## TC-aib-006: create_report (table source) persists report_type + table_id
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_ai_builder_handlers.py::test_a_table_report_records_its_type_and_its_source

## TC-aib-007: create_report (chart) persists group_by config
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_ai_builder_handlers.py::test_a_chart_report_stores_the_column_it_groups_by

## TC-aib-008: update_report renames + merges config
- **Priority:** P2
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_ai_builder_handlers.py::test_update_report_merges_config_rather_than_replacing_it

## TC-aib-009: create_dashboard persists a page
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_ai_builder_handlers.py::test_create_dashboard_persists_a_page

## TC-aib-010: add_dashboard_widget (count) lands in layout with count_table_id
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_ai_builder_handlers.py::test_a_count_widget_lands_in_the_layout_pointing_at_its_table

## TC-aib-011: add_dashboard_widget (data_grid) auto-provisions a DataGrid
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_ai_builder_handlers.py::test_a_data_grid_widget_provisions_the_grid_it_needs

## TC-aib-012: remove_dashboard_widget removes from layout
- **Priority:** P2
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_ai_builder_handlers.py::test_remove_dashboard_widget_takes_it_back_out

## TC-aib-013: update_dashboard_icon stores icon in layout
- **Priority:** P2
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_ai_builder_handlers.py::test_update_dashboard_icon_stores_the_icon_on_the_page

## TC-aib-014: create_workflow persists steps + a trigger
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_ai_builder_handlers.py::test_create_workflow_persists_both_its_steps_and_its_trigger

## TC-aib-015: save_workflow_steps replaces the step graph
- **Priority:** P2
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_ai_builder_handlers.py::test_save_workflow_steps_replaces_the_graph_rather_than_appending

## TC-aib-016: add_workflow_trigger adds an extra trigger
- **Priority:** P2
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_ai_builder_handlers.py::test_add_workflow_trigger_adds_a_second_way_to_fire

## TC-aib-017: update_workflow edits metadata
- **Priority:** P2
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_ai_builder_handlers.py::test_update_workflow_edits_its_metadata

## TC-aib-018: run_workflow executes the workflow
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_ai_builder_handlers.py::test_run_workflow_executes_it_and_reports_the_run

## TC-aib-019: create_lookup (static + SQL) persists lookup definition
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_ai_builder_handlers.py::test_a_static_lookup_keeps_its_options, qa/automation/backend/services/test_ai_builder_handlers.py::test_a_sql_lookup_keeps_its_query

## TC-aib-020: create_relationship makes a real FK column + index + related_table_id
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_ai_builder_handlers.py::test_a_one_to_many_relationship_creates_a_real_foreign_key

## TC-aib-021: create_saved_view persists a kanban view
- **Priority:** P2
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_ai_builder_handlers.py::test_a_kanban_saved_view_persists

## TC-aib-022: create_validation_rule persists a rule
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_ai_builder_handlers.py::test_a_validation_rule_persists_with_its_message

## TC-aib-023: insert_records writes physical rows
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_ai_builder_handlers.py::test_insert_records_writes_physical_rows

## TC-aib-024: import_records_from_csv provisions a table + bulk-inserts
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_ai_builder_handlers.py::test_import_records_from_csv_provisions_a_table_and_fills_it

## TC-aib-025: create_tool persists an app-scoped tool
- **Priority:** P2
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_ai_builder_handlers.py::test_create_tool_persists_an_app_scoped_tool

## TC-aib-026: create_agent attaches tools by name
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_ai_builder_handlers.py::test_create_agent_attaches_the_tools_it_names

## TC-aib-027: update_app_icon sets the app icon + color
- **Priority:** P2
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_ai_builder_handlers.py::test_update_app_icon_sets_the_icon_and_its_colour

## TC-aib-028: dispatch routes a tool name to its handler
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_ai_builder_handlers.py::test_dispatch_routes_a_tool_name_to_its_handler

## TC-aib-029: create_table / create_field persist display_name / label
- **Priority:** P2
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_ai_builder_handlers.py::test_create_table_keeps_the_display_name_distinct_from_the_slug, qa/automation/backend/services/test_ai_builder_handlers.py::test_a_field_gets_a_readable_label_even_when_none_is_given
- **Status:** Fixed — was a `strict` xfail (the Create schemas accepted `display_name` / `label` and the services dropped them, so AI-built tables and fields showed raw slugs). Both now persist, verified through `registry.dispatch`, so the case is a passing regression guard rather than a pinned defect.

## TC-aib-030: import_records_from_csv handles an integer column
- **Priority:** P2
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_ai_builder_handlers.py::test_a_numeric_csv_column_imports_as_a_number_not_as_text
- **Status:** Fixed — was a `strict` xfail (inference picked an `integer` type the import then bound as strings, so the table was created and 0 rows landed, with an asyncpg `DataError`). The column now arrives as `integer` with its rows, so the case is a passing regression guard rather than a pinned defect.
