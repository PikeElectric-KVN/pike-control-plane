# 01 — Authentication

Covers register, login, JWT bearer auth, identity endpoint, and Microsoft SSO presence.

## TC-auth-001: Register a new user with valid credentials
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_users.py::test_register_creates_user
- **Preconditions:** Backend up, Postgres reachable.
- **Steps:** 1) POST `/api/v1/auth/register` with a unique email + valid password. 2) Inspect response body.
- **Expected:** HTTP 201, response contains `id` and `is_active: true`. No `hashed_password` in body.

## TC-auth-002: Register fails on duplicate email
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_users.py::test_register_rejects_duplicate_email
- **Steps:** 1) Register `dup@test.com`. 2) Register `dup@test.com` again.
- **Expected:** Second response is HTTP 409 (conflict).

## TC-auth-003: Login with correct credentials returns bearer token
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_users.py::test_login_returns_bearer_token
- **Expected:** HTTP 200, body contains `access_token` and `token_type: bearer`.

## TC-auth-004: Login with wrong password returns 401
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_users.py::test_login_rejects_wrong_password
- **Expected:** HTTP 401, no token in response.

## TC-auth-005: `GET /users/me` returns identity when authenticated
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_users.py::test_me_returns_the_authenticated_user
- **Expected:** HTTP 200, response email matches the logged-in user.

## TC-auth-006: `GET /users/me` returns 401 without a token
- **Priority:** P0
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_users.py::test_me_requires_authentication
- **Expected:** HTTP 401.

## TC-auth-007: Registration stores a hash, never the plaintext password
- **Priority:** P1
- **Type:** integration
- **Automation:** qa/automation/backend/modules/test_users.py::test_register_stores_a_hash_not_the_password
- **Steps:** 1) Register a user. 2) Read `users.hashed_password` back out of the database. 3) Log in with the original password.
- **Expected:** Stored value != plaintext and carries a bcrypt `$2` prefix; login still succeeds against it.

## TC-auth-008: Login page renders key elements
- **Priority:** P1
- **Type:** e2e
- **Automation:** qa/automation/e2e/smoke/auth.spec.ts:"login page shows key elements"
- **Expected:** Sign-in button, email input, Microsoft SSO button all visible.

## TC-auth-009: Register-then-login redirects to home
- **Priority:** P1
- **Type:** e2e
- **Automation:** qa/automation/e2e/smoke/auth.spec.ts:"register then login redirects to home"
- **Expected:** URL ends on `/home` after login.

## TC-auth-010: Password reset by email (manual)
- **Priority:** P2
- **Type:** manual
- **Automation:** manual
- **Steps:** 1) Trigger forgot-password flow. 2) Receive reset email via SendGrid integration. 3) Follow link, set new password.
- **Expected:** New password works, old password rejected.
