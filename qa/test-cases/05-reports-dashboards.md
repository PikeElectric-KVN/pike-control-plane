# 05 — Reports & Dashboards

Covers report creation (table / chart / kanban / map / schedule), chart config validation, and dashboard widget placement.

## TC-rpt-001: Create-report rejects missing report_type
- **Priority:** P0
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_system_tools.py::test_create_report_requires_a_name_and_a_type

## TC-rpt-002: Chart subtype rejected as top-level report_type
- **Priority:** P0
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_system_tools.py::test_a_chart_subtype_is_not_a_report_type

## TC-rpt-003: Chart requires `group_by`
- **Priority:** P0
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_system_tools.py::test_a_chart_report_requires_something_to_group_by

## TC-rpt-004: Chart requires a source table
- **Priority:** P0
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_system_tools.py::test_a_chart_report_requires_a_source_table

## TC-rpt-005: Map report requires lat + lng fields
- **Priority:** P1
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_system_tools.py::test_a_map_report_requires_both_coordinate_fields

## TC-rpt-006: Dashboard rejects missing name
- **Priority:** P1
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_system_tools.py::test_create_dashboard_requires_a_name

## TC-rpt-007: Add-dashboard-widget rejects missing widget_type
- **Priority:** P1
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_system_tools.py::test_add_dashboard_widget_requires_the_dashboard_and_the_widget_type

## TC-rpt-008: Add-dashboard-widget rejects invalid col_span
- **Priority:** P1
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_system_tools.py::test_add_dashboard_widget_rejects_a_col_span_off_the_grid

## TC-rpt-009: Remove-dashboard-widget rejects missing match key
- **Priority:** P2
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_system_tools.py::test_remove_dashboard_widget_needs_something_to_identify_the_widget

## TC-rpt-010: Filter + export a table report to CSV (manual)
- **Priority:** P2
- **Type:** manual

## TC-rpt-011: Schedule report email delivery (manual)
- **Priority:** P2
- **Type:** manual

## TC-rpt-012: Dashboard renders multiple widget types correctly (manual)
- **Priority:** P2
- **Type:** manual
