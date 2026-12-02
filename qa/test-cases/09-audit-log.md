# 09 — Audit Log

Covers append-only audit recording, query filters, and CSV / JSON export.

## TC-audit-001: Integration upsert is encrypted at rest
- **Priority:** P0
- **Type:** unit
- **Automation:** qa/automation/backend/modules/test_app_integrations.py::test_the_key_is_stored_encrypted_at_rest
- **Expected:** Stored ciphertext begins with `gAAAAA` (Fernet prefix), decrypts back to plaintext.

## TC-audit-002: Org integration upsert is encrypted at rest
- **Priority:** P0
- **Type:** unit
- **Automation:** qa/automation/backend/modules/test_org_integrations.py::test_the_key_is_stored_encrypted_at_rest

## TC-audit-003: Apps are isolated across the integration store
- **Priority:** P0
- **Type:** unit
- **Automation:** qa/automation/backend/modules/test_app_integrations.py::test_integrations_do_not_leak_between_apps_in_one_org

## TC-audit-004: Orgs are isolated across the integration store
- **Priority:** P0
- **Type:** unit
- **Automation:** qa/automation/backend/modules/test_org_integrations.py::test_integrations_do_not_leak_between_orgs

## TC-audit-005: Delete then get returns not-configured
- **Priority:** P1
- **Type:** unit
- **Automation:** qa/automation/backend/modules/test_app_integrations.py::test_deleting_an_integration_returns_the_card_to_unconfigured

## TC-audit-006: Empty value rejected (avoids dropping the secret silently)
- **Priority:** P1
- **Type:** unit
- **Automation:** qa/automation/backend/modules/test_app_integrations.py::test_an_empty_value_is_refused_by_the_request_schema, qa/automation/backend/modules/test_app_integrations.py::test_a_whitespace_only_value_is_refused_by_the_service

## TC-audit-007: Audit log captures schema changes (manual)
- **Priority:** P2
- **Type:** manual

## TC-audit-008: Audit export to CSV produces valid records (manual)
- **Priority:** P2
- **Type:** manual
