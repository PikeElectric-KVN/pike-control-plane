# Baseline Run Notes

**Run date:** 2026-05-18
**Branch:** `feature-vulnerabilityfixes-1`

## What was executed

| Phase | Status | Counts |
|---|---|---|
| Backend (unit + integration) | ✅ green | 140 passed |
| Security regression | ✅ green | 238 passed, 1 xfailed, 1 skipped |
| Performance smoke (Locust, 20 s, 10 users) | ✅ green | 363 reqs, 0 failures, p95 540 ms |
| E2E (Playwright) | ⏭️ skipped this baseline | needs `npm ci` in `frontend/` (cold install ~3-5 min) + `npx playwright install chromium`. The config is in place at `qa/automation/e2e/playwright.config.ts`; subsequent runs that have those installed will produce `e2e-report/index.html`. |

## Known findings surfaced by the run

1. **`POST /api/v1/auth/register` accepts empty passwords** (`test_register_rejects_empty_password`, xfailed). The endpoint returns 201 for `password=""`. Tracked separately so the xfail flips green when the validation is added.
2. **38 `datetime.utcnow()` deprecation warnings** across `app/auth/jwt.py`, `app/audit/emitter.py`, `app/services/org_integration_service.py`. Not a security issue today; will break on Python's UTC-removal milestone.
3. **Pydantic v1 `class Config` usage** in `app/api/routes/workflow_secrets.py:34`. Migrate to `model_config = ConfigDict(...)` before Pydantic v3.

## How to reproduce

```powershell
./qa/run.ps1 -Phase backend     # 140 tests in ~25 s
./qa/run.ps1 -Phase security    # 240 tests in ~5 s
./qa/run.ps1 -Phase performance # 20 s Locust against http://127.0.0.1:8001
./qa/run.ps1 -Phase summarize   # regenerates summary.md
```

Postgres must be reachable at `localhost:5432` with the `pikeadmin/pikepassword` credentials and a `pike_test` database (the runner creates it idempotently).
