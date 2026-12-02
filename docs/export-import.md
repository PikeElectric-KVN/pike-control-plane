# Export / import

This is the contract for moving work between orgs or deployments. It states exactly what each
bundle contains, what it deliberately leaves out, and — for each import mode — what is INSERTED,
UPDATED, DELETED and PRESERVED in the target.

If the code and this document disagree, the code is the bug. The behaviour described here is
implemented in [`export_import_service.py`](../backend/app/services/export_import_service.py),
[`table_transfer_service.py`](../backend/app/services/table_transfer_service.py),
[`data_model_service.py`](../backend/app/services/data_model_service.py) and
[`export_bundle.py`](../backend/app/services/export_bundle.py).

---

## 1. Two bundles, not one

Tables belong to the **org**, not to an app. Two apps in an org read the same `Work Orders`, and
neither owns it. So there are two bundles, exported and imported separately:

| | Carries | Scope |
| --- | --- | --- |
| **Data model bundle** | tables, fields, relationships, opted-in records, the files in their cells | the whole org |
| **App bundle** (2.0) | forms, pages, reports, views, workflows, agents, rules, roles, knowledge bases — and a manifest **naming** the tables it needs | one app |

An app bundle carries no schema and no rows. It **binds** to the tables the target org already has,
by name. If one is missing the import is refused and names it.

**A clean target therefore takes two steps, in order:** import the data model, then import the app.
That is a real workflow change and the only one. It exists because the alternative was worse: when
an app bundle created tables, importing two apps out of the same org built the org's schema twice,
and nothing afterwards could tell which `Work Orders` was meant.

Migrating an app *change* between orgs that already share a model is still one step — export the
app, import it, done. The model only moves when the model changes.

---

## 2. The data model bundle

### Container

`pike-data-model-{org-slug}-{org-id8}-{v7|unversioned}.zip`:

```
manifest.json                            ← first entry, stored uncompressed
records/{table_eid}.jsonl                ← one JSON object per line, one file per opted-in table
attachments/{attachment_eid}/{filename}  ← the file bytes, verbatim
```

`manifest.json` is written **first** and **without compression** on purpose: it lets the import
screen read the whole manifest by slicing the head of the file, with no zip library and without
uploading anything. Rewriting the archive with another zip tool will usually break that and the
preview will refuse the file.

Rows never exist whole in memory at either end — each table streams from its cursor straight into
its `.jsonl` entry, and back out the same way.

### What is in `manifest.json`

| Key | Contents |
| --- | --- |
| `kind`, `version` | `"pike-data-model"` and `1` (the file format). `kind` is checked on import — an app bundle fed to the model importer is refused with `BAD_BUNDLE`, and vice versa |
| `data_model_version` | `{version_number, fingerprint, published_fingerprint, drifted}` — see §6. `version_number` is `null` if the source org never published |
| `org` | `{name, db_schema}` — the **source** org, informational only. An import always targets the destination's own schema |
| `export_options` | `{record_tables, include_attachments}` — exactly what the exporter was asked for |
| `counts` | `tables`, `records`, `attachments`, `attachment_bytes` — **of the bundle**, not of the source org |
| `tables[]` | name, display name, description, `_physical` (source physical table name), `fields[]`, `record_count`, `has_records` |
| `relationships[]` | type, FK column, junction table name, canvas position |
| `attachments[]` | one entry per file — id, table, record, filename, content type, size. Only emitted when the bytes travel with it |

Every id is a **source** id, carried under `_eid`. The import allocates fresh ids — except record
ids, which are preserved, because that is what keeps attachments and per-row references attached to
the right row.

### Records are opt-in, per table

`record_tables` is a list of table **ids**, empty by default. Schema always travels; rows travel
only for the tables named.

The default is empty because the two things people want out of a model export pull in opposite
directions: moving a schema between environments wants no rows at all, and cloning an org wants the
reference data but rarely the transactional history. Guessing gets one of them wrong, silently.

A table left out arrives with its structure and no rows — and `has_records: false` also means
**Replace will not empty it**. Opting out is "do not touch my rows", not "empty this".

### Attachments

Selected by **table**, because that is what an attachment belongs to here: it is a file in a
record's cell, and a record is part of the data model. Files with no `table_id` — uploaded, never
linked into a cell — cannot be attributed to a table and stay with the app bundle (§3).

Bytes are read through the source's storage backend and written through the target's. Source blob
keys are never reused: each imported file gets a fresh `apps/{target_app_id}/{uuid}/{filename}` key.
File cells hold `pikeblob:{attachment_id}`, rewritten to the new ids on import. Importing rows
without their files leaves those cells pointing at ids that do not exist here — reported as an
`attachments_missing` warning rather than blanked, because the id is the only remaining evidence of
what was attached.

### What a model import does to the target

**It converges, and it never drops.** The thing on the other side of a removed column is somebody's
records, and an import is not the place to decide they are expendable.

| | What happens |
| --- | --- |
| **Table in bundle, not in target** | CREATED, then loaded |
| **Table in both** (name, case-insensitive) | MATCHED — its physical table and all its data survive |
| **Table in target, not in bundle** | **Left alone**. Reported, not acted on |
| **Field in bundle, not in target** | Column ADDED |
| **Field in both, different type** | **Left as it is**, with a `field_type_mismatch` issue. Retyping a live column is a migration, not an import |
| **Field in target, not in bundle** | **Left alone** — listed as `columns_extra` in the plan |
| **Relationship already between the same two tables** (same type, same FK column) | Skipped, so a re-import does not stack a second FK column beside the first |

Rows, for opted-in tables only:

| | Merge (default) | Replace |
| --- | --- | --- |
| Row in bundle, not in target | INSERTED | INSERTED |
| Row in both (same id) | **left untouched** | **OVERWRITTEN from the bundle** |
| Row in target, not in bundle | left untouched | **DELETED** |

`created_by` / `updated_by` are never written by either mode; actors are org-scoped.

The whole import is one transaction: a model lands whole **and** at the right version, or not at
all. A failure drops every physical table and column it created before re-raising, so a failed run
leaves no orphans and a retry does not accumulate name suffixes.

> **The import route is org-scoped.** `POST /orgs/{org_id}/data-model/import` works in an org with
> no apps — a fresh environment is where a model usually arrives first. `table_relationships.app_id`
> is nullable and only records which app drew a relationship (if any); deleting that app keeps the
> relationship. `POST /apps/{app_id}/data-model/import` remains for API callers and stamps the app on
> the relationships it creates.

**Upsert** (`record_mode="upsert"`, used by promotion): a row in both is OVERWRITTEN from the bundle,
a row only in the target is left alone — inserted or updated by id, never deleted.

---

## 3. The app bundle

### Container

`pike-app-{slug}-{id8}.zip` — bundle version **2.0**:

```
manifest.json                            ← first entry, stored uncompressed
kb_text/{doc_eid}.txt                    ← a knowledge base document's extracted text
kb_chunks/{doc_eid}.jsonl                ← its embedded passages, one per line — opt-in
attachments/{attachment_eid}/{filename}  ← app-owned files only
```

The two `kb_*` directories exist for the same reason `records/` does in the model bundle: the
manifest is POSTed **whole** to build an import plan, and a single document's text runs to 2 MB with
a 1536-float vector behind every chunk of it. Both are written straight off a streaming cursor, so a
large knowledge base is never assembled in memory on either side.

No `records/`. Versions **1.0** (a bare `.json` with records inline) and **1.1** still import — see
§7. Detection is by content (`PK\x03\x04` magic), not file extension, so a renamed download works.
Exports are only ever produced at 2.0.

### What is in `manifest.json`

| Key | Contents |
| --- | --- |
| `pike_export_version`, `exported_at` | `"2.0"` and an ISO-8601 UTC timestamp |
| `app_version` | `{version_number, release_notes}` — the **source app's** published version, or `null` if it was never published. Not the bundle format's version; see §6 |
| `export_options` | `include_attachments` and `include_kb_embeddings` — the two choices an app export has left |
| `counts` | `tables` (how many the app **references**), `attachments`, `attachment_bytes`, `knowledge_bases`, `kb_documents`, `kb_chunks`. **No `records` key** — an app bundle has carried none since 2.0. `kb_chunks` is counted whether or not the embeddings travel, so the export modal can price the option before it is ticked |
| `data_model` | The reference manifest: `{version_number, fingerprint, tables: [{_eid, _physical, name, fields: [{_eid, name}]}]}` — only the tables and fields this app's own artifacts actually use |
| `app` | name, description, icon, icon colour, `config`, `designer_canvas`, `db_schema` (the source org's, informational) |
| `forms[]` | with `form_fields[]` |
| `reports[]` | including `published_config` |
| `dashboards[]` (pages) | including `published_layout` and `published_custom_content` |
| `sections[]` | including `published_content` |
| `views[]` | the raw `sql_query` |
| `workflows[]` | with `steps[]` and `triggers[]`. Trigger `is_active` is preserved; the workflow itself is imported inactive and gates all firing |
| `lookups[]` | including SQL-backed lookups |
| `data_grids[]`, `tools[]`, `mcp_servers[]` | |
| `agents[]` | with their `tools[]`, `mcp_servers[]` and `knowledge_bases[]` links. An **empty** `knowledge_bases` list is meaningful and round-trips as empty: zero links means "search every KB in the app", so inventing one would silently narrow what an imported agent can read |
| `knowledge_bases[]` | each KB's name, description, `purpose` and embedding/chunking config, plus `documents[]` metadata (`title`, `source_type`, `source_filename`, `mime_type`, `chunking`, `char_count`, `chunk_count`, `_source_attachment_eid`). The document **text** and the **vectors** are not here — see §3.1 |
| `rules[]` | `predicate_sql`, `formula_sql`, and `bindings[]` |
| `roles[]` | **including the built-ins**, each with `permission_grants[]`, `field_permissions[]`, `row_security_filters[]` |
| `attachments[]` | **only files with no `table_id`** — uploads never linked into a record cell. A file in a cell travels with the data model instead; listing it here too would import it twice under two ids, with only one reachable |

`_physical` is kept on each referenced table because stored SQL (`View.sql_query`,
`Lookup.sql_query`, `Rule.predicate_sql`, `Rule.formula_sql`) names the source's physical tables
literally. Binding builds the same `phys_map` the old creation code did, and that SQL is re-pointed
at the target's tables exactly as before.

### Binding, and the one hard refusal

Each `data_model.tables[]` entry is resolved **by name**, case-insensitively, against the target
org; each field by name within its table. A name is the only thing stable across installs — ids are
regenerated by every import and physical names are deduped per schema.

Every unresolved table and field is collected and reported in **one** error, not the first one
found: an admin missing four tables should learn that once, not import four times.

```
409 DATA_MODEL_MISMATCH
This app cannot be imported here: it needs Work Orders and Assets, which are not in
this organisation. This organisation's data model is at version 5; the app was
exported against version 7. Import the matching data model bundle first, then
import the app.
```

A version or fingerprint **difference** with everything still bindable is a warning
(`data_model_differs`), not a refusal. The app needs the tables it names, not an org identical to
the one it left; refusing over a whole-org fingerprint would block an import because of an unrelated
sibling table nobody in this app has heard of.

### Knowledge bases

A knowledge base is app-scoped (`knowledge_bases.app_id`), so it travels inside the **app** bundle —
KBs, their documents, their text, and the agent allow-lists that point at them.

**Text always travels; vectors are opt-in** (`include_kb_embeddings`, off by default). A 1536-float
vector is ~20 KB as text, so a ten-thousand-chunk corpus adds ~200 MB to the file. The text is what
a reindex rebuilds from, so a bundle carrying it can always be made searchable on the other side —
the flag only decides who pays for the embedding.

Vectors are read as `embedding::text` and written back through `CAST(CAST(:emb AS text) AS vector)`,
so no float is ever re-parsed on the way. They are reused verbatim **only** when the target KB's
`embedding_model` and `embedding_dim` match the bundle's; otherwise the document lands `pending`
with its text and an issue says so. **An import never calls an embedding API** — it cannot commit a
bill, or half of one, on the way through.

**Converge, never drop.** A KB is matched by name (case-insensitively) within the target app and
added to; a `purpose='templates'` bank matches on purpose instead, so a renamed template bank still
converges (migration 172 allows only one per app). A converged KB keeps the **target's** embedding
config — repointing an existing KB's model would invalidate every vector already in it. A document
whose title is already in the KB is **left exactly as it is** and named in the import report:
overwriting would destroy the target's own edits and its paid-for embeddings. Knowledge bases are
deliberately absent from the update-mode wipe (§5), so a re-sync never deletes a document or a
vector.

### Document templates and `pikeblob:` references

A document template is a `kb_document` in the `purpose='templates'` bank, and a workflow's
`generate_document` step points at its file with a `pikeblob:{attachment_id}` reference. **Template
files always travel**, whether or not "Include attachments" is ticked — otherwise the imported
workflow arrives with a step pointing at nothing.

Every `pikeblob:` reference anywhere in a bundle's JSON is re-pointed at the target's new attachment
id on import. One that cannot be mapped — the usual cause is an export taken without attachments —
is **left verbatim and reported** (`blob_ref_unmapped`), not blanked: a step whose template silently
became `null` fails at run time saying nothing, whereas a stale id plus a named issue tells the
admin exactly what to re-point.

**Limitation.** A `template_ref` built from `{{tokens}}` is resolved at run time from record data,
so there is no id to remap statically. Those steps are not reported either, because nothing in the
bundle says which template they will choose.

---

## 4. What is deliberately NOT exported

Nothing below is a gap to be filled later — each is excluded for a reason.

**Secrets.** `app_integrations` and `workflow_secrets` hold credentials. They never enter a bundle,
and a sync never touches the target's copies. An imported app's integrations must be reconfigured in
the destination org before workflows that use them will run.

**People and history.** `app_memberships`, `app_invites`, the `app_versions` *history*
(the current version **number** does travel — see §6), `agent_chat_messages`, `ai_chat_history`,
`ai_build_logs`, `ai_checkpoints`, notifications, record comments and the audit log. Users are
org-scoped; carrying memberships across would grant access to people who do not exist in the
destination org.

**Runtime bindings.** Runtimes are org-scoped, so `runtime_id` is stripped from workflow
`flow_graph` / `action_config` and from dashboard layouts. **Imported workflows will not run until
they are re-bound to a runtime in the destination org.** This is the one exclusion that routinely
surprises people.

**Physical table names.** The target allocates its own, in its own org schema, and every raw SQL
string in a bundle is re-pointed at them. A `schema.table` token the import cannot resolve is
reported as a warning rather than silently left pointing at the source.

---

## 5. What an app import does to the target

### Create mode — "Import as a new app"

Every app artifact in the bundle is INSERTED into a brand-new app, bound to the org's existing
tables. **No table or column is created, renamed or dropped.** The new app gets the three built-in
roles seeded as normal, with the bundle's customisations applied on top, and its Roles lookup
rebuilt.

### Update mode — "Update the existing app"

**Destructive to the app's derived metadata, and only to that.** All of it is wiped and recreated
from the bundle, unconditionally — anything the target has that the bundle does not is gone: forms
and form fields, reports, pages, sections, views, workflows and steps, lookups, data grids, tools,
MCP servers, non-system agents, rules and rule bindings, saved views.

Roles: built-in role **rows keep their ids** (memberships point at them) and have their grants,
field permissions and row filters wiped and re-applied from the bundle. Custom roles are upserted by
name. The Roles lookup is rebuilt afterwards.

PRESERVED by an update: **tables, columns and records — the data model is never touched by an app
import** — app memberships, the existing app version history, built-in role identity, **existing
knowledge base documents and their embeddings** (converged, never wiped — §3), integration
credentials, workflow secrets, and existing attachments. (A versioned bundle
*adds* a version on top of that history — §6.)

This is the change most worth knowing if you used the old behaviour: a sync used to reconcile the
schema and could drop a column with every value in it. It no longer can.

### Record mode on an app import

`record_mode` is only meaningful for a 1.x bundle, which still carries rows. A 2.0 bundle carries
none, so **`replace` is refused on arrival** rather than read as "empty every table" — and
`import/plan` reports `records.blocked` so the modal can grey it out first.

### Both modes

Attachments listed in the bundle are always INSERTED as new rows with new ids and new blob keys. An
import never deletes an attachment from the target.

---

## 6. Versions travel with the bundle

Both an app and a data model carry a version number, for the same reason: a number only identifies
a *build* if it means the same thing wherever that build ends up. If each install counted from its
own counter, "Inspections v4" would name a different thing in staging than in production.

### App versions

An export carries the source app's current version in `app_version`, and an import makes the target
land on **that same number**:

| | What the import does |
| --- | --- |
| **Create mode** | The new app is published at the bundle's version. A v4 bundle into a fresh org gives you v4 there, not v1, and the app's status is `published` rather than `draft` |
| **Update mode**, target below the bundle | The sync runs, then the target is published at the bundle's version. Earlier versions stay in its history; gaps are expected |
| **Update mode**, target at or above the bundle | **Refused** — `409 APP_VERSION_CONFLICT`, before anything is written |

The refusal is `>=`, not `>`, and that is the point: re-running v4 over a target already at v4 would
produce a second, different thing calling itself v4.

The comparison is against the target's **highest** version. Reverting does not roll the number
back — it publishes a new version carrying the old snapshot — so an app reverted to v1 is on v4 and
a v3 bundle is still refused.

### Data model versions — a number **and** a fingerprint

One version number for the whole org's model, advanced only by an explicit **Publish data model**.
Deliberately not automatic on every schema edit: a number that moved on its own every time someone
added a column would say nothing.

The number alone is not enough, which is why every model carries a **fingerprint** too — a SHA-256
over the canonical shape of the model: table names, their non-system fields (name, type, required,
unique, formula, related-table *name*), and relationships by table name, type and FK column.
Lowercased and sorted. It deliberately **excludes** ids, physical names, canvas coordinates,
timestamps and free text — every one of those is regenerated or cosmetic per install, and including
any would make two identical models fingerprint differently.

`GET /orgs/{org_id}/data-model` reports both:

| Field | Meaning |
| --- | --- |
| `version_number`, `published_at`, `release_notes` | the latest published version, or `null` |
| `published_fingerprint` | what the model looked like when that version was minted |
| `current_fingerprint` | what it looks like now |
| `drifted` | the two have parted company |

`drifted` is the whole reason for carrying both. An org can sit at v7 and no longer *be* v7 — one
hand-added column does it — and from then on every comparison against another install is a lie.

On import:

| | What happens |
| --- | --- |
| Target below the bundle's version, or unversioned | Converge, then stamp the target at the bundle's number **with the bundle's fingerprint** |
| Target at or above the bundle's version | **Refused** — `409 DATA_MODEL_VERSION_CONFLICT`, before anything is written |
| Bundle carries no version (1.x, or an unpublished source) | Converge, stamp nothing. Nothing is enforced |

The stamp is applied **after** everything is written, because the version's snapshot is taken from
the live model — stamping first would record the state the import was about to change.

If the fingerprint the target ends up with differs from the source's, the import still succeeds and
says so (`fingerprint_mismatch`). Converging onto an org that already had extra tables of its own
legitimately produces this: same number, more content. The user needs to know the number on this org
no longer proves equality with the source.

**Two installs are the same model when the number and the fingerprint both match, and neither is
`drifted`.** That is the comparison this whole mechanism exists to make answerable.

---

## 7. 1.0 / 1.1 bundles still import

A bundle exported before the split carries the whole source org's schema and rows inside the app
file. It is **split on read**: `tables`, `relationships`, `attachments` and any `records/*.jsonl` are
lifted out and handed to the model importer in converge mode, the 2.0 `data_model` manifest is
synthesised from those same tables, and the rest continues down the 2.0 path. One table-creation
implementation, not two.

Converge, not copy, deliberately: a 1.x bundle carries the whole source org, so importing two apps
from the same org — the normal way to move an org before this change — used to build the model
twice. Converging means the second matches what the first created.

The absorbed model lands **unversioned**. A 1.x bundle predates data model versions, so there is no
number on it, and inventing one would put a version on the target that means nothing anywhere else.

---

## 8. Preview and reporting

**Before.** Both importers plan from the **manifest alone** — which the browser already has out of
the head of the zip — so previewing a multi-gigabyte bundle costs one small JSON POST.

`POST /orgs/{org_id}/apps/import/plan` returns, among the create/update diff:

```
data_model:      {legacy_bundle, required[], bundle_version, target_version,
                  fingerprint_matches, missing_tables[], missing_fields[], blocked}
records:         {mode, blocked}
knowledge_bases: {count, documents, chunks, embeddings_included, templates}
```

`blocked` means the import will be refused; the modal lists `missing_tables` and points at the data
model import instead of letting an admin confirm something that is going to 409 on arrival.
`fingerprint_matches` is **three-valued**: `null` means the bundle carried no fingerprint to
compare, which is not the same as "compared and differs".

`knowledge_bases.embeddings_included` is the one the modal has to show. Without the vectors every
imported document lands `pending` and needs a reindex, which is a bill rather than a wait — and the
only moment worth learning that is before the import, while going back for an export with
embeddings is still free.

`POST /orgs/{org_id}/data-model/import/plan` returns:

```
kind, version: {bundle, target, blocked},
fingerprint:   {bundle, target, target_drifted},
tables:        {create[], match[]},
columns:       {add[], retype_refused[]},  columns_extra[],
relationships: {add},  records: {tables, estimate},  drops: []
```

`drops` is always empty and is in the response on purpose — "nothing is dropped" is a promise worth stating in
the shape of the data, not only in prose. The planner matches by the same case-insensitive name rule
the import uses, so the preview cannot promise something the import then declines to do.

**After.** Every import response carries `issues[]` — `{severity, kind, entity, detail}` — for
anything it could not carry across. A `200` with issues means it landed but is incomplete. The
common kinds:

| Kind | Meaning |
| --- | --- |
| `data_model_differs` | Every table bound, but the target's model is not the one the app was exported against |
| `field_type_mismatch` | A field exists in both with different types; the column was left as it is |
| `fingerprint_mismatch` | The target now reports the bundle's version number but holds more than the bundle did |
| `column_not_created` | The `Field` exists but its physical column does not; values for it will not be stored. Always severity `error` |
| `view_sql_unresolved`, `lookup_sql_unresolved`, `rule_predicate_sql`, `rule_formula_sql` | A `schema.table` reference in stored SQL could not be re-pointed |
| `attachments_missing` | Record cells reference files the bundle does not carry |
| `attachments_unavailable`, `attachment_skipped` | No storage backend on the target, or an individual file failed to transfer |
| `blob_ref_unmapped` | A workflow names a file the bundle did not carry. The reference is left verbatim so it can be re-pointed, not blanked |
| `kb_reindex_required` | Documents arrived with their text but no usable embeddings; reindex the knowledge base to make them searchable. Nothing needs re-uploading |
| `kb_documents_skipped` | A document of that title was already in the target's knowledge base and was left as it is |
| `kb_document_empty` | Neither text nor embeddings were in the bundle, so the document is a placeholder; re-upload the source file |
| `roles_lookup_failed` | The Roles lookup could not be rebuilt; role-bound form fields will be empty |

App imports emit an audit event — `APP_IMPORTED` or `APP_SYNCED` — carrying the mode, the record
mode, the counts written and deleted, and the number of issues.

---

## 9. API

### Data model

| | |
| --- | --- |
| `GET /orgs/{org_id}/data-model` | Version, both fingerprints, `drifted`. Any org member |
| `POST /orgs/{org_id}/data-model/publish` | `{release_notes?}` → mints the next version. Org admin |
| `POST /orgs/{org_id}/data-model/export` | `{record_tables[], include_attachments?}` → streams the `.zip`. Org admin |
| `POST /orgs/{org_id}/data-model/import/plan` | `{manifest}` → the diff |
| `POST /orgs/{org_id}/data-model/import` | multipart `file` + `record_mode?`. Table:create in some app of the org, or the org's owner/admin |
| `POST /apps/{app_id}/data-model/import` | The same, app-scoped (kept for API callers) |

Publishing and exporting take an **org** role, not an app one: the model speaks for every app in
the org, so app-level access is not the right gate.

### Apps

| | |
| --- | --- |
| `GET /apps/{app_id}/export?include_attachments=&include_kb_embeddings=` | Streams the `.zip`. No `include_records` — there are none |
| `GET /apps/{app_id}/export/manifest` | Manifest only — counts, sizes and the data-model references, no files |
| `POST /orgs/{org_id}/apps/import/plan` | `{manifest, target_app_id?, record_mode?}` → the diff |
| `POST /orgs/{org_id}/apps/import` | multipart `file` + `app_name?` / `mode?` / `target_app_id?` / `record_mode?` |

### Promotion between environments

Governed Dev → QA → UAT → Prod moves reuse everything above — the app bundle, the model bundle with
opted-in reference rows (upserted), lineage matching and version stamping — with a request,
an approval in the target environment and an audit trail. Existing workflows keep their id, on/off
state and runtime on an update; new ones arrive off. See [promotions.md](promotions.md).

### Shared tables (copies of another org's table)

A read-only copy of a table another org shares is not part of the receiving org's data model: it is
left out of the fingerprint and of model export/promotion, and an import that names a table matching
it binds to the copy without touching its schema or rows. See [shared-tables.md](shared-tables.md).

### Tables (unchanged)

`POST /apps/{app_id}/tables/export` and `/tables/import` still copy a **selection** of tables
additively, deduping names — the Tables-page feature, not a migration path. The model routes above
converge instead, which is the difference between "give me a copy of these" and "make this org match
that one".
