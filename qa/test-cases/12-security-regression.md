# 12 — Security Regression (vulnerability fixes on `feature-vulnerabilityfixes-1`)

Twelve dedicated tests covering the four fixes shipped on this branch. Every test here is **P0** — a regression here re-introduces a CodeQL finding.

## TC-sec-001: Formula AST evaluator rejects all malicious payloads
- **Priority:** P0
- **Type:** security
- **Automation:** qa/automation/security/test_formula_rce_payloads.py::test_safe_eval_rejects_malicious_payload[*]
- **Source under test:** [backend/app/services/formula_service.py](../../backend/app/services/formula_service.py) — `_safe_eval`, `_safe_eval_node`
- **Expected:** Every payload in `qa/automation/security/payloads/formula.txt` raises before producing a value. The public `evaluate_formula` swallows the exception and returns `None`.

## TC-sec-002: Direct attribute access is blocked
- **Priority:** P0
- **Type:** security
- **Automation:** qa/automation/security/test_formula_rce_payloads.py::test_attribute_access_is_blocked
- **Expected:** `(1).__class__` raises `_FormulaSyntaxError`.

## TC-sec-003: Subscript is blocked
- **Priority:** P0
- **Type:** security
- **Automation:** qa/automation/security/test_formula_rce_payloads.py::test_subscript_is_blocked

## TC-sec-004: Method calls via dotted name are blocked
- **Priority:** P0
- **Type:** security
- **Automation:** qa/automation/security/test_formula_rce_payloads.py::test_method_call_via_dotted_name_is_blocked

## TC-sec-005: Lambdas are blocked
- **Priority:** P0
- **Type:** security
- **Automation:** qa/automation/security/test_formula_rce_payloads.py::test_lambda_is_blocked

## TC-sec-006: Benign formulas still evaluate correctly
- **Priority:** P0
- **Type:** security
- **Automation:** qa/automation/security/test_formula_rce_payloads.py::test_benign_formulas_still_evaluate[*]
- **Expected:** Arithmetic, IF, UPPER, CONCAT, ROUND, AND/OR/NOT, COALESCE all produce the documented value.

## TC-sec-007: SQL identifier allowlist rejects every DDL injection payload (bare mode)
- **Priority:** P0
- **Type:** security
- **Automation:** qa/automation/security/test_sql_identifier_injection.py::test_validate_ident_rejects_malicious_payload_bare[*]
- **Source under test:** [backend/app/services/provisioning_service.py](../../backend/app/services/provisioning_service.py) — `_validate_ident`

## TC-sec-008: SQL identifier allowlist rejects every payload in qualified mode
- **Priority:** P0
- **Type:** security
- **Automation:** qa/automation/security/test_sql_identifier_injection.py::test_validate_ident_rejects_malicious_payload_qualified[*]

## TC-sec-009: Safe identifiers still pass (bare + qualified)
- **Priority:** P0
- **Type:** security
- **Automation:** qa/automation/security/test_sql_identifier_injection.py::test_validate_ident_accepts_safe_bare_names[*], test_validate_ident_accepts_safe_qualified_names[*]

## TC-sec-010: Identifiers over 128 chars are rejected
- **Priority:** P0
- **Type:** security
- **Automation:** qa/automation/security/test_sql_identifier_injection.py::test_validate_ident_rejects_overlong_input

## TC-sec-011: UUID generator never uses Math.random (source check)
- **Priority:** P0
- **Type:** security
- **Automation:** qa/automation/security/test_uuid_entropy.py::test_constant_placeholder_uuid_matches_documented_shape
- **Expected:** `frontend/src/utils/defaults.ts` contains `getRandomValues` and does NOT contain `Math.random`.

## TC-sec-012: 1000 generated UUIDs are unique with high entropy
- **Priority:** P0
- **Type:** security
- **Automation:** qa/automation/security/test_uuid_entropy.py::test_browser_uuidv4_is_unique_and_high_entropy
- **Expected:** 1000 unique IDs, Shannon entropy > 3.9 bits/char (theoretical max for hex is 4.0).

## TC-sec-013: OWASP smoke — auth bypass, IDOR, plaintext echo, header injection
- **Priority:** P0
- **Type:** security
- **Automation:** qa/automation/security/test_owasp_smoke.py::*

## TC-sec-014: Report lookup-match column is not SQL-injectable (audit [#2])
- **Priority:** P0
- **Type:** security
- **Automation:** qa/automation/security/test_report_lookup_injection.py::*
- **Source under test:** [backend/app/services/report_service.py](../../backend/app/services/report_service.py) — `get_report_data` lookup-match clause; guarded by `record_service._validate_col`
- **Expected:** A `lookup_matches[].col` containing a double-quote (identifier breakout) is dropped from the query, so the report still returns its rows and no injected SQL runs. A quote-free payload that names a bogus column can never break out to execute DML (the seeded `apps` row survives). A legitimate column still filters.

## TC-sec-015: Workflow-approval decisions are authorization-gated (audit [#1])
- **Priority:** P0
- **Type:** security
- **Automation:** qa/automation/security/test_workflow_approval_authz.py::*
- **Source under test:** [backend/app/api/routes/workflow_approvals.py](../../backend/app/api/routes/workflow_approvals.py) — `_authorize_approval` (used by `get_approval` / `approve` / `reject`)
- **Expected:** Only the designated `approver_user_id` or a member of the approval's `app_id` may read/decide an approval; a non-member (including a member of a different app) is denied 403; an unknown id is 404. When `approver_user_id` is None ("any app member"), a member may act but an outsider still cannot.
