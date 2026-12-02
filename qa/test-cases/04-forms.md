# 04 — Forms

Covers form creation, field attachment, validation rules, and public form submit.

## TC-form-001: Create-form rejects missing required params
- **Priority:** P0
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_system_tools.py::test_create_form_requires_the_table_and_the_name

## TC-form-002: Create-form against unknown table raises NotFoundError
- **Priority:** P0
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_system_tools.py::test_create_form_against_an_unknown_table_is_not_found

## TC-form-003: Create-form auto-attaches non-system fields
- **Priority:** P0
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_system_tools.py::test_create_form_without_a_field_list_attaches_the_tables_own_fields

## TC-form-004: Update-form-layout rejects missing form_name
- **Priority:** P0
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_system_tools.py::test_update_form_layout_requires_the_form_name

## TC-form-005: Update-form-layout against unknown form raises NotFoundError
- **Priority:** P1
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_system_tools.py::test_update_form_layout_on_an_unknown_form_is_not_found

## TC-form-006: Create-validation-rule requires rule_type + error_message
- **Priority:** P1
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_system_tools.py::test_create_validation_rule_requires_its_four_arguments

## TC-form-007: Create-validation-rule rejects unknown rule_type
- **Priority:** P1
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_system_tools.py::test_create_validation_rule_rejects_an_unknown_rule_type

## TC-form-008: Submit a public form persists a record (manual)
- **Priority:** P2
- **Type:** manual
- **Steps:** 1) Mark a form as public. 2) Submit via incognito browser. 3) Verify record appears in owning table.

## TC-form-009: Conditional field visibility hides irrelevant fields (manual)
- **Priority:** P2
- **Type:** manual
