# 03 — Tables & Fields

Covers table CRUD, physical-table provisioning, field types, indexes, lookups, and the system-tool builder handlers that AI uses to create tables.

## TC-tbl-001: System-tool registry exposes every documented handler
- **Priority:** P0
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_system_tools.py::test_the_documented_builder_capabilities_are_all_registered
- **Expected:** Set of registered names equals the documented set.

## TC-tbl-002: Inspect-schema on empty app returns empty resource lists
- **Priority:** P0
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_system_tools.py::test_inspect_schema_on_an_empty_app_returns_empty_lists_not_an_error
- **Expected:** All resource arrays empty; `counts` zeroed.

## TC-tbl-003: List tables on empty app returns `{owned: [], shared: []}`
- **Priority:** P0
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_system_tools.py::test_list_tables_separates_owned_from_shared

## TC-tbl-004: Get-table-fields rejects unknown table
- **Priority:** P0
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_system_tools.py::test_get_table_fields_on_an_unknown_table_is_not_found
- **Expected:** NotFoundError.

## TC-tbl-005: Create-table validates the name
- **Priority:** P0
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_system_tools.py::test_create_table_requires_a_name

## TC-tbl-006: Add-field requires `name` and `field_type`
- **Priority:** P0
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_system_tools.py::test_add_field_requires_the_table_the_name_and_the_type

## TC-tbl-007: CSV type inference picks integer for numeric columns
- **Priority:** P1
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_system_tools.py::test_csv_type_inference

## TC-tbl-008: Slug column handles weird inputs
- **Priority:** P1
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_system_tools.py::test_csv_header_slugs

## TC-tbl-009: Create-lookup rejects unknown lookup_type
- **Priority:** P1
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_system_tools.py::test_create_lookup_rejects_an_unknown_type

## TC-tbl-010: Create-lookup static requires options
- **Priority:** P1
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_system_tools.py::test_a_static_lookup_requires_its_options

## TC-tbl-011: Bulk import via CSV produces typed columns (manual)
- **Priority:** P2
- **Type:** manual
- **Steps:** 1) Upload a 100-row CSV via the UI importer. 2) Verify column types inferred correctly. 3) Verify rows inserted.

## TC-tbl-012: Rename a field updates display name but not the physical column (manual)
- **Priority:** P2
- **Type:** manual
- **Expected:** Physical column name is frozen on creation; only `display_name` changes.
