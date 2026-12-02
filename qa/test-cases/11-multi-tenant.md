# 11 — Multi-Tenant Isolation

Covers org separation, workspace isolation, cross-tenant access denial, and tenant context middleware.

## TC-mt-001: App integrations are isolated by app_id
- **Priority:** P0
- **Type:** unit
- **Automation:** qa/automation/backend/modules/test_app_integrations.py::test_integrations_do_not_leak_between_apps_in_one_org

## TC-mt-002: Org integrations are isolated by org_id
- **Priority:** P0
- **Type:** unit
- **Automation:** qa/automation/backend/modules/test_org_integrations.py::test_integrations_do_not_leak_between_orgs

## TC-mt-003: Outsider gets 403 on private app
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_members.py::test_my_membership_is_403_for_an_outsider, qa/automation/backend/modules/test_apps.py::test_delete_app_forbidden_for_non_member

## TC-mt-004: Outsider gets 403 on private org
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_orgs.py::test_get_org_forbidden_for_non_member, qa/automation/backend/modules/test_orgs.py::test_org_metrics_forbidden_for_non_member

## TC-mt-005: Outsider cannot manage app integrations
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_app_integrations.py::test_a_viewer_cannot_write, qa/automation/backend/modules/test_app_integrations.py::test_a_stranger_cannot_write

## TC-mt-006: Cross-tenant resource access returns 403 (security smoke)
- **Priority:** P0
- **Type:** security
- **Automation:** qa/automation/security/test_owasp_smoke.py::test_cross_user_resource_access_is_403

## TC-mt-007: Org cannot access another org's integrations
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_org_integrations.py::test_a_stranger_is_refused_every_route

## TC-mt-008: Switch organizations in UI does not leak the previous org's data (manual)
- **Priority:** P2
- **Type:** manual
