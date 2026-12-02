# 16 — Attachments (blob-backed file uploads)

Covers the app-scoped attachment API (`app/api/routes/attachments.py`,
`app/services/attachment_service.py`): the content-type allowlist (images +
PDF + common document types; deliberately NO `text/html` and NO
`application/octet-stream`), size rejection, the storage-unconfigured
conflict, and delete removing both the blob bytes and the metadata row.
Storage is faked in-memory; routes and permission checks run against live
Postgres.

Also covers durable blob deletion (`app/services/blob_cleanup_service.py`):
every path that removes an attachments row (file delete, record delete, table
delete, app delete, KB/template doc delete) enqueues a `blob_deletion_queue`
row in the same transaction; a background sweeper deletes the bytes
post-commit and retries with backoff. Rollbacks cancel the queued delete;
Azure failures never orphan silently.

Finally it covers the access rule the module exists to enforce: **a file
inherits the access rules of the record cell that points at it**. An
attachment stamped with a `table_id` is governed by `record:{action}` on that
table; one stamped with a `record_id` is governed further by the caller's
row-level-security filter on that row.

## TC-att-001: upload accepts common document types (txt/csv/docx) and returns a pikeblob ref
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_attachments.py::test_uploading_a_document

## TC-att-002: text/html upload rejected 415 UNSUPPORTED_TYPE (XSS surface on the inline proxy)
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_attachments.py::test_html_is_not_an_attachment

## TC-att-003: oversize upload rejected 413 FILE_TOO_LARGE
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_attachments.py::test_an_oversize_file_is_refused

## TC-att-004: upload without configured blob storage → 409 BLOB_NOT_CONFIGURED
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_attachments.py::test_uploading_without_blob_storage_is_refused, qa/automation/backend/modules/test_attachments.py::test_the_storage_check_precedes_the_file_checks
- **Note:** the second case pins the validation *order* — the backend is
  resolved before size, emptiness and content type are checked, so on an app
  with no storage every upload reads `BLOB_NOT_CONFIGURED` even when the file
  would have been rejected on its own merits.

## TC-att-005: DELETE removes the metadata row and (via outbox + sweep) the blob; url resolution 404s after
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_attachments.py::test_deleting_an_uploaded_file_retires_its_blob, qa/automation/backend/modules/test_attachments.py::test_deleting_queues_the_blob_rather_than_erasing_it_inline

## TC-att-006: record delete removes the record's attachments (rows + queued blobs)
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_blob_deletion_outbox.py::test_record_delete_cleans_attachments

## TC-att-007: table delete removes all table-stamped attachments (rows + queued blobs)
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_blob_deletion_outbox.py::test_table_delete_cleans_attachments
- **Status:** KNOWN FAILING — pinned as a `strict` xfail. `TableService.delete_table`
  no longer calls `blob_cleanup_service.delete_table_attachments`; commit
  `88b5238` ("fix(tables): reject duplicate table names within the same app")
  removed the call and its import as collateral while rewriting the method.
  `delete_table_attachments` is still defined and now has no caller anywhere in
  `backend/`. Attachments carry no FK to tables, so nothing else removes them:
  the rows survive the table, the blobs are never queued, and the bytes stay in
  storage indefinitely. Restoring the call at the same point — before
  `drop_physical_table` — fixes it, and the xfail then flips to a failure to
  signal the fix landed.

## TC-att-008: app delete queues every stored blob; queue rows survive the FK cascade
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_blob_deletion_outbox.py::test_app_delete_enqueues_all_blobs

## TC-att-009: app delete snapshots the azure_blob integration (ciphertext + container) into the queue row
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_blob_deletion_outbox.py::test_app_delete_snapshots_integration_config

## TC-att-010: deleting the whole templates KB 409s (TEMPLATE_IN_USE) while a generate_document step references a template
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_blob_deletion_outbox.py::test_delete_templates_bank_referenced_by_workflow_409

## TC-att-011: an unlinked attachment shared by two KB docs survives until the last doc is deleted
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_blob_deletion_outbox.py::test_shared_unlinked_attachment_survives_until_last_doc

## TC-att-012: sweeper retries a failed blob delete with backoff, then succeeds
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_blob_deletion_outbox.py::test_sweep_retries_after_transient_failure

## TC-att-013: a rolled-back delete leaves the attachment row, queue, and blob untouched
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_blob_deletion_outbox.py::test_rollback_leaves_row_and_blob_intact

## TC-att-014: snapshot/build_backend/backoff unit coverage for blob_cleanup_service
- **Priority:** P2
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_blob_cleanup_service.py
- **Note:** covers the enqueue-time storage snapshot (ciphertext copied
  verbatim, never decrypt-and-re-encrypt; unusable integrations fall through to
  the platform account), sweep-time backend construction, and the
  backoff → dead-letter arc including the rule that a `failed` row is never
  claimed again.

## TC-att-015: row-level security reaches the file hanging off a hidden row
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_attachments.py::test_row_security_reaches_the_file_on_the_row, qa/automation/backend/modules/test_attachments.py::test_a_viewer_may_read_a_file_on_a_row_they_can_see
- **Note:** the pair is the point — a filter that blocks everything and a filter
  that blocks nothing both fail only one of these two cases. Without the
  negative case, row security protects the grid while the photo on a hidden
  record stays downloadable by id.

## TC-att-016: an attachment with no record_id falls back to the table-level check
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_attachments.py::test_an_attachment_with_no_record_falls_back_to_the_table_check, qa/automation/backend/modules/test_attachments.py::test_row_security_does_not_restrict_an_admin

## TC-att-017: a sibling app in the same org may reach a file on a shared table
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_attachments.py::test_a_sibling_app_may_reach_a_file_on_a_shared_table, qa/automation/backend/modules/test_attachments.py::test_an_unlinked_file_is_not_reachable_from_a_sibling_app
- **Note:** reachability rides on the shared *table*. The returned proxy URL
  must name the calling app, so the next request re-checks that caller's own
  access rather than the storing app's.

## TC-att-018: another org's attachment is 404, not 403
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_attachments.py::test_another_orgs_attachment_is_not_found, qa/automation/backend/modules/test_attachments.py::test_an_outsider_is_refused, qa/automation/backend/modules/test_attachments.py::test_anonymous_callers_are_rejected
- **Note:** a distinguishable 403 would confirm the id exists somewhere, which
  is all an attacker needs to enumerate.

## TC-att-019: upload needs record:create and delete needs record:edit
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_attachments.py::test_uploading_needs_permission_to_create_records, qa/automation/backend/modules/test_attachments.py::test_deleting_needs_permission_to_edit_records, qa/automation/backend/modules/test_attachments.py::test_a_contributor_may_delete_a_file
- **Note:** a file is record data, so uploading one is creating record data and
  removing one is editing it. The refused delete is asserted to have changed
  nothing — a 403 that still deleted the row is the failure that matters.

## TC-att-020: the display URL falls back to the authenticated proxy when signing is unavailable
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_attachments.py::test_the_display_url_falls_back_to_the_authenticated_proxy, qa/automation/backend/modules/test_attachments.py::test_streaming_bytes_without_storage_is_refused
- **Note:** `expires_in: 0` is how the frontend tells the two apart — a signed
  URL is cached until it expires, a proxy URL is not. The stream itself refuses
  with `BLOB_NOT_CONFIGURED` rather than serving an empty file, because the row
  outlives the storage it was written to.
