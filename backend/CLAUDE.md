# K-Base

## Project Overview

**Pike** is a low-code/no-code application platform and Quickbase competitor. It enables business users and developers to build custom applications, automate workflows, manage relational data, and collaborate — all without deep engineering expertise.

### Core Value Proposition

- Replace spreadsheets and siloed tools with structured, relational data apps
- Drag-and-drop app builder with forms, grids, dashboards, and reports
- Fine-grained role-based access control per app, table, and field
- Workflow automation triggered by data changes or schedules
- API-first: every app and table is accessible via REST API
- Multi-tenant SaaS with isolated workspaces per organization

---

## Key Features (Competitive with Quickbase)

### 1. App Builder

- Visual drag-and-drop interface to create custom business applications
- Apps are composed of **Tables**, **Forms**, **Reports**, **Dashboards**, and **Pages**
- Relationships between tables (one-to-many, many-to-many)
- Formula/calculated fields (similar to spreadsheet formulas)

### 2. Data Management

- Relational data model with typed fields (text, number, date, file, user, formula, etc.)
- Inline grid editing and bulk operations
- Import/export from CSV, Excel
- File attachment support per record

### 3. Forms

- Custom input forms for data entry
- Conditional field visibility rules
- Validation rules per field
- Embeddable forms for external users

### 4. Reports & Dashboards

- Table reports, summary reports, chart reports
- Filters, grouping, and sorting
- Dashboard widgets: charts, KPIs, tables, calendars
- Scheduled report delivery via email

### 5. Workflow Automation

- Trigger types: record created, record changed, scheduled (cron), webhook/API call
- Actions: create/update/delete records, send email, call webhook, run formula
- Multi-step pipelines with conditional branching

### 6. Access Control & App Sharing

#### Sharing & Invitations

- Any app can be shared with other members of the same tenant by sending an invite via email or username
- Invitees receive an email with an accept link; pending invites are visible and cancellable by the app Admin
- An app member can be removed or have their role changed at any time by an Admin
- Sharing is scoped to the app — a user invited to one app does not gain access to other apps in the org

#### Built-in Roles (per app)

| Role            | What they can do                                                                        |
| --------------- | --------------------------------------------------------------------------------------- |
| **Viewer**      | Read records, view reports and dashboards. Cannot create, edit, or delete anything      |
| **Contributor** | Viewer + create/edit/delete records, submit forms. Cannot modify app schema or settings |
| **Admin**       | Full access — schema changes, publish, manage members, configure roles and workflows    |

#### Custom Roles

- Admins can define custom roles with fine-grained permission toggles per resource type
- Permission axes: **resource** (table, form, report, dashboard, workflow) × **action** (view, create, edit, delete, export, manage)
- Field-level permissions: hide or make read-only specific fields for a given role
- Row-level security: attach a filter condition to a role so members only see records matching the rule (e.g. `assigned_to = current_user`)
- Custom roles can be cloned from a built-in role and then modified

#### Permission Enforcement

- Every API request resolves the caller's effective permissions from their role before executing
- Field-level restrictions are applied at the query layer — hidden fields are stripped from responses
- Row-level filters are injected as SQL `WHERE` clauses automatically

### 7. API & Integrations

- REST API auto-generated per app/table
- Webhook support (inbound and outbound)
- OAuth2-based third-party integrations
- Zapier / Make (Integromat) connector

### 8. Multi-Tenancy & Workspaces

- Organizations with isolated workspaces
- App sandboxing and environment promotion (dev → prod)

### 9. App Publishing & Versioning

- Apps have two states: **Draft** (work in progress) and **Published** (live version users interact with)
- Publishing an app creates an immutable `AppVersion` snapshot containing the full app schema: tables, fields, forms, reports, dashboards, workflows, roles, and relationships
- Versions are numbered with semantic labels: `v1`, `v2`, `v3` — with an optional human-readable release note per publish
- **Revert** — any previous published version can be restored in one click; the system re-applies the stored schema snapshot and creates a new version entry marking the revert (e.g. `v5 — reverted to v3`)
- A full **version history timeline** is shown per app with timestamp, publisher (user), version number, release notes, and a diff summary of what changed
- **Schema diff on publish** — before confirming a publish, the UI shows a structured diff: fields added/removed/changed, forms modified, workflows added/removed
- Draft changes never affect live users — published version is served until the next explicit publish
- Shared tables (cross-app) track which version of the field schema was active at each publish point

### 10. Table Reuse Across Apps (Shared Tables)

- A table defined in one app is visible to every other app in the same org — there is no opt-in link step
- **Each table owns exactly one physical DB table** — placed in its org's Postgres schema as a human-readable name (e.g. `org_acme_a1b2c3.customers`) — regardless of how many apps reference it
- When a user creates a table in the UI, the system immediately provisions a real physical DB table with proper columns and indexes via DDL
- Apps reference tables by id; the shared org schema means no data duplication and no cross-schema reach
- Each app can layer its own field visibility, permissions, and views on top of a shared table without affecting other apps
- Schema changes (add/rename/drop field) to a shared table propagate to all apps referencing it
- **No app owns a table.** Tables are org assets scoped only by `Table.org_id`; table-level lifecycle (rename, drop, export) is open to any app in the org, and read/write on records is decided per app by roles, field permissions and row filters
- App export ships **every table in the org**, and deleting an app never deletes a table
- The app whose roles apply to a request is the *acting* app — `X-Pike-App-Id`, or, absent that header, the app in the table's org where the user holds a role (see `ActingApp` in `app/api/deps.py`)
- Circular dependencies between shared tables across apps are detected and rejected

### 11. Database Designer

- Visual canvas to create and arrange tables as draggable nodes
- Draw relationships between tables directly on the canvas (one-to-one, one-to-many, many-to-many)
- Inline field editor per table node (add, rename, type, required, unique flags)
- Auto-generates the underlying schema when tables/relationships are saved
- Relationship lines show cardinality labels and the linked field names (FK → PK)
- Mini-map for navigating large schemas with many tables
- Read-only "schema view" mode for non-admin users to browse the data model
- Export schema diagram as PNG/SVG for documentation

### 12. Centralized Audit Log

- Every action across the platform emits a structured audit event
- Event categories: **Data** (record CRUD), **Schema** (table/field changes), **Auth** (login, token, role changes), **Workflow** (trigger fired, action executed), **Admin** (org/app/user management)
- Each event captures: `event_id`, `timestamp`, `org_id`, `app_id` (if applicable), `actor` (user or system), `actor_ip`, `resource_type`, `resource_id`, `action`, `before` (snapshot), `after` (snapshot), `status` (success/failure)
- Centralized log viewer UI with filtering by org, app, actor, resource type, action, and time range
- Immutable — audit records are append-only and cannot be edited or deleted
- Exportable as CSV or JSON for compliance reporting
- Retention policy configurable per org (e.g. 90 days, 1 year, unlimited)

---

## Tech Stack (To Be Finalized)

| Layer                   | Technology                                     |
| ----------------------- | ---------------------------------------------- |
| Frontend                | React + TypeScript                             |
| Backend / Control Plane | Python — FastAPI (this repo)                   |
| Database                | PostgreSQL                                     |
| Auth                    | JWT + OAuth2 (Auth0 or custom)                 |
| Workflow Engine         | Internal event-driven engine                   |
| Storage                 | S3-compatible (file attachments)               |
| Infra (dev)             | `uv` + `vite dev` + SQLite (`dev.db`)          |
| Infra (prod)            | Railway / Render (backend) + Vercel (frontend) |
| API Gateway             | REST (OpenAPI spec)                            |

---

## Repository Role: Control Plane

This repo (`pikecontrolplane`) is the **backend control plane** responsible for:

- Tenant and organization management
- App/table/field/form/report metadata (schema registry)
- Authentication and authorization enforcement
- Workflow engine orchestration
- API gateway routing to tenant data planes
- Billing and subscription management (future)

---

## Architecture Notes

- **Control Plane** (this repo): manages metadata, auth, orgs, app schemas, and orchestration
- **Data Plane** (separate repo/service): stores and queries actual user data per tenant, runs workflows
- Communication between planes via internal gRPC or REST

### Physical Table Provisioning

- Each **org** gets a dedicated Postgres schema named `org_{slug}_{shortid}` (e.g. `org_acme_a1b2c3`), created when the org is provisioned. All of the org's apps write into it — the org, not the app, is the storage boundary
- Every user-defined table is backed by a **dedicated physical DB table** in its org's schema, named from the table's slug (e.g. `org_acme_a1b2c3.customers`). Collisions are deduped org-wide with a `_2`, `_3` suffix
- Physical names are **frozen at creation** — renaming a table updates only its display name, never the underlying DDL
- Migration `191` moved every pre-existing `app_{slug}_{shortid}` schema and legacy `public.tbl_{table_id}` table into the owning org's schema; `apps.db_schema` no longer exists
- When a table is created in the UI, `TableProvisioningService` executes a `CREATE TABLE` DDL statement immediately — no EAV (Entity-Attribute-Value) or JSON blob storage
- Fields map to real typed columns; indexes are created on lookup/foreign-key fields automatically
- When a field is added/removed/renamed, `ALTER TABLE` DDL is issued and the change is recorded in the schema registry
- Apps never share a single wide "records" table — each logical table is its own physical table for performance and proper indexing
- Cross-app table reuse is free: sibling apps share the org schema, so they reference the same physical table rather than duplicating data
- DDL operations run inside a transaction; if provisioning fails the table metadata record is rolled back

---

## Development Guidelines

- All endpoints must be authenticated (JWT bearer token) unless explicitly marked public
- Validate all inputs at the API boundary using Pydantic schemas — never trust client-supplied data
- Use structured logging (structlog, JSON) with trace IDs on every request
- Write unit tests for services; integration tests for API routes using `pytest` + `httpx`
- No direct DB calls from route handlers — use a service → repository layer
- Use `async`/`await` throughout (FastAPI async routes, SQLAlchemy async sessions)
- Follow RESTful conventions: `GET /apps`, `POST /apps`, `GET /apps/{id}`, etc.
- Return consistent error shapes: `{ "error": { "code": "...", "message": "..." } }`
- Use `Depends()` for dependency injection (DB session, current user, permissions)
- **SQLAlchemy is the single ORM for both dev and prod** — only `DATABASE_URL` changes:
  - Dev: `DATABASE_URL=sqlite+aiosqlite:///./dev.db`
  - Prod: `DATABASE_URL=postgresql+asyncpg://user:pass@host/dbname`
- Never commit `dev.db` — add it to `.gitignore`
- **DDL (CREATE/ALTER TABLE) is handled by `TableProvisioningService`, never by Alembic** — Alembic only manages the control plane's own schema (orgs, apps, metadata tables); user-defined tables are provisioned at runtime
- Always wrap DDL + metadata writes in a single transaction — if `CREATE TABLE` fails, the metadata record must not be committed

---

## Key Domain Models

```
Org → db_schema (org_{slug}_{shortid} — one Postgres schema per org)
    → Tables → Fields → PhysicalColumn (in org_{slug}_{shortid}.{slug})
             → Records            (in org_{slug}_{shortid}.{slug})
    → Apps → AppVersions (v1, v2 … immutable snapshots)
           → Forms  → FormFields
           → Reports
           → Dashboards
           → Workflows → Steps
Users → OrgMemberships
      → AppMemberships → Role (Viewer | Contributor | Admin | custom)
                       → CustomRole → PermissionGrants (resource, action, allowed)
                                    → FieldPermissions (field_id, hidden | readonly)
                                    → RowSecurityFilters (table_id, filter_expr)
AppInvite → (app_id, invitee_email, role_id, status: pending|accepted|cancelled, expires_at)
AuditEvent → (Org, App?, Actor, ResourceType, ResourceId, Action, Before, After)

Table scope: Table.org_id  (the ONLY scope — no owning app; every app in the org
                            can reference, alter and export every table in it)
```

---

## Project Structure

### Backend (`pikecontrolplane/`)

```
pikecontrolplane/
├── app/
│   ├── main.py                          # FastAPI app factory and startup
│   ├── api/
│   │   ├── deps.py                      # Shared dependencies (DB session, current user)
│   │   ├── router.py                    # Top-level API router (includes all sub-routers)
│   │   ├── middleware/
│   │   │   ├── auth.py                  # JWT validation
middleware
│   │   │   ├── logging.py               # Structured request logging
│   │   │   └── tenant.py                # Tenant context injection
│   │   └── routes/
│   │       ├── orgs.py                  # /orgs endpoints
│   │       ├── apps.py                  # /apps endpoints (CRUD + draft/published status)
│   │       ├── publishing.py            # POST /apps/{id}/publish, GET /apps/{id}/versions, POST /apps/{id}/versions/{v}/revert, GET /apps/{id}/versions/{v}/diff
│   │       ├── tables.py                # /apps/{id}/tables — create (provisions physical table), list (org-wide), delete
│   │       ├── fields.py                # /tables/{id}/fields endpoints
│   │       ├── forms.py                 # /apps/{id}/forms endpoints
│   │       ├── reports.py               # /apps/{id}/reports endpoints
│   │       ├── dashboards.py            # /apps/{id}/dashboards endpoints
│   │       ├── workflows.py             # /apps/{id}/workflows endpoints
│   │       ├── users.py                 # /users endpoints
│   │       ├── roles.py                 # /apps/{id}/roles — CRUD for custom roles + permission grants
│   │       ├── members.py               # /apps/{id}/members — list members, change role, remove member
│   │       ├── invitations.py           # /apps/{id}/invitations — send invite, cancel; GET /invitations/{token}/accept
│   │       ├── audit.py                 # GET /audit/events — query and export audit log
│   │       └── designer.py              # GET|PUT /apps/{id}/designer — canvas layout + relationships
│   ├── services/
│   │   ├── org_service.py               # Org business logic
│   │   ├── app_service.py               # App lifecycle and schema management
│   │   ├── publishing_service.py        # Publish app: snapshot schema → AppVersion, bump version number
│   │   ├── revert_service.py            # Revert to a prior AppVersion: re-apply snapshot, emit new version entry
│   │   ├── diff_service.py              # Compute structured schema diff between two AppVersions
│   │   ├── table_service.py             # Table/field schema operations (metadata)
│   │   ├── provisioning_service.py      # DDL execution: CREATE/ALTER/DROP TABLE for user-defined tables
│   │   ├── form_service.py              # Form builder logic
│   │   ├── report_service.py            # Report definition logic
│   │   ├── workflow_service.py          # Workflow orchestration
│   │   ├── auth_service.py              # Auth, token issuance, OAuth2
│   │   ├── permission_service.py        # Resolves effective permissions for a user+app, enforces at API layer
│   │   ├── invitation_service.py        # Send invite email, accept/cancel invite, expiry handling
│   │   ├── membership_service.py        # Add/remove app members, change role
│   │   ├── custom_role_service.py       # CRUD for custom roles, permission grants, field perms, row security
│   │   ├── audit_service.py             # Audit query/filter/export logic
│   │   └── designer_service.py          # Relationship creation, FK enforcement, canvas persistence
│   ├── repositories/
│   │   ├── org_repo.py                  # DB queries for orgs
│   │   ├── app_repo.py                  # DB queries for apps (includes draft/published state)
│   │   ├── version_repo.py              # DB queries for AppVersion history, latest, by number
│   │   ├── table_repo.py                # DB queries for table metadata and field definitions
│   │   ├── form_repo.py                 # DB queries for forms
│   │   ├── report_repo.py               # DB queries for reports
│   │   ├── workflow_repo.py             # DB queries for workflows
│   │   ├── user_repo.py                 # DB queries for users and org memberships
│   │   ├── role_repo.py                 # DB queries for roles, permission grants, field/row rules
│   │   ├── membership_repo.py           # DB queries for app memberships and invitations
│   │   ├── audit_repo.py                # Append-only audit event queries
│   │   └── relationship_repo.py         # DB queries for table relationships and canvas positions
│   ├── models/
│   │   ├── org.py                       # SQLAlchemy ORM models: Org, Workspace
│   │   ├── app.py                       # App model (status: draft | published, current_version_id)
│   │   ├── app_version.py               # AppVersion model (version_number, snapshot: JSON, published_by, notes, reverted_from)
│   │   ├── table.py                     # Table model (org_id — no owning app, physical_table_name: org_{slug}_{shortid}.{slug})
│   │   ├── field.py                     # Field model (name, type, indexed, required, unique)
│   │   ├── relationship.py              # TableRelationship model (type, from_table, to_table, FK field, canvas x/y)
│   │   ├── form.py                      # Form, FormField models
│   │   ├── report.py                    # Report, Dashboard models
│   │   ├── workflow.py                  # Workflow, Step, Trigger models
│   │   ├── user.py                      # User, OrgMembership models
│   │   ├── role.py                      # Role (built-in + custom), PermissionGrant, FieldPermission, RowSecurityFilter
│   │   ├── app_membership.py            # AppMembership (user_id, app_id, role_id)
│   │   ├── app_invite.py                # AppInvite (email, role_id, token, status, expires_at)
│   │   └── audit.py                     # AuditEvent model (append-only, no updates/deletes)
│   ├── schemas/
│   │   ├── org.py                       # Pydantic request/response schemas for orgs
│   │   ├── app.py                       # Pydantic schemas for apps (PublishRequest, VersionResponse, DiffResponse)
│   │   ├── app_version.py               # Pydantic schemas for AppVersion list, detail, revert request
│   │   ├── table.py                     # Pydantic schemas for tables/fields
│   │   ├── form.py                      # Pydantic schemas for forms
│   │   ├── report.py                    # Pydantic schemas for reports
│   │   ├── workflow.py                  # Pydantic schemas for workflows
│   │   ├── user.py                      # Pydantic schemas for users
│   │   ├── role.py                      # Pydantic schemas for roles, permission grants, field/row rules
│   │   ├── membership.py                # Pydantic schemas for members list, invite request, role change
│   │   ├── audit.py                     # Pydantic schemas for audit events and filters
│   │   └── relationship.py              # Pydantic schemas for table relationships and canvas layout
│   ├── audit/
│   │   ├── emitter.py                   # emit_event() helper — called throughout the app
│   │   ├── middleware.py                # Request-level audit context (actor, IP, trace ID)
│   │   └── events.py                    # Enum of all event types (RECORD_CREATED, FIELD_DELETED, etc.)
│   ├── workflow/
│   │   ├── engine.py                    # Workflow execution engine
│   │   ├── triggers/
│   │   │   ├── record_trigger.py        # Fires on record create/update/delete
│   │   │   ├── schedule_trigger.py      # Cron-based triggers (APScheduler)
│   │   │   └── webhook_trigger.py       # Inbound webhook triggers
│   │   └── actions/
│   │       ├── email_action.py          # Send email action
│   │       ├── webhook_action.py        # Call external webhook action
│   │       └── record_action.py         # Create/update/delete record action
│   ├── auth/
│   │   ├── jwt.py                       # JWT sign/verify helpers (python-jose)
│   │   └── oauth.py                     # OAuth2 provider integrations
│   ├── core/
│   │   ├── config.py                    # Settings via pydantic-settings / .env
│   │   ├── errors.py                    # Typed exception classes and HTTP error handlers
│   │   ├── logger.py                    # Structured JSON logger (structlog)
│   │   └── pagination.py                # Cursor/offset pagination helpers
│   └── db/
│       ├── session.py                   # SQLAlchemy async engine and session factory
│       └── base.py                      # Declarative base for all ORM models
├── alembic/
│   ├── env.py                           # Alembic migration environment
│   ├── script.py.mako
│   └── versions/
│       ├── 001_create_orgs.py
│       ├── 002_create_apps.py
│       ├── 003_create_tables.py
│       ├── 004_create_fields.py
│       ├── 005_create_forms.py
│       ├── 006_create_reports.py
│       ├── 007_create_workflows.py
│       ├── 008_create_users_roles.py
│       ├── 009_create_audit_events.py
│       ├── 010_create_table_relationships.py
│       ├── 011_create_app_versions.py
│       └── 012_create_memberships_invites_custom_roles.py
├── tests/
│   ├── conftest.py                      # Pytest fixtures, test DB setup
│   ├── unit/                            # Unit tests for services/helpers
│   └── integration/                     # Integration tests against a real DB
├── docs/
│   └── openapi.yaml                     # OpenAPI 3.0 spec (auto-generated by FastAPI)
├── .env                                 # Local dev secrets (never committed)
├── .env.example                         # Template — committed, no secrets
├── .env.production                      # Prod env var template (values set in Railway/Render dashboard)
├── alembic.ini                          # Alembic config
├── pyproject.toml                       # Dependencies (uv) + ruff/pytest config
├── uv.lock                              # Locked dependency manifest
├── Makefile                             # Common dev targets
└── CLAUDE.md
```

---

### Frontend (`pikefrontend/`)

```
pikefrontend/
├── public/
│   └── favicon.ico
├── index.html                           # Vite entry HTML (at root, not in public/)
├── src/
│   ├── main.tsx                         # React entry point
│   ├── App.tsx                          # Root component, router setup
│   ├── api/
│   │   ├── client.ts                    # Axios/fetch base client (auth headers, error handling)
│   │   ├── orgs.ts                      # API calls for orgs
│   │   ├── apps.ts                      # API calls for apps
│   │   ├── publishing.ts                # publish, listVersions, getVersionDiff, revertToVersion
│   │   ├── tables.ts                    # API calls for tables/fields
│   │   ├── forms.ts                     # API calls for forms
│   │   ├── reports.ts                   # API calls for reports
│   │   ├── workflows.ts                 # API calls for workflows
│   │   ├── users.ts                     # API calls for users
│   │   ├── members.ts                   # listMembers, updateMemberRole, removeMember
│   │   ├── invitations.ts               # sendInvite, cancelInvite, acceptInvite
│   │   ├── roles.ts                     # listRoles, createCustomRole, updateRole, deleteRole, cloneRole
│   │   ├── audit.ts                     # API calls for audit log (query, export)
│   │   └── designer.ts                  # API calls for designer canvas layout and relationships
│   ├── components/
│   │   ├── ui/                          # Base design system components (Button, Input, Modal, etc.)
│   │   ├── layout/
│   │   │   ├── AppShell.tsx             # Main layout: sidebar + topbar + content area
│   │   │   ├── Sidebar.tsx              # App navigation sidebar
│   │   │   └── Topbar.tsx               # Header with org switcher, user menu
│   │   ├── app-builder/
│   │   │   ├── AppCanvas.tsx            # Drag-and-drop app builder canvas
│   │   │   ├── FieldEditor.tsx          # Field type picker and config panel
│   │   │   └── TableRelationshipMap.tsx # Visual table relationship diagram
│   │   ├── db-designer/
│   │   │   ├── DesignerCanvas.tsx       # React Flow canvas — tables as nodes, relationships as edges
│   │   │   ├── TableNode.tsx            # Draggable table node: shows fields, types, PK/FK badges
│   │   │   ├── RelationshipEdge.tsx     # Styled edge with cardinality labels (1:N, M:N, 1:1)
│   │   │   ├── FieldRow.tsx             # Inline field row inside a TableNode (name, type, flags)
│   │   │   ├── AddTablePanel.tsx        # Side panel to create a new table on the canvas
│   │   │   ├── RelationshipConfig.tsx   # Drawer to configure relationship type and FK field
│   │   │   ├── DesignerMiniMap.tsx      # Mini-map for navigating large schemas
│   │   │   └── DesignerToolbar.tsx      # Toolbar: add table, fit view, export PNG/SVG, read-only toggle
│   │   ├── grid/
│   │   │   ├── DataGrid.tsx             # Inline-editable data grid (like Airtable)
│   │   │   ├── GridToolbar.tsx          # Filter, sort, group controls
│   │   │   └── CellRenderers.tsx        # Per-field-type cell display/edit components
│   │   ├── forms/
│   │   │   ├── FormBuilder.tsx          # Drag-and-drop form layout builder
│   │   │   ├── FormRenderer.tsx         # Renders a form for end-user data entry
│   │   │   └── FieldWidget.tsx          # Individual field input widget
│   │   ├── reports/
│   │   │   ├── ReportBuilder.tsx        # Report configuration (filters, grouping, columns)
│   │   │   ├── TableReport.tsx          # Grid-style report view
│   │   │   ├── SummaryReport.tsx        # Aggregated summary report
│   │   │   └── ChartReport.tsx          # Chart visualizations (bar, line, pie)
│   │   ├── dashboard/
│   │   │   ├── DashboardCanvas.tsx      # Drag-and-drop dashboard widget layout
│   │   │   ├── WidgetPicker.tsx         # Widget type selector
│   │   │   └── widgets/
│   │   │       ├── KpiWidget.tsx
│   │   │       ├── ChartWidget.tsx
│   │   │       ├── TableWidget.tsx
│   │   │       └── CalendarWidget.tsx
│   │   ├── workflow/
│   │   │   ├── WorkflowBuilder.tsx      # Visual pipeline builder (nodes + edges)
│   │   │   ├── TriggerConfig.tsx        # Trigger type configuration panel
│   │   │   └── ActionConfig.tsx         # Action step configuration panel
│   │   ├── publishing/
│   │   │   ├── PublishButton.tsx        # Topbar publish CTA (shows draft badge when unpublished changes exist)
│   │   │   ├── SchemaDiffViewer.tsx     # Side-by-side diff of schema changes before confirming publish
│   │   │   ├── VersionHistoryTimeline.tsx # Scrollable version list: version, date, publisher, notes, revert btn
│   │   │   ├── VersionBadge.tsx         # Small badge showing current version (e.g. "v4 — Published")
│   │   │   └── RevertConfirmDialog.tsx  # Confirm dialog before reverting (shows target version details)
│   │   ├── sharing/
│   │   │   ├── InviteMemberDialog.tsx   # Modal: enter email/username, pick role, send invite
│   │   │   ├── RolePickerDropdown.tsx   # Inline dropdown to switch a member's role
│   │   │   ├── PendingInvitesList.tsx   # List of pending invites with cancel option
│   │   │   ├── CustomRoleEditor.tsx     # Full editor: permission toggles, field rules, row filters
│   │   │   ├── PermissionMatrix.tsx     # Grid of resource × action checkboxes for a custom role
│   │   │   ├── FieldPermissionPanel.tsx # Per-table field list with hidden/read-only toggles per role
│   │   │   └── RowSecurityRuleBuilder.tsx # Visual filter builder for row-level security per role
│   │   └── audit/
│   │       ├── AuditLogTable.tsx        # Virtualized table of audit events
│   │       ├── AuditFilters.tsx         # Filter bar: app, actor, resource, action, date range
│   │       ├── AuditEventDetail.tsx     # Drawer showing before/after snapshot diff
│   │       └── AuditExportButton.tsx    # Export filtered results as CSV or JSON
│   ├── pages/
│   │   ├── auth/
│   │   │   ├── LoginPage.tsx
│   │   │   └── OAuthCallbackPage.tsx
│   │   ├── home/
│   │   │   └── HomePage.tsx             # Org home — list of apps
│   │   ├── apps/
│   │   │   ├── AppsListPage.tsx         # All apps in the org
│   │   │   ├── AppHomePage.tsx          # App landing page (tables, forms, reports)
│   │   │   └── AppSettingsPage.tsx      # App-level settings (tabs: General, Members, Roles)
│   │   ├── sharing/
│   │   │   ├── MembersPage.tsx          # List of app members with role badge + remove/change-role actions
│   │   │   └── RolesPage.tsx            # List of all roles (built-in + custom) with edit/clone/delete
│   │   ├── publishing/
│   │   │   ├── PublishPage.tsx              # Confirm publish: shows schema diff + release notes input
│   │   │   └── VersionHistoryPage.tsx       # Timeline of all versions with revert button per entry
│   │   ├── tables/
│   │   │   ├── TablePage.tsx            # Data grid view of a table
│   │   │   └── TableSettingsPage.tsx    # Field management, relationships
│   │   ├── forms/
│   │   │   ├── FormBuilderPage.tsx
│   │   │   └── FormEntryPage.tsx        # Public-facing form entry
│   │   ├── reports/
│   │   │   ├── ReportBuilderPage.tsx
│   │   │   └── ReportViewPage.tsx
│   │   ├── dashboards/
│   │   │   ├── DashboardBuilderPage.tsx
│   │   │   └── DashboardViewPage.tsx
│   │   ├── workflows/
│   │   │   ├── WorkflowListPage.tsx
│   │   │   └── WorkflowBuilderPage.tsx
│   │   ├── designer/
│   │   │   └── DatabaseDesignerPage.tsx     # Full-screen DB designer — canvas + toolbar + panels
│   │   ├── audit/
│   │   │   └── AuditLogPage.tsx         # Centralized audit log viewer (org-wide)
│   │   └── settings/
│   │       ├── OrgSettingsPage.tsx
│   │       ├── MembersPage.tsx
│   │       └── BillingPage.tsx
│   ├── store/
│   │   ├── index.ts                     # Zustand store root
│   │   ├── authStore.ts                 # Auth state (current user, token)
│   │   └── appStore.ts                  # Active app/table context
│   ├── hooks/
│   │   ├── useAuth.ts                   # Auth helpers
│   │   ├── useTable.ts                  # Table data fetching/mutation
│   │   ├── useForm.ts                   # Form state management
│   │   └── usePagination.ts             # Pagination helpers
│   ├── types/
│   │   ├── app.ts                       # TypeScript types matching backend schemas
│   │   ├── table.ts
│   │   ├── form.ts
│   │   ├── report.ts
│   │   ├── workflow.ts
│   │   ├── user.ts
│   │   ├── role.ts                      # Role, BuiltInRole enum, PermissionGrant, FieldPermission, RowSecurityFilter
│   │   ├── membership.ts                # AppMember, AppInvite, InviteStatus types
│   │   ├── audit.ts                     # AuditEvent type, EventCategory enum, filter params
│   │   └── designer.ts                  # TableNode, RelationshipEdge, CanvasLayout types
│   └── utils/
│       ├── formatters.ts                # Date, number, field-type formatters
│       ├── validators.ts                # Client-side validation helpers
│       └── constants.ts                 # App-wide constants
├── .env                                 # Local dev secrets (never committed)
├── .env.example                         # Template — committed, no secrets
├── .env.production                      # Prod env var template (values set in Vercel dashboard)
├── tsconfig.json
├── vite.config.ts                       # Vite bundler config
├── tailwind.config.ts                   # Tailwind CSS config
├── package.json
└── package-lock.json
```

---

## Key Frontend Libraries

| Purpose                | Library                                |
| ---------------------- | -------------------------------------- |
| Framework              | `React 18` + `TypeScript`              |
| Build tool             | `Vite`                                 |
| Routing                | `React Router v6`                      |
| State management       | `Zustand`                              |
| Server state / caching | `TanStack Query (React Query)`         |
| UI components          | `shadcn/ui` + `Radix UI`               |
| Styling                | `Tailwind CSS`                         |
| Drag and drop          | `dnd-kit`                              |
| Data grid              | `TanStack Table`                       |
| Charts                 | `Recharts`                             |
| Forms                  | `React Hook Form` + `Zod`              |
| HTTP client            | `Axios`                                |
| Workflow builder       | `React Flow`                           |
| Theme / dark mode      | `next-themes` (theme provider)         |
| Icon set               | `Lucide React`                         |
| Font                   | `Inter` (variable font via Fontsource) |

---

## Design System & Dark Theme

Pike uses a **professional dark theme as the default**, with a consistent design language across all surfaces.

### Color Palette

| Token              | Value     | Usage                                       |
| ------------------ | --------- | ------------------------------------------- |
| `--background`     | `#0F1117` | Page / app background                       |
| `--surface`        | `#1A1D27` | Cards, panels, sidebars                     |
| `--surface-raised` | `#222536` | Dropdowns, modals, tooltips                 |
| `--border`         | `#2E3148` | All borders and dividers                    |
| `--text-primary`   | `#E8EAF0` | Headings, primary labels                    |
| `--text-secondary` | `#8B90A8` | Subtext, placeholders, captions             |
| `--text-disabled`  | `#4A4F6A` | Disabled states                             |
| `--accent`         | `#6C63FF` | Primary brand — buttons, links, focus rings |
| `--accent-hover`   | `#5A52E0` | Hover state for accent                      |
| `--success`        | `#34D399` | Success states, positive indicators         |
| `--warning`        | `#FBBF24` | Warnings, caution states                    |
| `--danger`         | `#F87171` | Errors, destructive actions                 |
| `--info`           | `#60A5FA` | Info badges, highlights                     |

### Typography

| Element              | Font               | Size   | Weight |
| -------------------- | ------------------ | ------ | ------ |
| App font             | `Inter` (variable) | —      | —      |
| Page heading (H1)    | Inter              | `24px` | 600    |
| Section heading (H2) | Inter              | `18px` | 600    |
| Body                 | Inter              | `14px` | 400    |
| Small / caption      | Inter              | `12px` | 400    |
| Code / monospace     | `JetBrains Mono`   | `13px` | 400    |

### Component Conventions

- **shadcn/ui** components are the base — all overridden via CSS variables to match the dark palette above
- `--radius: 0.5rem` (8px) used consistently on all cards, buttons, inputs, and modals
- Focus rings use `--accent` at 60% opacity
- Sidebar background is `--surface`, main content area is `--background`
- Tables/grids use alternating row shading: odd rows at `--surface`, even rows at `--background`
- Skeleton loaders use `--surface-raised` animated with a shimmer effect

### Tailwind Config

All palette tokens are registered in `tailwind.config.ts` as custom colors so they can be used as utility classes (`bg-surface`, `text-secondary`, `border-border`, `text-accent`, etc.).

### Theme Provider

- `next-themes` wraps the app root and defaults to `dark`
- A theme toggle in the Topbar allows switching to light mode (light palette TBD)
- Theme preference is persisted in `localStorage`

---

## Key Python Libraries

| Purpose          | Library                                          |
| ---------------- | ------------------------------------------------ |
| Web framework    | `fastapi`                                        |
| ASGI server      | `uvicorn`                                        |
| ORM              | `sqlalchemy` (async) — used in both dev and prod |
| Dev DB driver    | `aiosqlite` (SQLite async driver for dev)        |
| Prod DB driver   | `asyncpg` (PostgreSQL async driver for prod)     |
| DB migrations    | `alembic`                                        |
| Data validation  | `pydantic` v2                                    |
| Settings/config  | `pydantic-settings`                              |
| JWT              | `python-jose`                                    |
| Password hashing | `passlib[bcrypt]`                                |
| HTTP client      | `httpx`                                          |
| Scheduler (cron) | `apscheduler`                                    |
| Logging          | `structlog`                                      |
| Testing          | `pytest` + `pytest-asyncio` + `httpx`            |
| Linting/format   | `ruff`                                           |

---

## Tooling

### Development Environment

| Tool                        | Purpose                                                                               |
| --------------------------- | ------------------------------------------------------------------------------------- |
| `uv`                        | Python package manager and virtualenv (replaces pip/poetry) — fast installs, lockfile |
| `uvicorn --reload`          | ASGI dev server with hot reload                                                       |
| `Vite`                      | Frontend dev server with HMR                                                          |
| `SQLite` (dev DB)           | Zero-config local database — no install needed, file-based (`dev.db`)                 |
| `Alembic`                   | DB schema migrations                                                                  |
| `ruff`                      | Python linter + formatter (replaces flake8, black, isort)                             |
| `pytest` + `pytest-asyncio` | Backend unit and integration tests                                                    |
| `Vitest`                    | Frontend unit tests                                                                   |
| `ESLint` + `TypeScript`     | Frontend lint and type checking                                                       |
| `direnv` (optional)         | Auto-load `.env` when entering the project directory                                  |

### Production Environment

| Layer                 | Tool / Service                                                                              |
| --------------------- | ------------------------------------------------------------------------------------------- |
| Backend hosting       | **Railway** — deploy directly from GitHub, managed PostgreSQL add-on, env vars in dashboard |
| Frontend hosting      | **Vercel** — deploy from GitHub, auto preview deployments per PR, env vars in dashboard     |
| Database (prod)       | **Railway PostgreSQL** (managed, auto backups) or **Supabase**                              |
| File storage          | **Cloudflare R2** (S3-compatible, cheap egress) or **AWS S3**                               |
| Email (transactional) | **Resend** or **SendGrid**                                                                  |
| Error tracking        | **Sentry** (both backend and frontend SDKs)                                                 |
| Logging               | **Logtail / Better Stack** — structured log ingestion and search                            |
| Uptime monitoring     | **BetterUptime** or **UptimeRobot**                                                         |
| Secrets management    | Railway/Vercel dashboard env vars (no `.env` files in prod)                                 |
| CI/CD                 | **GitHub Actions** — lint, test, and deploy on push to `main`                               |

### Backend Makefile Targets

| Target                  | Description                                                                  |
| ----------------------- | ---------------------------------------------------------------------------- |
| `make run`              | Start uvicorn with hot reload (`uv run uvicorn app.main:app --reload`)       |
| `make test`             | Run unit tests (`uv run pytest tests/unit`)                                  |
| `make test-integration` | Run integration tests against local SQLite (`dev.db`)                        |
| `make migrate`          | Apply pending migrations (`uv run alembic upgrade head`)                     |
| `make migrate-new`      | Generate a new migration (`uv run alembic revision --autogenerate -m "..."`) |
| `make lint`             | Run ruff linter                                                              |
| `make format`           | Auto-format with ruff                                                        |
| `make install`          | Install dependencies (`uv sync`)                                             |

### Frontend NPM Scripts

| Script              | Description                                  |
| ------------------- | -------------------------------------------- |
| `npm run dev`       | Start Vite dev server (hot reload)           |
| `npm run build`     | Production build                             |
| `npm run preview`   | Preview production build locally             |
| `npm run lint`      | Run ESLint                                   |
| `npm run typecheck` | Run TypeScript type checker (`tsc --noEmit`) |
| `npm run test`      | Run Vitest unit tests                        |

### GitHub Actions CI (`.github/workflows/`)

| Workflow          | Trigger             | Steps                                                  |
| ----------------- | ------------------- | ------------------------------------------------------ |
| `backend-ci.yml`  | push / PR to `main` | `uv sync` → lint → test → deploy to Railway            |
| `frontend-ci.yml` | push / PR to `main` | `npm ci` → lint → typecheck → build → deploy to Vercel |

---

## Glossary

| Term           | Meaning                                                                                            |
| -------------- | -------------------------------------------------------------------------------------------------- |
| App            | A custom business application built on Pike                                                        |
| Table          | A structured data container backed by a dedicated physical DB table (`{app_schema}.{slug}`)        |
| Field          | A typed column within a Table                                                                      |
| Record         | A row of data in a Table                                                                           |
| Form           | A UI for creating/editing Records                                                                  |
| Report         | A saved query/view over Table data                                                                 |
| Dashboard      | A page combining multiple Reports/widgets                                                          |
| Workflow       | An automated process triggered by events or schedule                                               |
| Workspace      | An Org's isolated environment for their Apps                                                       |
| Role           | A named set of permissions assigned to users within an App (Viewer, Contributor, Admin, or custom) |
| Custom Role    | An admin-defined role with fine-grained resource × action permission toggles                       |
| App Member     | A tenant user who has been granted access to a specific App with a given Role                      |
| Invite         | A pending request sent to a user (by email/username) to join an App with a specified Role          |
| AppVersion     | An immutable snapshot of an App's full schema taken at publish time                                |
| Draft          | An App state where changes are in progress and not yet visible to end users                        |
| Published      | An App state where the latest AppVersion is live and served to users                               |
| Shared Table   | A Table owned by one App and used by other Apps in the same org — visibility is org-wide, no link needed |
| Physical Table | The actual DB table provisioned at runtime in the owning org's schema (e.g. `org_acme_a1b2c3.customers`) |
| Audit Event    | An immutable structured log entry capturing every action taken across the platform                 |
