# 13 — Performance Smoke

Locust-driven 30-second smoke at 10 concurrent users against the FastAPI control plane. Designed to catch hot-path regressions, not measure capacity. See [`qa/automation/performance/README.md`](../automation/performance/README.md).

## TC-perf-001: `GET /health` p95 latency
- **Priority:** P0
- **Type:** performance
- **Automation:** qa/automation/performance/locustfile.py::AnonymousUser.health
- **Expected (informational):** p95 < 50 ms

## TC-perf-002: `POST /auth/login` p95 latency
- **Priority:** P0
- **Type:** performance
- **Automation:** qa/automation/performance/locustfile.py::AuthenticatedUser.on_start (login step)
- **Expected (informational):** p95 < 800 ms (bcrypt-bound)

## TC-perf-003: `GET /users/me` p95 latency
- **Priority:** P0
- **Type:** performance
- **Automation:** qa/automation/performance/locustfile.py::AuthenticatedUser.get_me
- **Expected (informational):** p95 < 200 ms

## TC-perf-004: `GET /orgs` p95 latency
- **Priority:** P0
- **Type:** performance
- **Automation:** qa/automation/performance/locustfile.py::AuthenticatedUser.list_orgs
- **Expected (informational):** p95 < 250 ms

## TC-perf-005: Zero failures during smoke
- **Priority:** P0
- **Type:** performance
- **Automation:** qa/automation/performance/locustfile.py (aggregate Failure Count column)
- **Expected:** `performance-stats_failures.csv` is empty or has zero rows beyond the header.
