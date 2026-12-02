# QA — Test Cases, Automation, and Results

Centralized quality assurance for KBase / Pike. Replaces the legacy `backend/tests/` and `frontend/e2e/` folders and the `pr-checks.yml` CI workflow.

## Layout

```
qa/
├── test-cases/        Human-readable test case specs per feature (markdown)
├── automation/
│   ├── backend/
│   │   ├── conftest.py     Harness: engine, schema build/teardown, shard bootstrap
│   │   ├── planes.py       Control-plane / data-plane helpers used by the suites
│   │   ├── modules/        One pytest file per backend API route module
│   │   └── services/       Engines and services that sit behind no single router
│   ├── e2e/           Playwright — browser end-to-end (sole frontend e2e source)
│   ├── security/      Vulnerability regression suite (formula RCE, SQL ident, RNG, OWASP)
│   └── performance/   Locust smoke (10 users, 30 s)
├── results/
│   └── latest/        HTML + JUnit reports from the most recent run (committed)
├── run.ps1            Windows runner (primary)
├── run.sh             POSIX runner (Linux / macOS)
├── requirements.txt   Python deps for the qa suite (pytest, pytest-html, locust, httpx)
├── pyproject.toml     Pytest config + markers
└── conftest.py        sys.path bootstrap so qa tests can import `app.*` from backend
```

## What we test today

| Tier | Location | Organised by | Focus |
|---|---|---|---|
| Backend — routes | `automation/backend/modules/` | API route module | One suite per file in `backend/app/api/routes/` — 42 suites, 1534 tests |
| Backend — services | `automation/backend/services/` | Service / engine | 27 suites, 543 tests, for the code no single router owns |
| Security | `automation/security/` | Vulnerability class | Formula RCE, SQL identifier injection, OWASP smoke, UUID source |
| E2E (Playwright) | `automation/e2e/` | Browser journey | Auth + app smoke, post-login journey, data-grid editing/paste, staged child rows, kanban/map UI regression, UUID entropy |
| Performance | `automation/performance/` | Load profile | Locust load smoke (10 users, 30 s) |

Only the **backend route** tier is organised by module. The rest are organised by
concern, which is the axis that makes them useful — a vulnerability class cuts
across routers, a browser journey crosses a dozen of them, and a load profile is
about concurrency rather than surface area. The non-backend tiers were kept as
they were; the route tier was rewritten from scratch.

### Why there are two backend tiers

A per-router axis is the right one for an HTTP API, but a strict reading of it
loses real coverage, because a lot of this system is not reachable from a route
at all. The workflow execution engine runs from a trigger. The `app/system_tools/`
handlers are dispatched by the agent loop, not by a URL. `blob_cleanup_service`
is swept by a background poller. The KB chunking and contextual-embedding code
only produces a visible difference once an embeddings provider exists, which no
route-level test has.

So `services/` holds the suites that answer "does this engine work", and
`modules/` holds the suites that answer "does this endpoint behave". Where both
apply, the division is written into the files. `modules/test_knowledge_bases.py`
runs with no embeddings provider, which is the state a half-configured app is
really in; `services/test_kb_ingestion.py` mocks one, because chunk metadata and
reindex semantics only exist on the far side of the embedder. Neither set of
assertions is reachable from the other's setup, which is the test for whether a
split is worth having.

One test did move between tiers. The UUID-entropy regression needs a real
browser's `crypto` object, so its behavioural half now lives in
`automation/e2e/journeys/uuid-entropy.spec.ts`, which imports the actual
`frontend/src/utils/defaults.ts` from the dev server. The version in the
security tier could never run — the Python `playwright` package is not a QA
dependency and the security phase executes inside the backend's venv — and it
asserted against an inlined *copy* of `uuidv4` pasted into the test file, so
even when it did run it measured Chromium's RNG rather than the app's code.
`automation/security/test_uuid_entropy.py` keeps the half that needs no
browser: `defaults.ts` must not call `Math.random`.

## Backend suites — one per route module

Every file in `backend/app/api/routes/` (except `__init__.py`) has exactly one
suite named after it, and no suite exists without a router. The suites drive the
**real FastAPI app over ASGI against live PostgreSQL** — real auth, real
permission service, real DDL — and assert the physical result: HTTP status and
body shape, rows in `information_schema`, ciphertext in `app_integrations`,
blobs in storage, `WorkflowRun` records. Nothing in the backend tier touches the
network; the few routers that have egress (ikeGPS, map tiles, Anthropic) are
substituted at a named seam, chosen so the router's own logic still runs.

| Suite | Tests | defects found | Route module |
|---|---:|---:|---|
| `test_agents.py` | 62 | 3 | `agents.py` |
| `test_ai.py` | 61 | 5 | `ai.py` |
| `test_ai_checkpoints.py` | 18 | — | `ai_checkpoints.py` |
| `test_app_integrations.py` | 40 | 4 | `app_integrations.py` |
| `test_apps.py` | 21 | — | `apps.py` |
| `test_attachments.py` | 28 | — | `attachments.py` |
| `test_audit.py` | 37 | 4 | `audit.py` |
| `test_dashboards.py` | 26 | 1 | `dashboards.py` |
| `test_data_grids.py` | 23 | — | `data_grids.py` |
| `test_designer.py` | 29 | 2 | `designer.py` |
| `test_document_templates.py` | 23 | — | `document_templates.py` |
| `test_export_import.py` | 94 | 1 | `export_import.py` |
| `test_fields.py` | 44 | 1 | `fields.py` |
| `test_forms.py` | 27 | 1 | `forms.py` |
| `test_ike_proxy.py` | 67 | 1 | `ike_proxy.py` |
| `test_invitations.py` | 49 | 1 | `invitations.py` |
| `test_knowledge_bases.py` | 41 | 2 | `knowledge_bases.py` |
| `test_lookups.py` | 34 | — | `lookups.py` |
| `test_map_tiles.py` | 53 | 3 | `map_tiles.py` |
| `test_mcp_servers.py` | 31 | — | `mcp_servers.py` |
| `test_members.py` | 23 | — | `members.py` |
| `test_notifications.py` | 21 | 1 | `notifications.py` |
| `test_org_integrations.py` | 30 | 1 | `org_integrations.py` |
| `test_orgs.py` | 47 | — | `orgs.py` |
| `test_publishing.py` | 38 | — | `publishing.py` |
| `test_record_comments.py` | 32 | 2 | `record_comments.py` |
| `test_records.py` | 37 | 1 | `records.py` |
| `test_reports.py` | 31 | 2 | `reports.py` |
| `test_roles.py` | 31 | — | `roles.py` |
| `test_rules.py` | 75 | 2 | `rules.py` |
| `test_runtimes.py` | 38 | 1 | `runtimes.py` |
| `test_saved_views.py` | 18 | — | `saved_views.py` |
| `test_sections.py` | 20 | — | `sections.py` |
| `test_shards.py` | 40 | — | `shards.py` |
| `test_tables.py` | 20 | — | `tables.py` |
| `test_tools.py` | 43 | — | `tools.py` |
| `test_users.py` | 32 | — | `users.py` |
| `test_validation_rules.py` | 30 | — | `validation_rules.py` |
| `test_views.py` | 28 | — | `views.py` |
| `test_workflow_approvals.py` | 29 | 1 | `workflow_approvals.py` |
| `test_workflow_secrets.py` | 28 | 2 | `workflow_secrets.py` |
| `test_workflows.py` | 35 | 1 | `workflows.py` |
| **Total** | **1534** | **43** | 42 modules |

Each suite opens with a docstring naming the module it covers and what is
unusual about it. Where behaviour is shared between two routers, the second
suite points at the first rather than restating it.

## Service suites — the code behind no single router

| Suite | Tests | Subject |
|---|---:|---|
| `test_workflow_nodes.py` | 98 | The workflow engine: template and condition engines, secret resolution, graph traversal, every node type, trigger `fire()`, `save_graph`, manual-run permissions |
| `test_system_tools.py` | 63 | `app/system_tools/` handlers, dispatched through `registry.dispatch` — the entry the agent loop uses, with no HTTP route of its own |
| `test_ai_builder_handlers.py` | 36 | The AI builder handlers, asserted against the database rather than the return value — a handler that returns a convincing dict without writing anything produces a build the model narrates as a success and the user finds empty |
| `test_export_import_contract.py` | 32 | `ExportImportService` called directly — SQL repointing in views and rules, role customisations, workflow triggers, and the failure paths (an uncreatable column, an abandoned import leaving no orphan table) that can only be provoked by injecting a fault |
| `test_generate_document_action.py` | 32 | docxtpl rendering, the sandbox/SSTI guard, the markdown and image filters |
| `test_llm_translate.py` | 30 | Natural-language → filter/formula translation |
| `test_agent_turn_accounting.py` | 29 | Per-turn token accounting, plan-mode request shape, checkpoint formatting |
| `test_record_filters.py` | 29 | Filter compilation to SQL |
| `test_kb_ingestion.py` | 19 | Pre-chunked ingest, reindex semantics, chunk metadata through search and the agent tools (embeddings mocked) |
| `test_agent_loop.py` | 18 | The agent loop against a faked Anthropic client: hop cap, provider failure, session expiry |
| `test_document_intelligence.py` | 14 | Azure Document Intelligence opt-in gating and page-marker handling |
| `test_kb_contextual_embeddings.py` | 12 | Heading breadcrumbs and embed-input composition |
| `test_attachment_parser.py` | 11 | Files-API attachment content blocks |
| `test_integration_service.py` | 11 | App integration encrypt/decrypt and validation |
| `test_template_bank_lifecycle.py` | 11 | The templates KB: auto-creation, never-embed, deletion cleanup |
| `test_blob_cleanup_service.py` | 10 | Enqueue-time storage snapshot, sweep-time backend construction, backoff → dead-letter |
| `test_kb_chunking.py` | 10 | Chunk splitting |
| `test_diff_service.py` | 9 | `compute_diff` between app version snapshots |
| `test_formula_numeric_strings.py` | 9 | Numeric coercion in formula evaluation |
| `test_workflow_record_action.py` | 9 | The record create/update/delete nodes in isolation |
| `test_agent_shared_history.py` | 8 | App-level vs per-user agent transcripts |
| `test_auth_service.py` | 8 | Password hashing and token issuance |
| `test_blob_deletion_outbox.py` | 8 | Every delete path that must enqueue a blob, and the rollback that must not |
| `test_connection_budget.py` | 8 | Pool sizing across shards |
| `test_create_record_page.py` | 7 | Default record-page generation |
| `test_lookup_colors.py` | 6 | Lookup colour assignment |
| `test_org_integration_service.py` | 6 | Org-level integration encrypt/decrypt |
| **Total** | **543** | 27 suites, 1 defect found |

### Defects this suite found — all fixed

Writing the suite turned up 38 product defects across the backend tier — 44
results once parametrisation is counted — plus one long-standing gap in the
security tier (`/auth/register` accepted an empty password). Each was pinned as
an `xfail(strict=True)` carrying its diagnosis, user-visible impact and a
concrete fix. All of them have since been fixed in `backend/` and their markers
removed, so the tests below are now ordinary passing tests. **No pins remain
open** — the per-suite counts above record where the bugs were, not anything
still red. The ones worth knowing about:

| Severity | Where | Defect |
|---|---|---|
| High | `ai.py` | `POST /apps/{id}/ai/execute` ran SQL taken verbatim from the request body, and its org-scope guard ignored unqualified names — so `UPDATE users` reached `public` on the control session |
| High | `ike_proxy.py` | `POST /ike/connect` fetched the caller's `base_url` — authenticated SSRF, with the response and the bearer token both reaching the attacker's host |
| High | `map_tiles.py` | A **Viewer** could rewrite the basemap, rotate or delete the provider key, and aim the server's tile fetcher at any URL |
| High | `export_import.py` | Importing a tables bundle into a different app in the same org — the module's stated purpose — always 500d |
| Medium | `agents.py` | `/api/v1/_sse_diag` shipped unauthenticated; `set_for_agent` validated neither the MCP server id nor its app scope |
| Medium | `app_integrations.py`, `org_integrations.py` | Metadata that was present but malformed escaped as an unhandled Pydantic error — bad input became a 500. Two copies of the same function |
| Medium | `app_integrations.py` | `maps` was advertised as a supported type but validated against the **Anthropic** schema; an empty blob silently destroyed the app's basemap config |
| Medium | `designer.py` | A partial layout save wiped the half it did not mention; relationship `PATCH`/`DELETE` were the only unauthorized routes on the router |
| Medium | `audit.py` | An aware/naive `datetime` mismatch made the app-scoped audit route and export fail for every app |
| Medium | `rules.py` | A missing `ValidationError` import turned both of `/violators`' guard clauses into 500s |
| Medium | `records.py`, `fields.py` | `updated_since` errored on every call; a unique-constraint violation escaped as a 500 instead of a 4xx |
| Low | `dashboards.py`, `workflows.py`, `forms.py` | Fields accepted by the schema and dropped by the service (`display_order`, `cron_expression`, `runtime_id`); `field_count` was always 0 on the detail route |

`strict=True` is what made that cleanup safe: a fix flips the test to **xpass**,
which pytest reports as a **failure** — the signal to delete the marker and lock
the behaviour in as a normal passing test. The suite cannot quietly keep claiming
a fixed bug is open, and it cannot quietly drop one either.

The e2e tier pinned one defect the same way, with Playwright's `test.fail()` —
the direct equivalent, since it also turns an unexpected pass into a red run.
`form-staged-children.spec.ts` showed how far the unique-constraint bug reached
in practice: the `IntegrityError` escaped to the catch-all handler, which
Starlette runs *outside* `CORSMiddleware`, so the 500 shipped with no
`access-control-allow-origin` and the browser reported it as `net::ERR_FAILED`.
Axios calls that a network error, the offline layer filed the row in the outbox,
and the user was told the record saved cleanly while a write sat retrying against
a constraint it could never satisfy. One backend fix —
`RecordService.create_record` raising `ConflictError` on a 23505 — cleared both
pins, which is the clearest evidence the two tiers were describing one bug.

### Expected results & how to read a run

- **Green baseline, backend:** `2077` collected → **`2076` passed, `1` skipped, `0` xfailed, `0` failed, `0` errors** (`1534` route + `543` service).
- **Green baseline, other tiers:** security **`252` passed**; e2e **`35` passed**; performance **`566` requests, `0` failures, p95 `730` ms**.
- **`xfail`** — a real, open bug with a runnable repro. Not a test failure. There
  are none at present; every defect the suite found has been fixed.
- **`xpass` → failure** — the bug got fixed; remove the marker.
- **`skipped`** — one test in `test_shards.py` needs a second shard; a single-shard deployment has nothing to close.
- **`FAILED` / `ERROR`** — a genuine regression or a setup problem. Investigate.
- **Shared-database note:** the suites commit into one `pike_test` and a run
  leaves thousands of orgs, users and schemas behind *while it is in progress*.
  Assertions are written for that: containment rather than equality on listings,
  and never "my row is on page 1" against a capped, unordered endpoint. The
  failure mode to watch for is a test that passes when its file runs alone and
  fails on the pipeline — it is reading rows another suite committed, not
  finding a defect. Three rules cover almost all of it: page through a listing
  rather than sampling one page; scope every direct `SELECT` to the app under
  test, not just to the resource id; and treat anything with a fixed id (the
  App Builder's agent row, the platform shard) as a singleton that may already
  exist.

### The backend tier owns `pike_test` outright

It drops **every schema in the database** at session start *and* at session end,
and it refuses to start unless `DATABASE_URL` names `pike_test` (or a database
listed in `QA_DISPOSABLE_DATABASES`). Both halves matter:

- *End* — a run leaves nothing behind. Dropping only `public` is not enough,
  because every app the suite creates gets its own `org_<slug>_<id>` schema
  alongside it. Those used to leak one per app, forever; a handful of full runs
  had taken `pike_test` past **5000 schemas**, which slows every DDL statement
  in the suite down.
- *Start* — the clean state is established, not assumed. The e2e and performance
  phases run a real server against the same database and register
  `superadmin@test.com` with *their* password. Starting on top of that, every
  `admin` fixture gets 409 from register and then 401 from login, and the tier
  collapses into thousands of setup errors reading "Invalid email or password" —
  which says nothing at all about the cause. This is not hypothetical: it is
  what a re-run in any order other than the pipeline's own used to do.

The security tier re-exports the same session fixture, so it has the same
contract. Phases that need a populated database re-run Alembic themselves.

## Prerequisites

- Python 3.11+ with [uv](https://docs.astral.sh/uv/)
- Node.js 20+
- Docker Desktop (for the Postgres service)
- PowerShell (Windows) or Bash (Linux / macOS)

## Run everything

```powershell
# Windows
./qa/run.ps1

# Linux / macOS
./qa/run.sh
```

Both runners drive the same phases in order, each fail-soft so the aggregated report still generates:

1. **deps**       — install Python + Node deps for the qa tree
2. **services**   — start the Postgres container, run Alembic migrations
3. **backend**    — `pytest qa/automation/backend/modules qa/automation/backend/services` (~35 min for the full tier)
4. **e2e**        — Playwright against a real backend + frontend
5. **security**   — `pytest qa/automation/security/`
6. **performance**— `locust --headless -u 10 -r 2 -t 30s`
7. **summarize**  — write `qa/results/latest/summary.md`

## Run a single phase

```powershell
./qa/run.ps1 -Phase backend
./qa/run.ps1 -Phase security
./qa/run.ps1 -Phase e2e -SkipServices   # reuse already-running services
```

## Run one module

```powershell
uv run --project backend python -m pytest qa/automation/backend/modules/test_workflows.py `
  --rootdir=qa -c qa/pyproject.toml -p no:randomly -q
```

The suites are independent, so a single module is a valid run on its own — that
is the normal loop while working on one router.

## When port 3000 is taken

The e2e phase starts vite on port 3000. If something else on the machine already
holds it, set `PLAYWRIGHT_PORT` and both the dev server and Playwright's
`baseURL` move together:

```powershell
$env:PLAYWRIGHT_PORT = '3100'; ./qa/run.ps1 -Phase e2e
```

Vite is started with `--strictPort`, so it fails loudly rather than sliding to
3001 and leaving Playwright pointed at whatever answers on 3000.

## Which Python the runners use

The QA-owned steps — the deps install, locust, and `summarize.py` — run under an
interpreter the runners resolve themselves rather than the first `python` on
`PATH`. The backend's own `.venv` is usually active in the shell you start a run
from, it sits ahead of the real interpreter, and it contains neither `pip` nor
`locust` — so the performance phase would fail with `No module named locust`,
which reads as a missing dependency rather than as the wrong interpreter.

Set `QA_PYTHON` to override. The backend's own steps are unaffected: they go
through `uv run --project backend`, which chooses its interpreter itself.

## Results

After every run, `qa/results/latest/` contains:

| File | Source |
|---|---|
| `backend-junit.xml` / `backend-report.html` | pytest + pytest-html |
| `e2e-report/index.html` | Playwright HTML reporter |
| `e2e-results.json` | Playwright JSON reporter — the counts `summary.md` reads |
| `security-junit.xml` / `security-report.html` | pytest |
| `performance-report.html` / `performance-stats*.csv` | Locust |
| `summary.md` | Aggregated pass/fail counts + links |

Older runs can be preserved by copying `latest/` to `qa/results/<date>/` before re-running.

## Adding a new test

1. Add or update the matching `qa/test-cases/<NN>-<feature>.md` spec with the `TC-` row.
2. Implement under the right folder:
   - Backend, reachable from an endpoint → `qa/automation/backend/modules/test_<route_module>.py`,
     the suite named after the router that owns it. A new router means a new
     suite; nothing else gets a new file in `modules/`.
   - Backend, not reachable from an endpoint (an engine, a handler the agent
     loop dispatches, a background sweeper) → `qa/automation/backend/services/`,
     named after the service. If a route *can* reach it, prefer `modules/`.
   - Browser E2E → `qa/automation/e2e/journeys/`
   - Vulnerability regression → `qa/automation/security/`
   - Load smoke → `qa/automation/performance/`
3. Reference the test path in the `Automation:` field of the test case.

A failing test gets triaged, never deleted: either the expectation was wrong (fix
the test) or the app is wrong (pin it with `xfail(strict=True)` and a reason that
states the diagnosis, the impact, and the fix). A deliberate trade-off that looks
like a bug becomes a passing test that documents why it is the way it is.

> **Note on `test-cases/`:** every `Automation:` pointer naming a backend node id
> has been repointed at the rewritten suites and verified to resolve against a
> real collected test — 316 pointers, 0 stale. A pointer may name a file or a
> class rather than a single test where the whole group is the guard.
