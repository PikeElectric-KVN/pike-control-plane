# 08 — RBAC & Sharing

Covers built-in roles (Viewer, Contributor, Admin), custom roles, field-level & row-level security, and invites.

## TC-rbac-001: Unauthenticated request returns 401
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_orgs.py::test_org_routes_require_authentication, qa/automation/backend/modules/test_members.py::test_member_routes_require_authentication, qa/automation/backend/modules/test_roles.py::test_role_routes_require_authentication

## TC-rbac-002: Non-member app access returns 403
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_members.py::test_my_membership_is_403_for_an_outsider, qa/automation/backend/modules/test_roles.py::test_role_routes_are_closed_to_non_members, qa/automation/backend/modules/test_apps.py::test_delete_app_forbidden_for_non_member

## TC-rbac-003: Non-member org access returns 403
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_orgs.py::test_get_org_forbidden_for_non_member, qa/automation/backend/modules/test_orgs.py::test_org_metrics_forbidden_for_non_member, qa/automation/backend/modules/test_org_integrations.py::test_a_stranger_is_refused_every_route

## TC-rbac-004: App integration upsert allowed for admin only
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_app_integrations.py::test_a_viewer_cannot_write, qa/automation/backend/modules/test_app_integrations.py::test_the_apps_own_admin_may_write

## TC-rbac-005: Plaintext key never appears in response
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_app_integrations.py::test_the_write_response_does_not_echo_the_key_back, qa/automation/backend/modules/test_app_integrations.py::test_no_read_returns_the_key, qa/automation/backend/modules/test_app_integrations.py::test_the_key_is_stored_encrypted_at_rest

## TC-rbac-006: Org integration plaintext key never appears in response
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_org_integrations.py::test_no_read_returns_the_key, qa/automation/backend/modules/test_org_integrations.py::test_the_key_is_stored_encrypted_at_rest

## TC-rbac-007: Unknown integration type returns 422
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_org_integrations.py::test_writing_an_unsupported_type_is_a_422, qa/automation/backend/modules/test_app_integrations.py::test_a_type_in_the_check_constraint_is_not_thereby_supported, qa/automation/backend/modules/test_app_integrations.py::test_reading_an_unsupported_type_is_a_404

## TC-rbac-008: SendGrid requires sender metadata
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_app_integrations.py::test_sendgrid_requires_a_sender, qa/automation/backend/modules/test_org_integrations.py::test_sendgrid_requires_a_sender

## TC-rbac-009: Non-org-member cannot manage org integrations
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_org_integrations.py::test_a_stranger_is_refused_every_route, qa/automation/backend/modules/test_org_integrations.py::test_an_ordinary_org_member_may_not_write

## TC-rbac-010: Custom role with field-level hidden / read-only flag
- **Priority:** P2
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_roles.py::test_set_field_permissions, qa/automation/backend/modules/test_roles.py::test_a_hidden_field_is_masked_in_report_output, qa/automation/backend/modules/test_roles.py::test_field_permissions_are_replaced_not_appended

## TC-rbac-011: Row-level security filter scopes records per role
- **Priority:** P2
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_roles.py::test_set_row_filters, qa/automation/backend/modules/test_roles.py::test_row_filters_are_replaced_not_appended, qa/automation/backend/modules/test_roles.py::test_clearing_row_filters

## TC-rbac-012: Effective-permission resolution priority chain
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_roles.py::test_granting_a_permission_shows_up_in_my_permissions, qa/automation/backend/modules/test_roles.py::test_an_explicit_deny_grant_is_not_an_allow, qa/automation/backend/modules/test_roles.py::test_a_role_with_no_grants_can_do_nothing

## TC-rbac-013: Built-in role action matrix (Viewer / Contributor / Admin)
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_members.py::test_a_viewer_can_read_but_not_write, qa/automation/backend/modules/test_members.py::test_a_contributor_can_write_records_but_not_schema, qa/automation/backend/modules/test_members.py::test_my_permissions_for_an_admin_allows_everything

## TC-rbac-014: check_permission — specific resource_id overrides wildcard grant
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_roles.py::test_a_resource_scoped_grant_does_not_cover_other_resources, qa/automation/backend/modules/test_roles.py::test_a_grant_actually_opens_the_route, qa/automation/backend/modules/test_roles.py::test_revoking_a_grant_closes_the_route_again

## TC-rbac-015: Custom role create / clone-from-builtin / delete + grant batching
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_roles.py::test_create_role, qa/automation/backend/modules/test_roles.py::test_clone_a_builtin_role_copies_its_grants, qa/automation/backend/modules/test_roles.py::test_delete_custom_role, qa/automation/backend/modules/test_roles.py::test_batch_set_grants_replaces_everything

## TC-rbac-016: App membership add / update-role / remove
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_members.py::test_add_member, qa/automation/backend/modules/test_members.py::test_change_a_members_role, qa/automation/backend/modules/test_members.py::test_remove_member

## TC-rbac-017: App invite send → accept (creates app membership + org member)
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_invitations.py::test_send_invitation, qa/automation/backend/modules/test_invitations.py::test_accepting_an_invite_creates_the_membership, qa/automation/backend/modules/test_invitations.py::test_accepting_an_invite_also_joins_the_org

## TC-rbac-018: Org membership roles + app_creation_role gating
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_orgs.py::test_add_and_list_org_member, qa/automation/backend/modules/test_orgs.py::test_update_member_role, qa/automation/backend/modules/test_orgs.py::test_update_org_app_creation_role

## TC-rbac-019: Field-level security bypassed for Admin & super-admin
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_roles.py::test_an_admin_is_not_subject_to_field_permissions

## TC-rbac-020: Runtime-granted super admin (DB flag) can create orgs
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_orgs.py::test_a_runtime_granted_super_admin_can_create_an_org

## TC-rbac-021: Org creation gate rejects non-super-admins when allowlist is set
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_orgs.py::test_create_org_forbidden_for_regular_user

## TC-rbac-022: Env-allowlisted super admin sees all orgs in GET /orgs
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_orgs.py::test_an_env_super_admin_sees_orgs_it_never_joined

## TC-rbac-023: Env-allowlisted super admin can access a non-member org
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_orgs.py::test_an_env_super_admin_can_open_a_non_member_org

## TC-rbac-024: Env-allowlisted super admin sees all apps in a non-member org
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_orgs.py::test_an_env_super_admin_sees_every_app_in_a_non_member_org

## TC-rbac-025: Env-allowlisted super admin can access a non-member app
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_apps.py::test_an_env_super_admin_can_open_a_non_member_app

## TC-rbac-026: Env-allowlisted super admin can grant the owner role in a non-member org
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_orgs.py::test_an_env_super_admin_can_grant_the_owner_role_in_a_non_member_org

## TC-rbac-027: Org created by an env-allowlisted admin has no explicit owner (parity with DB-flag admins)
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_orgs.py::test_super_admin_creator_gets_no_explicit_membership
