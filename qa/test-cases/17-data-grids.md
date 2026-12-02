# 17 — Data Grids (editing UX, record staging, guard)

Covers the interactive data-grid surface
(`frontend/src/pages/data-grids/DataGridViewPage.tsx`): the select-then-edit
interaction model, the typeable date editor with local-date parsing, the
staged-value pending buffer (draft-wipe regression), client-side record
staging (Add record / Duplicate never POST an empty stub; required fields
block the save client-side), the unsaved-changes guard on in-grid controls,
and search retention (a record saved under a non-matching search stays
visible as a pinned overlay).

All cases run through the real backend (records API) seeded via the
super-admin account the e2e phase configures (`SUPER_ADMIN_EMAILS`).

## TC-grid-001: batch mode — re-entering an edited cell shows the staged value, not the stale server value
- **Priority:** P0
- **Type:** e2e
- **Automation:** qa/automation/e2e/journeys/data-grid-editing.spec.ts ("batch mode: re-entering an edited cell shows the staged value, not the server value")

## TC-grid-002: select-then-edit — single click selects (focus ring, no editor), typing replaces, double click edits in place
- **Priority:** P0
- **Type:** e2e
- **Automation:** qa/automation/e2e/journeys/data-grid-editing.spec.ts ("single click selects (no editor); typing replaces; double click edits in place")

## TC-grid-003: date editor parses typed dates as LOCAL dates (no UTC off-by-one) and persists ISO to the DB
- **Priority:** P0
- **Type:** e2e
- **Automation:** qa/automation/e2e/journeys/data-grid-editing.spec.ts ("date editor: typed ISO date parses as a LOCAL date (no off-by-one) and persists")

## TC-grid-004: Add record stages client-side; saving is blocked until required fields are filled; then a single POST creates the record
- **Priority:** P0
- **Type:** e2e
- **Automation:** qa/automation/e2e/journeys/data-grid-editing.spec.ts ("add record stages a row: save is blocked until required fields are filled, then POSTs")

## TC-grid-005: cell/row save modes — leaving a staged row commits it automatically
- **Priority:** P1
- **Type:** e2e
- **Automation:** qa/automation/e2e/journeys/data-grid-editing.spec.ts ("cell/row modes: leaving a staged row commits it automatically")

## TC-grid-006: batch save mode — staged rows do NOT auto-commit; "Save all" commits them
- **Priority:** P1
- **Type:** e2e
- **Automation:** qa/automation/e2e/journeys/data-grid-editing.spec.ts ("batch mode: staged rows wait for \"Save all\"")

## TC-grid-007: discarding staged rows that hold typed data (bar Discard) asks for confirmation
- **Priority:** P2
- **Type:** e2e
- **Automation:** qa/automation/e2e/journeys/data-grid-editing.spec.ts ("discarding staged rows with typed data asks for confirmation")

## TC-grid-008: unsaved-changes guard — search (and pagination/sort/filter/view controls sharing the same guard) prompts; Cancel swallows the change, OK discards once
- **Priority:** P0
- **Type:** e2e
- **Automation:** qa/automation/e2e/journeys/data-grid-editing.spec.ts ("unsaved-changes guard: search prompts; Cancel keeps the staged row, OK discards")

## TC-grid-009: Duplicate (selection-bar action on checked rows) stages an unsaved copy directly under each source row (formula/sequence/system columns not copied)
- **Priority:** P1
- **Type:** e2e
- **Automation:** qa/automation/e2e/journeys/data-grid-editing.spec.ts ("duplicate stages an unsaved copy directly under the source row")

## TC-grid-010: a record saved while a non-matching search is active stays visible (pinned overlay) until the page/search/sort/view changes
- **Priority:** P1
- **Type:** e2e
- **Automation:** qa/automation/e2e/journeys/data-grid-editing.spec.ts ("a record saved under a non-matching search stays visible (pinned) until the view changes")

## TC-grid-011: unique columns — Duplicate leaves them blank; saving a staged row with a conflicting unique value is blocked client-side with a per-cell error (DB constraint stays the backstop)
- **Priority:** P0
- **Type:** e2e
- **Automation:** qa/automation/e2e/journeys/data-grid-editing.spec.ts ("unique columns: duplicate leaves them blank; saving a conflicting value is blocked with a cell error")
