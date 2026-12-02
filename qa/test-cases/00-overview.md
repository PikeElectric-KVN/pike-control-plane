# Test Case Overview

This folder contains human-readable test specifications for every major KBase feature. Each spec is organized by feature area and uses the template below.

## Test case template

```markdown
## TC-<feature>-<NNN>: <short title>
- **Priority:** P0 | P1 | P2
- **Type:** unit | integration | e2e | security | performance
- **Automation:** qa/automation/<path>::<test_name>  (or "manual")
- **Preconditions:** ...
- **Steps:** 1) ... 2) ... 3) ...
- **Expected:** ...
- **Linked spec / ticket:** (optional)
```

## Priority key

| P0 | Blocking — feature is unusable without this passing. |
| P1 | High value — significant degradation if this fails. |
| P2 | Nice-to-have — edge cases, cosmetic, exploratory. |

## Coverage matrix

| # | Spec | Feature | P0 | P1 | P2 | Automated | Manual |
|---|---|---|---:|---:|---:|---:|---:|
| 01 | [01-authentication.md](./01-authentication.md) | Authentication, JWT, OAuth | 6 | 3 | 1 | 9 | 1 |
| 02 | [02-apps-lifecycle.md](./02-apps-lifecycle.md) | App CRUD, draft/published | 5 | 4 | 1 | 8 | 2 |
| 03 | [03-tables-fields.md](./03-tables-fields.md) | Tables, fields, lookups | 6 | 4 | 1 | 9 | 2 |
| 04 | [04-forms.md](./04-forms.md) | Form builder + submit | 4 | 3 | 1 | 6 | 2 |
| 05 | [05-reports-dashboards.md](./05-reports-dashboards.md) | Reports, charts, dashboards | 5 | 4 | 1 | 7 | 3 |
| 06 | [06-workflows.md](./06-workflows.md) | Triggers, schedules, actions | 5 | 3 | 1 | 7 | 2 |
| 07 | [07-publishing-versioning.md](./07-publishing-versioning.md) | Publish, version diff, revert | 5 | 3 | 1 | 7 | 2 |
| 08 | [08-rbac-sharing.md](./08-rbac-sharing.md) | Roles, members, invites | 6 | 3 | 1 | 8 | 2 |
| 09 | [09-audit-log.md](./09-audit-log.md) | Audit recording + export | 4 | 2 | 1 | 5 | 2 |
| 10 | [10-designer.md](./10-designer.md) | Canvas, relationships | 4 | 3 | 1 | 5 | 3 |
| 11 | [11-multi-tenant.md](./11-multi-tenant.md) | Org isolation | 5 | 2 | 1 | 7 | 1 |
| 12 | [12-security-regression.md](./12-security-regression.md) | Vulnerability fixes on this branch | 12 | 0 | 0 | 12 | 0 |
| 13 | [13-performance-smoke.md](./13-performance-smoke.md) | Locust smoke profile | 5 | 0 | 0 | 5 | 0 |
| 14 | [14-ai-builder.md](./14-ai-builder.md) | AI Builder tool handlers | 5 | 12 | 13 | 30 | 0 |
| **Total** | | | **77** | **46** | **24** | **125** | **22** |

## Running the suites

See [`qa/README.md`](../README.md). Quick start:

```powershell
./qa/run.ps1                 # all phases
./qa/run.ps1 -Phase security # only vuln regression
```
