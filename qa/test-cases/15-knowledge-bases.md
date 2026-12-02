# 15 — Knowledge Bases

Covers KB ingestion and retrieval (`app/services/kb_ingestion_service.py`,
`app/services/knowledge_base_service.py`, `app/api/routes/knowledge_bases.py`):
pre-chunked (docling) ingestion with chunk metadata, reindex semantics per
chunking mode, metadata through search + the `ai_builder.list_knowledge_bases`
and `ai_builder.search_knowledge_base` tools, chunk JSON export, and
original-file download. Embeddings are mocked; chunk storage/search run against
live Postgres + pgvector.

Automation sits in two tiers, and the split is deliberate:

* `qa/automation/backend/modules/test_knowledge_bases.py` drives the routes
  with **no embeddings provider configured** — the state a half-configured app
  is really in. It owns the collection/document CRUD, the scoping rules, the
  failure contract and the five-action permission matrix.
* `qa/automation/backend/services/test_kb_ingestion.py` mocks a provider,
  because chunking, metadata and reindex semantics only exist on the far side
  of the embedder.

The same split applies to the template bank:
`modules/test_document_templates.py` (route surface) and
`services/test_template_bank_lifecycle.py` (auto-creation, never-embed,
deletion cleanup).

## TC-kb-001: pre-chunked ingest stores metadata_json + embed_text, chunking='external'
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_kb_ingestion.py::test_prechunked_ingest_stores_metadata_and_embed_text

## TC-kb-002: pre-chunked caps — >400 chunks truncated, oversize total rejected, empty rejected
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_kb_ingestion.py::test_prechunked_caps

## TC-kb-003: reindex re-embeds external docs in place (ids/content/metadata preserved); auto docs still re-chunk
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_kb_ingestion.py::test_reindex_external_preserves_chunks_auto_rechunks

## TC-kb-004: search returns chunk_index + metadata (dict for external, null for legacy)
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_kb_ingestion.py::test_search_returns_metadata_and_chunk_index

## TC-kb-005: chunks export endpoint — attachment disposition, full shape, no embeddings
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_kb_ingestion.py::test_chunks_export, qa/automation/backend/modules/test_knowledge_bases.py::test_exporting_a_documents_chunks, qa/automation/backend/modules/test_knowledge_bases.py::test_the_export_downloads_as_a_named_file, qa/automation/backend/modules/test_knowledge_bases.py::test_exporting_a_document_with_no_chunks

## TC-kb-006: original-file download 404s when no attachment was persisted
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_kb_ingestion.py::test_file_download_404_without_attachment, qa/automation/backend/modules/test_knowledge_bases.py::test_a_pasted_document_has_no_original_file

## TC-kb-007: UI file upload archives the original (allowlist bypass for .txt) and downloads it back
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_kb_ingestion.py::test_file_upload_persists_and_downloads_original

## TC-kb-008: upload without blob storage still ingests (source_attachment_id null)
- **Priority:** P2
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_kb_ingestion.py::test_file_upload_without_storage_backend_still_ingests

## TC-kb-009: search_knowledge_base tool result items carry chunk_index + metadata
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_kb_ingestion.py::test_tool_handler_includes_metadata

## TC-kb-010: non-members get 401/403 on export + file + file/url endpoints
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_kb_ingestion.py::test_non_member_forbidden_on_new_endpoints, qa/automation/backend/modules/test_knowledge_bases.py::test_an_outsider_is_refused, qa/automation/backend/modules/test_knowledge_bases.py::test_anonymous_callers_are_rejected

## TC-kb-011: file/url returns a SAS URL for preview; KB-scoped proxy fallback; 404 without original
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_kb_ingestion.py::test_file_url_for_preview

## TC-kb-012: Templates bank — upload auto-creates the purpose='templates' KB; doc ready with zero chunks and no embedding call
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_template_bank_lifecycle.py::test_upload_auto_creates_bank_and_never_embeds, qa/automation/backend/services/test_template_bank_lifecycle.py::test_list_excludes_unusable_docs

## TC-kb-013: Template upload validation — non-docx / >15MB / bad zip 422; no storage backend 409 with no phantom bank
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_template_bank_lifecycle.py::test_upload_rejects_non_docx_and_oversize, qa/automation/backend/services/test_template_bank_lifecycle.py::test_upload_without_storage_409_and_no_phantom_bank, qa/automation/backend/modules/test_document_templates.py::test_a_non_docx_is_refused, qa/automation/backend/modules/test_document_templates.py::test_a_file_that_is_not_a_zip_is_refused, qa/automation/backend/modules/test_document_templates.py::test_a_zip_without_a_word_document_is_refused, qa/automation/backend/modules/test_document_templates.py::test_an_oversized_template_is_refused, qa/automation/backend/modules/test_document_templates.py::test_a_rejected_upload_stores_nothing, qa/automation/backend/modules/test_document_templates.py::test_upload_without_blob_storage_is_a_conflict

## TC-kb-014: Template endpoints permissions — Viewer lists but cannot upload; Contributor uploads (mirrors /files gate)
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_template_bank_lifecycle.py::test_viewer_can_list_but_not_upload_contributor_can, qa/automation/backend/modules/test_document_templates.py::test_a_viewer_may_list_but_not_upload, qa/automation/backend/modules/test_document_templates.py::test_a_contributor_may_upload, qa/automation/backend/modules/test_document_templates.py::test_an_outsider_is_refused, qa/automation/backend/modules/test_document_templates.py::test_anonymous_callers_are_rejected

## TC-kb-015: KB doc/KB deletion cleans up OWNED (unlinked) attachments + blobs; record-linked attachments survive
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_template_bank_lifecycle.py::test_delete_doc_cleans_owned_attachment_and_blob, qa/automation/backend/services/test_template_bank_lifecycle.py::test_delete_doc_keeps_record_linked_attachment, qa/automation/backend/services/test_template_bank_lifecycle.py::test_delete_bank_cleans_attachments_and_recreates_on_next_upload

## TC-kb-016: Deleting a template still referenced by a generate_document step is 409 TEMPLATE_IN_USE naming the workflows
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_template_bank_lifecycle.py::test_delete_template_referenced_by_workflow_409

## TC-kb-017: Generic KB file-upload route delegates to the template path for the bank (docx validation, no embedding); docx now extracts real text in regular KBs
- **Priority:** P1
- **Type:** integration + unit
- **Automation:** qa/automation/backend/services/test_template_bank_lifecycle.py::test_kb_route_upload_into_bank_validates_and_skips_embedding, qa/automation/backend/services/test_template_bank_lifecycle.py::test_extract_text_docx_branch

## TC-kb-018: search_knowledge_base requires knowledge_base_name; error/note name the available KBs
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_kb_ingestion.py::test_search_tool_requires_kb_name_and_lists_available, qa/automation/backend/services/test_kb_ingestion.py::test_search_tool_unknown_kb_notes_available

## TC-kb-019: list_knowledge_bases returns name/description/document_count and skips the templates bank
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_kb_ingestion.py::test_list_kb_tool_returns_metadata_and_skips_templates

## TC-kb-020: both KB tools respect the per-agent allow-list (list hides, search refuses by name)
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_kb_ingestion.py::test_kb_tools_respect_agent_allowlist

## TC-kb-021: Azure Document Intelligence opt-in — flag/type gating, DI text used on upload, DI failure = 422 (no local fallback)
- **Priority:** P1
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_document_intelligence.py

## TC-kb-022: heading breadcrumb extraction — ATX level stack, non-headings rejected, table-region headings ignored, segment/total caps
- **Priority:** P1
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_kb_contextual_embeddings.py::TestHeadingBreadcrumbs

## TC-kb-023: embed-input composition — title+crumb / title-only / crumb-only; "Untitled" sentinel and empty prefix → None (embed content verbatim)
- **Priority:** P1
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_kb_contextual_embeddings.py::TestComposeEmbedInput, qa/automation/backend/services/test_kb_contextual_embeddings.py::TestCrumbForOffset

## TC-kb-024: auto-chunk ingest embeds contextualized strings (content stays clean, embed_text stored, token_count from embed_text); Untitled/heading-less doc keeps embed_text NULL; reindex regenerates
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_kb_ingestion.py::test_auto_chunks_embed_contextualized_strings, qa/automation/backend/services/test_kb_ingestion.py::test_untitled_no_headings_embed_text_null, qa/automation/backend/services/test_kb_ingestion.py::test_auto_reindex_regenerates_embed_text

## TC-kb-025: the embedding model is pinned at creation and a KB has no special purpose by default
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_knowledge_bases.py::test_creating_a_knowledge_base, qa/automation/backend/modules/test_knowledge_bases.py::test_the_embedding_model_is_pinned_at_creation, qa/automation/backend/modules/test_knowledge_bases.py::test_an_ordinary_knowledge_base_has_no_special_purpose, qa/automation/backend/modules/test_knowledge_bases.py::test_a_name_is_required
- **Note:** the model is stamped on the row at creation rather than read from
  settings at query time, so re-pointing the platform at a new model cannot
  silently invalidate the vectors already stored in an existing KB.

## TC-kb-026: ingestion without an embeddings provider persists the document as failed, with the provider's message, before raising
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_knowledge_bases.py::test_ingestion_reports_the_missing_provider, qa/automation/backend/modules/test_knowledge_bases.py::test_a_failed_document_is_kept_so_it_can_be_retried, qa/automation/backend/modules/test_knowledge_bases.py::test_an_uploaded_file_reports_the_missing_provider
- **Note:** the most common production failure. The row must survive so the UI
  can show *why* and offer a retry — a request that raises without persisting
  leaves the user with an upload that vanished and no explanation.

## TC-kb-027: a body with nothing to index is ready with zero chunks and never reaches the embedder
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_knowledge_bases.py::test_a_body_with_nothing_to_index_is_ready_with_no_chunks, qa/automation/backend/modules/test_knowledge_bases.py::test_reindexing_a_document_with_nothing_to_index, qa/automation/backend/modules/test_knowledge_bases.py::test_an_uploaded_file_is_extracted_before_it_is_embedded

## TC-kb-028: KB and document listings are scoped to the app, and cross-KB access is 404
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_knowledge_bases.py::test_the_listing_is_scoped_to_the_app, qa/automation/backend/modules/test_knowledge_bases.py::test_another_apps_knowledge_base_is_not_found, qa/automation/backend/modules/test_knowledge_bases.py::test_a_document_cannot_be_reached_through_another_knowledge_base, qa/automation/backend/modules/test_knowledge_bases.py::test_reindex_is_scoped_to_the_knowledge_base_in_the_url, qa/automation/backend/modules/test_knowledge_bases.py::test_searching_an_unknown_knowledge_base_is_not_found
- **Note:** `knowledge_bases` is control-plane and `kb_documents`/`kb_chunks`
  are shard-local, so every one of these also checks that the two planes were
  addressed correctly — getting it wrong raises `UndefinedTable` rather than
  failing quietly.

## TC-kb-029: deleting a KB or a document takes its chunks with it
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_knowledge_bases.py::test_deleting_a_knowledge_base, qa/automation/backend/modules/test_knowledge_bases.py::test_deleting_a_document, qa/automation/backend/modules/test_knowledge_bases.py::test_deleting_a_document_takes_its_chunks, qa/automation/backend/modules/test_knowledge_bases.py::test_a_document_is_listed_and_counted

## TC-kb-030: knowledge_base splits into five actions — a Viewer reads but cannot search, a Contributor searches but cannot change the collection
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_knowledge_bases.py::test_a_viewer_may_read_a_knowledge_base, qa/automation/backend/modules/test_knowledge_bases.py::test_a_viewer_may_not_search, qa/automation/backend/modules/test_knowledge_bases.py::test_a_contributor_may_search_but_not_change_the_collection, qa/automation/backend/services/test_kb_ingestion.py::test_kb_deletes_require_config_access
- **Note:** search is `run`, not `view` — it spends tokens against the app's
  embeddings provider, so read access to a collection is not permission to
  query it.
