# 07 — Publishing & Versioning

Covers schema diff, version history, revert, and the AppVersion snapshot model.

## TC-pub-001: Diff identifies a new table between snapshots
- **Priority:** P0
- **Type:** unit
- **Automation:** qa/automation/backend/modules/test_publishing.py::test_a_new_table_shows_as_added

## TC-pub-002: Diff identifies a modified table
- **Priority:** P0
- **Type:** unit
- **Automation:** qa/automation/backend/modules/test_publishing.py::test_a_changed_table_shows_as_modified

## TC-pub-003: Diff returns before/after for modified records
- **Priority:** P0
- **Type:** unit
- **Automation:** qa/automation/backend/modules/test_publishing.py::test_a_modified_object_carries_its_before_and_after

## TC-pub-004: Diff identifies removed form
- **Priority:** P0
- **Type:** unit
- **Automation:** qa/automation/backend/modules/test_publishing.py::test_a_deleted_form_shows_as_removed

## TC-pub-005: Diff identifies added report
- **Priority:** P0
- **Type:** unit
- **Automation:** qa/automation/backend/modules/test_publishing.py::test_a_new_report_shows_as_added

## TC-pub-006: Diff of identical snapshots returns empty
- **Priority:** P1
- **Type:** unit
- **Automation:** qa/automation/backend/modules/test_publishing.py::test_an_unchanged_draft_shows_no_changes, qa/automation/backend/modules/test_publishing.py::test_diffing_a_version_against_itself_is_empty

## TC-pub-007: Diff of empty snapshots returns empty
- **Priority:** P1
- **Type:** unit
- **Automation:** qa/automation/backend/modules/test_publishing.py::test_an_empty_app_can_be_published

## TC-pub-008: Diff from empty to populated shows all added
- **Priority:** P1
- **Type:** unit
- **Automation:** qa/automation/backend/modules/test_publishing.py::test_a_never_published_app_shows_everything_as_new

## TC-pub-009: Publish creates an immutable AppVersion
- **Priority:** P2
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_publishing.py::test_publishing_an_app, qa/automation/backend/modules/test_publishing.py::test_an_earlier_version_is_frozen, qa/automation/backend/modules/test_publishing.py::test_the_snapshot_captures_the_apps_definition

## TC-pub-010: Revert produces a new v(N+1) that restores the earlier definition
- **Priority:** P2
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_publishing.py::test_reverting_restores_the_earlier_definition, qa/automation/backend/modules/test_publishing.py::test_a_revert_is_recorded_as_a_new_version, qa/automation/backend/modules/test_publishing.py::test_the_reverted_version_becomes_current
