# Performance Smoke

Locust-based load test that exercises the FastAPI control plane for 30 seconds at 10 concurrent users. Designed as a CI-friendly **regression smoke**, not a capacity benchmark.

## Run

```bash
locust -f qa/automation/performance/locustfile.py \
  --headless -u 10 -r 2 -t 30s \
  --host http://localhost:8000 \
  --html qa/results/latest/performance-report.html \
  --csv  qa/results/latest/performance-stats
```

The runner script (`qa/run.ps1` / `qa/run.sh`) invokes this automatically as part of the `performance` phase.

## Endpoints under test

| Endpoint | Why |
|---|---|
| `GET  /health` | Liveness baseline — should stay sub-millisecond. |
| `POST /auth/register` | Bcrypt hashing is the hottest CPU path on this service. |
| `POST /auth/login` | Bcrypt verify + JWT signing. |
| `GET  /users/me` | JWT verification + a single async DB read. |
| `GET  /orgs` | List query against the orgs table. |

## SLA thresholds (informational — not yet enforced)

- `GET /health` p95 < 50 ms
- `POST /auth/login` p95 < 800 ms (bcrypt is intentionally slow)
- `GET /users/me` p95 < 200 ms
- 0 error rows in `performance-stats_failures.csv`

Tune `--users` / `--spawn-rate` / `--run-time` for longer or heavier runs locally. Do **not** point this at a shared environment without coordination.
