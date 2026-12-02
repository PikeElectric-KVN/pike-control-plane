# 10 — Database Designer

Covers visual canvas, table nodes, relationships, and the saved-view + relationship handlers.

## TC-des-001: Create-relationship requires inputs
- **Priority:** P0
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_system_tools.py::test_create_relationship_requires_both_tables_and_a_type

## TC-des-002: Create-relationship rejects unknown relationship_type
- **Priority:** P0
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_system_tools.py::test_create_relationship_rejects_an_unknown_type

## TC-des-003: Create-relationship rejects same source/target table
- **Priority:** P0
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_system_tools.py::test_a_table_cannot_be_related_to_itself

## TC-des-004: Saved-view rejects unknown view_type
- **Priority:** P1
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_system_tools.py::test_create_saved_view_rejects_an_unknown_view_type

## TC-des-005: Saved-view against unknown table raises NotFound
- **Priority:** P1
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_system_tools.py::test_create_saved_view_on_an_unknown_table_is_not_found

## TC-des-006: Designer canvas drag-and-drop creates a node (manual)
- **Priority:** P2
- **Type:** manual

## TC-des-007: Draw relationship line between two table nodes (manual)
- **Priority:** P2
- **Type:** manual

## TC-des-008: Export schema diagram as PNG (manual)
- **Priority:** P2
- **Type:** manual
