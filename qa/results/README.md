# QA Results

This folder is the output destination for the runner scripts.

## `latest/`

Always overwritten by `qa/run.ps1` / `qa/run.sh`. Contents:

| File | Generator |
|---|---|
| `backend-junit.xml` / `backend-report.html` | pytest + pytest-html (backend phase) |
| `e2e-report/index.html`                     | Playwright HTML reporter |
| `security-junit.xml` / `security-report.html` | pytest + pytest-html (security phase) |
| `performance-report.html`                   | Locust HTML reporter |
| `performance-stats_stats.csv` etc.          | Locust CSV exports |
| `summary.md`                                | Aggregated pass/fail + links (written by `qa/scripts/summarize.py`) |

## Retention

To keep a historical baseline, copy `latest/` to `qa/results/<date>/` before re-running. Older snapshots are not auto-pruned.
