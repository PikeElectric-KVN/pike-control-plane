# 06 — Workflows

Covers workflow creation (manual / scheduled / record / webhook), step persistence, agent loop, and trigger validation.

## TC-wf-001: Create-workflow rejects missing trigger_type
- **Priority:** P0
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_system_tools.py::test_create_workflow_requires_a_name_and_a_trigger

## TC-wf-002: Scheduled workflow requires cron_expression
- **Priority:** P0
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_system_tools.py::test_a_scheduled_workflow_requires_a_cron_expression

## TC-wf-003: Non-manual workflow requires nodes
- **Priority:** P0
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_system_tools.py::test_a_workflow_needs_at_least_one_node, qa/automation/backend/services/test_system_tools.py::test_a_workflow_of_nothing_but_end_nodes_is_refused

## TC-wf-004: Manual workflow also requires nodes
- **Priority:** P1
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_system_tools.py::test_a_manual_workflow_needs_nodes_too

## TC-wf-005: Save-workflow-steps rejects unknown workflow
- **Priority:** P1
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_system_tools.py::test_save_workflow_steps_on_an_unknown_workflow_is_not_found

## TC-wf-006: Switch trigger to scheduled requires cron
- **Priority:** P1
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_system_tools.py::test_switching_a_workflow_to_scheduled_requires_a_cron_expression

## TC-wf-007: Agent loop ends on text-only response
- **Priority:** P0
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_agent_loop.py::TestAgentLoop::test_text_only_response_ends_immediately

## TC-wf-008: Agent loop respects the max_iterations cap — it pauses with progress rather than raising
- **Priority:** P0
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_agent_loop.py::TestAgentLoop::test_max_iterations_cap_pauses_with_progress
- **Note:** behaviour changed since this case was written. Hitting the cap used
  to raise, which threw away everything the turn had already built. It now
  returns a checkpoint carrying the work so far, so a long build is resumable
  instead of lost.

## TC-wf-009: Agent loop rejects missing Anthropic key
- **Priority:** P1
- **Type:** unit
- **Automation:** qa/automation/backend/services/test_agent_loop.py::TestAgentLoop::test_missing_anthropic_key_raises

## TC-wf-010: Workflow triggers on record create (manual)
- **Priority:** P2
- **Type:** manual

## TC-wf-011: Webhook action fires on workflow run (manual)
- **Priority:** P2
- **Type:** manual

---

# PITAI-263 — Workflows and all the nodes (engine + every node type)

End-to-end coverage of the workflow execution engine and all node types, driving
the real engine and handlers against PostgreSQL. All automated in
`qa/automation/backend/services/test_workflow_nodes.py`.

## TC-wf-100: Template engine resolves trigger/record/context/bare/nested tokens
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_workflow_nodes.py::TestTemplateEngine

## TC-wf-101: Condition engine — all operators, bool/quote normalisation, token forms
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_workflow_nodes.py::TestConditionEngine

## TC-wf-102: Secret resolution — {{secret:name}} decrypted, missing left intact, nested
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_workflow_nodes.py::TestSecretResolution

## TC-wf-103: Engine graph traversal — linear run, trigger skip, end node, cycle detection, pre-graph fallback, run/step-run persistence, halt-on-failure
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_workflow_nodes.py::TestEngineGraphTraversal

## TC-wf-104: Flow-control nodes — if_else (match + else), switch (match + default), loop (per-item body), parallel (all branches)
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_workflow_nodes.py::TestFlowControlNodes

## TC-wf-105: Python node — sets context, captures print, attaches partial logs on error
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_workflow_nodes.py::TestPythonAction

## TC-wf-106: If-condition node — true continues, false stops / skips N (engine-level skip)
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_workflow_nodes.py::TestIfConditionAction

## TC-wf-107: Record nodes — create/update/delete with coercion, unresolved-id guard
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_workflow_nodes.py::TestRecordActions

## TC-wf-108: Notification node — specific_user, record_field, all_members
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_workflow_nodes.py::TestNotificationAction

## TC-wf-109: Approval node — pauses run (pending_approval) + resume_after_approval runs remaining steps
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_workflow_nodes.py::TestApprovalAndResume

## TC-wf-110: Email node — guard paths (no app context / no SendGrid integration → skip, no raise)
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_workflow_nodes.py::TestSendEmailAction

## TC-wf-111: REST API node — missing-URL guard, bearer auth header, response store + extract, dotted-token URL
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_workflow_nodes.py::TestRestApiAction

## TC-wf-112: Agent node — guard paths (empty prompt, missing app context, no Anthropic integration)
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_workflow_nodes.py::TestAgentAction

## TC-wf-113: Trigger fire() — runs matching active workflow, skips inactive, watch_fields gating
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_workflow_nodes.py::TestTriggerFire

## TC-wf-114: WorkflowService CRUD + save_graph (trigger-node injection, short-id → UUID remap)
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_workflow_nodes.py::TestWorkflowServiceCRUD

## TC-wf-115: Webhook node — bare {{id}} renders, missing-URL guard, success/error-status handling
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/services/test_workflow_nodes.py::TestWebhookAction

## TC-wf-116: Generate Document node — docxtpl render, sandbox/SSTI guard, markdown + image filters, attachment storage
- **Priority:** P0
- **Type:** integration + unit
- **Automation:** qa/automation/backend/services/test_workflow_nodes.py::TestGenerateDocumentAction, qa/automation/backend/services/test_generate_document_action.py
- **Note:** the markdown filter renders GFM pipe tables as real bordered Word tables (bold shaded header row, per-column alignment, full text width); pipe text without a `---` separator row stays literal. Guard: `qa/automation/backend/services/test_generate_document_action.py::TestMdToDocx` table tests.

## TC-wf-117: Manual run endpoint — run_id + outputs in response; Viewer 403 / Contributor 200 / per-workflow custom grant 200
- **Priority:** P0
- **Type:** integration (API)
- **Automation:** qa/automation/backend/services/test_workflow_nodes.py::TestManualRunEndpointPermissions, qa/automation/backend/services/test_workflow_nodes.py::TestGenerateDocumentAction::test_manual_run_returns_run_id_and_outputs

## TC-wf-118: Generate Document template bank — dropdown lists the app's Templates KB; per-run template via {{record.template_ref}} + run input
- **Priority:** P1
- **Type:** integration (API + engine); dropdown/upload UI is manual
- **Automation:** qa/automation/backend/services/test_template_bank_lifecycle.py, qa/automation/backend/services/test_workflow_nodes.py::TestGenerateDocumentAction::test_template_ref_from_run_input

## Bugs found during PITAI-263 — both fixed; the guards now run as passing regression tests
- **[PITAI-283]** Tool node always failed — `tool_action` checked `result.get("ok")` but `run_tool_code` returns no `"ok"` key. Fixed; the node now renders `{{tokens}}` in its input and stores the tool's return value under `result_key`. Guard: `qa/automation/backend/services/test_workflow_nodes.py::TestToolAction::test_tool_runs_and_stores_result`.
- **[PITAI-284]** Webhook node ignored dotted tokens (`{{trigger.x}}`) — it used a legacy `{{(\w+)}}` renderer unlike every other node. Fixed; it renders through the shared template engine. Guard: `qa/automation/backend/services/test_workflow_nodes.py::TestWebhookAction::test_dotted_token_in_url_renders`.
