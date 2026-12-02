# QA Run Summary
_Generated: 2026-10-03 00:27:41 UTC_

| Suite | Tests | Failures | Errors | XFailed | Skipped | Time |
|---|---:|---:|---:|---:|---:|---:|
| Backend (per API route module) | 2019 | 0 | 0 | 44 | 1 | 2045.28s |
| Security regression | 252 | 0 | 0 | 1 | 0 | 10.01s |
| E2E (Playwright) | 35 | 0 | — | — | 0 | 104.22s |

_XFailed = open defects pinned with `@pytest.mark.xfail(strict=True)`. They are expected, they are not skips, and a fix turns one red (xpass) rather than quietly green — see `qa/README.md`._

## E2E (Playwright)
- Passed: **35**, failed: **0**, skipped: **0**
- Browser traces and screenshots: [e2e-report/index.html](./e2e-report/index.html)

## Performance Smoke (Locust)
- Aggregated requests: **611**
- Aggregated failures: **0**
- Aggregated p95: **500 ms**

## Artifacts
- ✅ [Backend pytest report](./backend-report.html)
- ✅ [Backend JUnit XML](./backend-junit.xml)
- ✅ [Security pytest report](./security-report.html)
- ✅ [Security JUnit XML](./security-junit.xml)
- ✅ [Playwright HTML report](./e2e-report/index.html)
- ✅ [Playwright JSON results](./e2e-results.json)
- ✅ [Locust HTML report](./performance-report.html)
- ✅ [Locust stats CSV](./performance-stats_stats.csv)