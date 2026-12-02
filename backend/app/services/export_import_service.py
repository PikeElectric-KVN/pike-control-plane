import json
import re
import uuid
from datetime import datetime, timezone

from sqlalchemy import delete, func, or_, text, select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.audit.emitter import emit_event
from app.audit.events import EventCategory
from app.core.errors import NotFoundError, PikeException
from app.core.logger import get_logger
from app.services.storage.refs import is_blob_ref, make_blob_ref, parse_blob_ref

logger = get_logger(__name__)


# "1.0" is the flat JSON bundle; "1.1" adds published surfaces, `_physical`
# table names and the zip container. Both import through the same code path —
# the extra keys are read with `.get()`, so a 1.0 bundle simply has none.
# Newer 1.1 bundles also carry `workflows[].triggers[]` (the workflow_triggers
# rows record dispatch actually reads); older 1.1 bundles without the key
# import with zero trigger rows.
#
# "2.0" is the first version that does NOT carry the data model. Tables stopped
# belonging to apps, so an app bundle that shipped the whole org's schema was
# claiming something that was not its to ship: two apps in an org produced two
# bundles each asserting the same tables, and no app fix could go out without
# re-shipping forty tables and their rows behind it. A 2.0 bundle instead names
# the tables and fields its artifacts reference and BINDS them in the target —
# see `_bind_data_model`. The schema itself travels separately, versioned, via
# `TableTransferService.export_model`.
#
# The jump to a major number is the honest signal: a 2.0 bundle is not importable
# by older code, because older code would find no tables in it and silently
# produce an app bound to nothing. 1.x files still import — `_split_legacy_bundle`
# lifts their model half out and feeds it to the model importer first.
_SUPPORTED_BUNDLE_VERSIONS = frozenset({"1.0", "1.1", "2.0"})
_LEGACY_BUNDLE_VERSIONS = frozenset({"1.0", "1.1"})
CURRENT_BUNDLE_VERSION = "2.0"

_IMPORTED_SUFFIX_RE = re.compile(r"\s*\(imported\)\s*$", re.IGNORECASE)


def _bundle_version_number(bundle: dict) -> int | None:
    """The published version the source app was sitting on when it was exported.

    `None` means the bundle cannot say — either it predates this key (every
    v1.0 bundle, and every v1.1 one written before versions travelled) or the
    source app was never published and genuinely has no version. Both read the
    same here on purpose: the version gate only has an opinion when the bundle
    states a number, so old files keep importing exactly as they did.
    """
    app_version = bundle.get("app_version")
    if not isinstance(app_version, dict):
        return None
    number = app_version.get("version_number")
    # Guard the type as well as the value: this comes off an uploaded file.
    return number if isinstance(number, int) and not isinstance(number, bool) and number > 0 else None


def _strip_imported_suffix(name: str) -> str:
    """Remove trailing ``(imported)`` markers (case-insensitive, repeated)
    so re-importing an already-imported app doesn't accumulate them and
    blow past Postgres's 63-char identifier limit on the schema slug."""
    s = (name or "").strip()
    while True:
        new = _IMPORTED_SUFFIX_RE.sub("", s).strip()
        if new == s:
            return s
        s = new

from app.models.app import App
from app.models.app_version import AppVersion
from app.models.attachment import Attachment
from app.models.field import Field
from app.models.form import Form, FormField
from app.models.lookup import Lookup
from app.models.org import Org
from app.models.report import Report, Dashboard, Section
from app.models.role import Role, PermissionGrant, FieldPermission, RowSecurityFilter
from app.models.saved_view import TableSavedView
from app.models.table import Table
from app.models.view import View
from app.models.workflow import Workflow, WorkflowStep, WorkflowTrigger
from app.models.data_grid import DataGrid
from app.models.relationship import TableRelationship
from app.models.tool import Tool
from app.models.mcp_server import McpServer
from app.models.agent import Agent
from app.models.agent_tool import AgentTool
from app.models.agent_mcp_server import AgentMcpServer
from app.models.rule import Rule, RuleBinding
from app.models.knowledge_base import KnowledgeBase
from app.models.kb_document import KbDocument
from app.models.agent_knowledge_base import AgentKnowledgeBase
from app.repositories.role_repo import RoleRepository
from app.repositories.membership_repo import AppMembershipRepository
from app.repositories.version_repo import AppVersionRepository
from app.services.data_model_service import DataModelService
from app.services.lookup_service import LookupService
from app.services.org_service import OrgService
from app.services.provisioning_service import ProvisioningService
from app.services.publishing_service import PublishingService


def _new_id() -> str:
    return str(uuid.uuid4())


def _and_list(names: list[str], limit: int = 12) -> str:
    """`a`, `a and b`, `a, b and c` — truncated, because an error naming ninety
    tables is one nobody reads."""
    shown = [f"'{n}'" for n in names[:limit]]
    rest = len(names) - len(shown)
    if rest > 0:
        shown.append(f"{rest} more")
    if len(shown) == 1:
        return shown[0]
    return f"{', '.join(shown[:-1])} and {shown[-1]}"


def _kb_plan(manifest: dict) -> dict:
    """What the bundle's knowledge bases will cost the target.

    `embeddings_included` is the one the modal has to show: without it every
    imported document lands `pending` and needs a Reindex — which is a bill, not
    just a wait — and the only moment to find that out is before the import.
    """
    kbs = manifest.get("knowledge_bases") or []
    docs = [d for kb in kbs for d in kb.get("documents") or []]
    return {
        "count": len(kbs),
        "documents": len(docs),
        "chunks": sum(d.get("chunk_count") or 0 for d in docs),
        "embeddings_included": bool(
            (manifest.get("export_options") or {}).get("include_kb_embeddings")
        ),
        "templates": sum(1 for kb in kbs if kb.get("purpose") == "templates"),
    }


def _mentions(blob: str, f: Field) -> bool:
    """Whether the app's artifacts reference this field.

    Normally that means the field's id appears somewhere in the serialised
    bundle. A `lookup` field is the exception that has to be checked the other
    way round: it is a MODEL field whose `formula` holds the id of an APP
    lookup, so the app may own the only half of the pair that moves. Without
    this the field never reaches the manifest, never gets rebound, and the
    imported lookup sits unreferenced behind a field still pointing at the
    source install's id.
    """
    if f.id in blob:
        return True
    return f.field_type == "lookup" and bool(f.formula) and f.formula in blob


async def _remap_link_lookups(db, bundle: dict, eid_map: dict) -> None:
    """Repoint text-column lookup links (`link_config.lookup_id`, a SOURCE id)
    at the lookups the import just created — same as `formula` for lookup-typed
    fields. Links to lookups outside the bundle are left as-is."""
    import json as _json

    for td in (bundle.get("data_model") or {}).get("tables") or []:
        for fd in td.get("fields", []):
            cfg = fd.get("link_config")
            if not isinstance(cfg, dict) or not cfg.get("lookup_id"):
                continue
            new_fid = eid_map.get(fd["_eid"])
            new_lookup = eid_map.get(cfg["lookup_id"])
            if new_fid and new_lookup:
                await db.execute(
                    text("UPDATE fields SET link_config = CAST(:lc AS json) WHERE id = :id"),
                    {"lc": _json.dumps({**cfg, "lookup_id": new_lookup}), "id": new_fid},
                )


def _manifest_field(f: Field) -> dict:
    """One manifest field: name to bind by, plus the lookup pointer if it has
    one, which `_import_app_inner` rewrites once the new lookups exist."""
    out = {"_eid": f.id, "name": f.name}
    if f.field_type == "lookup" and f.formula:
        out["field_type"] = "lookup"
        out["formula"] = f.formula
    return out


def _remap_blob_ref(value: str, eid_map: dict) -> str:
    """Rewrite a `pikeblob:{id}` ref through `eid_map`, keeping the prefix.

    A bare id is remapped by `_remap_json`'s plain lookup; a blob ref is not,
    because the prefix makes the whole string miss. That gap is what left an
    imported workflow's `generate_document` step pointing at the SOURCE app's
    attachment — the .docx bytes travel (a template attachment has no
    `table_id`, so it is in the app bundle), but the ref naming them did not
    move with them.

    An unmapped ref is returned untouched rather than cleared: a template_ref
    silently blanked is a workflow that fails at run time saying nothing, while
    a stale id plus the issue `_report_unmapped_blob_refs` raises tells the user
    exactly which step to re-point.
    """
    old = parse_blob_ref(value)
    new = eid_map.get(old or "")
    if not new:
        return value
    # Keep any `?name=…&ct=…` display hint the frontend appended.
    hint = value.split("?", 1)[1] if "?" in value else ""
    return make_blob_ref(new) + (f"?{hint}" if hint else "")


def _collect_blob_refs(obj) -> set[str]:
    """Every attachment id named by a `pikeblob:` ref anywhere inside `obj`.

    Only STATIC refs are visible here. A `template_ref` assembled at run time
    from `{{tokens}}` resolves to an id this walker cannot see and no import can
    remap — see docs/export-import.md.
    """
    if isinstance(obj, str):
        ref = parse_blob_ref(obj) if is_blob_ref(obj) else None
        return {ref} if ref else set()
    if isinstance(obj, list):
        return set().union(*(_collect_blob_refs(i) for i in obj)) if obj else set()
    if isinstance(obj, dict):
        return set().union(*(_collect_blob_refs(v) for v in obj.values())) if obj else set()
    return set()


def _export_grid_attachments(attachments, rels_by_id: dict) -> list | None:
    """A form's related grids, each with the relationship described by its
    tables and FK column (`_rel`) so import can find it in another org."""
    if not attachments:
        return None
    out = []
    for a in attachments:
        if not isinstance(a, dict):
            continue
        entry = dict(a)
        rel = rels_by_id.get(a.get("relationship_id"))
        if rel is not None:
            entry["_rel"] = {
                "_from_table_eid": rel.from_table_id,
                "_to_table_eid": rel.to_table_id,
                "fk_column_name": rel.fk_column_name,
            }
        out.append(entry)
    return out


def _remap_json(obj, eid_map: dict) -> any:
    """Recursively remap all old UUIDs inside any JSON structure."""
    if isinstance(obj, str):
        if is_blob_ref(obj):
            return _remap_blob_ref(obj, eid_map)
        return eid_map.get(obj, obj)
    if isinstance(obj, list):
        return [_remap_json(i, eid_map) for i in obj]
    if isinstance(obj, dict):
        return {k: _remap_json(v, eid_map) for k, v in obj.items()}
    return obj


_UUID_ANYWHERE_RE = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)


def _remap_ids_in_text(s: str, eid_map: dict) -> str:
    """Rewrite mapped ids embedded ANYWHERE inside a string.

    `_remap_json` only remaps exact whole-string values, so a source-app id
    inside AI-generated code (e.g. `Pike.navigate('<uuid>')` in a page's js)
    survives it and keeps pointing at the source app's row after import."""
    return _UUID_ANYWHERE_RE.sub(lambda m: eid_map.get(m.group(0), m.group(0)), s)


def _remap_custom_content(content, eid_map: dict):
    """Remap ids inside a custom page's / section's {html, css, js, ...} content.

    Whole-value `_remap_json` pass first, then substring-remap the code string
    fields only — `chat_history`/`ai_prompt` are conversational text and keep
    the original ids as an honest record of what the user asked for."""
    remapped = _remap_json(content, eid_map)
    if isinstance(remapped, dict):
        for key in ("html", "css", "js"):
            val = remapped.get(key)
            if isinstance(val, str):
                remapped[key] = _remap_ids_in_text(val, eid_map)
    return remapped


_QUALIFIED_TABLE_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\.([A-Za-z_][A-Za-z0-9_]*)\b")


def _remap_physical_names(sql: str | None, phys_map: dict[str, str]) -> str | None:
    """Repoint `schema.table` references in a stored SQL string at the tables
    this import actually created.

    `View.sql_query`, `Lookup.sql_query` and a Rule's `predicate_sql` /
    `formula_sql` are written against physical tables — `org_acme_a1b2.orders`.
    Copied verbatim into another org they name a schema the target cannot see;
    copied into the SAME org they may still be wrong, because
    `unique_table_name` renames a colliding base (`orders` → `orders_2`).
    Either way the view/lookup/rule returns nothing and says nothing.

    Replacement is longest-key-first so `org_a.orders_2` is never eaten by a
    prefix match on `org_a.orders`, and bare (search_path-relative) base names
    are handled in a second pass for SQL written without a schema qualifier.
    """
    if not sql or not phys_map:
        return sql
    out = sql
    for old in sorted(phys_map, key=len, reverse=True):
        new = phys_map[old]
        if old == new:
            continue
        out = re.sub(rf"\b{re.escape(old)}\b", new, out)
    # Unqualified references: only rewrite when the base name actually changed,
    # and qualify it so the result doesn't depend on the reader's search_path.
    bare_map = {
        old.split(".")[-1]: new
        for old, new in phys_map.items()
        if old.split(".")[-1] != new.split(".")[-1]
    }
    for old_base in sorted(bare_map, key=len, reverse=True):
        out = re.sub(
            rf"(?<![\w.]){re.escape(old_base)}\b(?!\s*\.)", bare_map[old_base], out
        )
    return out


def _unresolved_schema_refs(sql: str | None, known: set[str]) -> set[str]:
    """`schema.table` tokens left in `sql` that this import did not create.

    Anything here points somewhere the target app cannot reach — another org's
    schema, or a table that wasn't in the bundle. Reported as an import issue
    rather than left for the user to discover when a report comes back empty.
    """
    if not sql:
        return set()
    return {
        f"{m.group(1)}.{m.group(2)}"
        for m in _QUALIFIED_TABLE_RE.finditer(sql)
        if m.group(1).startswith(("org_", "app_")) and f"{m.group(1)}.{m.group(2)}" not in known
    }


def _strip_runtime_ids(obj):
    """Recursively drop any `runtime_id` key from a JSON structure.

    Runtimes are org-scoped and not part of an app bundle, so a `runtime_id`
    baked into a workflow Tool/Agent node's `action_config` or an agent page
    widget's config would dangle when imported into a different org. Stripping
    it resets those to Auto (run in-process); the importer rebinds a runtime in
    the UI if they want one.
    """
    if isinstance(obj, list):
        return [_strip_runtime_ids(i) for i in obj]
    if isinstance(obj, dict):
        return {k: _strip_runtime_ids(v) for k, v in obj.items() if k != "runtime_id"}
    return obj


def _graph_with_runtimes(graph, by_label: dict[str, str]):
    """Set `actionConfig.runtime_id` on builder nodes, matched by label — the
    builder reads node settings from `flow_graph`, so a preserved runtime has to
    be there as well as on the step."""
    if not isinstance(graph, dict) or not by_label:
        return graph
    nodes = []
    for node in graph.get("nodes") or []:
        data = dict((node or {}).get("data") or {})
        rid = by_label.get(str(data.get("label") or "").strip().lower())
        if rid:
            data["actionConfig"] = {**(data.get("actionConfig") or {}), "runtime_id": rid}
            node = {**node, "data": data}
        nodes.append(node)
    return {**graph, "nodes": nodes}


def _portable_runtimes(obj, names: dict[str, str]):
    """Replace each `runtime_id` with the runtime's NAME (`runtime_name`).

    Runtime ids are per environment, so an id would dangle anywhere else. A
    name survives: the importer binds it to the runtime with the same name in
    the target org (`ExportImportService._bind_runtimes`). An id with no known
    runtime is dropped, which is Auto."""
    if isinstance(obj, list):
        return [_portable_runtimes(i, names) for i in obj]
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k == "runtime_id":
                if v and names.get(str(v)):
                    out["runtime_name"] = names[str(v)]
                continue
            out[k] = _portable_runtimes(v, names)
        return out
    return obj


class ExportImportService:
    def __init__(self, db: AsyncSession):
        self.db = db
        # Everything an import could not carry across, collected as it happens
        # and returned to the caller. The import still succeeds — a missing
        # column or an unresolvable SQL reference is not worth discarding the
        # other 99% of the app over — but it must not succeed *silently*, which
        # is the whole failure mode this list exists to close.
        self.issues: list[dict] = []
        # Promotion: a KB document already in the target under the same title is
        # UPDATED when its text changed (the source environment is the source of
        # truth there). A plain import leaves it alone — see `_import_kb_documents`.
        self.kb_update_changed = False
        # Runtime name -> id in the TARGET org, and names that had no match.
        self._rt_ids: dict[str, str] = {}
        self._rt_unmatched: set[str] = set()
        self.kb_report: dict[str, int] = {"added": 0, "updated": 0, "unchanged": 0, "pending": 0}
        # Physical objects this import created, in creation order. On failure
        # they are dropped in reverse: the `*_safe` DDL helpers commit on their
        # own connections, so an ORM rollback leaves them behind, and the next
        # import's `CREATE TABLE IF NOT EXISTS` would silently adopt the
        # orphan along with its stale columns and rows.
        self._created_physical: list[tuple[str, str]] = []

    async def _import_attachments(
        self, app_id: str, bundle: dict, eid_map: dict, record_db: AsyncSession,
    ) -> dict[str, str]:
        """Copy the bundle's files into the TARGET app's storage.

        One line, because the implementation now lives with the data model — an
        attachment is a file in a RECORD's cell, so it travels with the records
        rather than with the app that happened to upload it. `issues` is shared
        by reference so a file that could not be copied still surfaces in this
        import's report.
        """
        from app.services.table_transfer_service import TableTransferService as _TTS

        return await _TTS(self.db, issues=self.issues)._import_attachments(
            app_id, bundle, eid_map, record_db
        )

    async def _import_knowledge_bases(
        self, app: App, bundle: dict, eid_map: dict, record_db: AsyncSession,
    ) -> None:
        """Land the bundle's knowledge bases, converging on what is already here.

        Converge-and-never-drop, for the same reason the data model works that
        way: a KB's documents are the user's own content and its vectors cost
        real money to produce, so neither an import nor a re-sync may delete
        them. Knowledge bases are deliberately absent from `_wipe_derived` —
        everything that function clears is rebuildable from the bundle, and
        these are not.

        A document whose title is already in the target KB is LEFT ALONE and
        reported. Overwriting would silently discard whatever the target had
        edited or re-embedded; skipping costs the user one deletion if they did
        want the bundle's copy, and the import report names every one.

        Nothing here calls the embedding API. A document whose vectors cannot
        be taken verbatim lands `pending` with its text intact, so it is one
        Reindex away from searchable — rather than an import that silently
        spends money, takes minutes, and commits halfway through if a single
        embedding call fails.
        """
        kb_entries = bundle.get("knowledge_bases") or []
        if not kb_entries:
            return

        text_loader = bundle.get("_kb_text_loader")
        chunks_loader = bundle.get("_kb_chunks_loader")

        existing = (await self.db.execute(
            select(KnowledgeBase).where(KnowledgeBase.app_id == app.id)
        )).scalars().all()
        by_name = {k.name.strip().lower(): k for k in existing}
        # Deterministic even in the one case the partial unique index from
        # migration 172 cannot rule out: an app that held two template banks
        # before that index existed.
        templates = sorted(
            (k for k in existing if k.purpose == "templates"), key=lambda k: k.id,
        )

        for kb_data in kb_entries:
            is_templates = kb_data.get("purpose") == "templates"
            # The template bank matches on PURPOSE, not name: there can only be
            # one per app, so a renamed bank in the target is still the bank
            # this bundle's `generate_document` steps mean.
            kb = (templates[0] if templates else None) if is_templates \
                else by_name.get((kb_data.get("name") or "").strip().lower())

            if kb is None:
                kb = KnowledgeBase(
                    id=_new_id(),
                    app_id=app.id,
                    org_id=app.org_id,
                    name=kb_data.get("name") or "Knowledge Base",
                    description=kb_data.get("description"),
                    purpose=kb_data.get("purpose"),
                    embedding_provider=kb_data.get("embedding_provider") or "azure_openai",
                    embedding_model=kb_data.get("embedding_model") or "text-embedding-3-small",
                    embedding_dim=kb_data.get("embedding_dim") or 1536,
                    chunk_size=kb_data.get("chunk_size") or 2000,
                    chunk_overlap=kb_data.get("chunk_overlap") or 200,
                )
                self.db.add(kb)
                by_name[kb.name.strip().lower()] = kb
                if is_templates:
                    templates.append(kb)
            # A converged KB keeps the TARGET's embedding settings. Repointing
            # an existing KB at the bundle's model would strand every vector
            # already in it: the column stays, the dimensions may not match,
            # and searches silently return nonsense.
            eid_map[kb_data["_eid"]] = kb.id
            await self.db.flush()

            await self._import_kb_documents(
                app, kb, kb_data, eid_map, record_db, text_loader, chunks_loader,
            )

    async def _import_kb_documents(
        self, app: App, kb: KnowledgeBase, kb_data: dict, eid_map: dict,
        record_db: AsyncSession, text_loader, chunks_loader,
    ) -> None:
        """One KB's documents and, where they can be taken as they are, chunks."""
        docs = kb_data.get("documents") or []
        if not docs:
            return

        existing_docs = {
            (d.title or "").strip().lower(): d
            for d in (await record_db.execute(
                select(KbDocument).where(KbDocument.knowledge_base_id == kb.id)
            )).scalars().all()
        }

        skipped, needs_reindex, updated = [], [], []
        for d_data in docs:
            title = d_data.get("title") or "Untitled"
            raw_text = None
            chunks: list = []
            current = existing_docs.get(title.strip().lower())
            if current is not None:
                if not self.kb_update_changed:
                    skipped.append(title)
                    continue
                raw_text = text_loader(d_data["_eid"]) if text_loader else None
                if raw_text is None or raw_text == (current.raw_text or ""):
                    self.kb_report["unchanged"] += 1
                    eid_map[d_data["_eid"]] = current.id
                    continue
            if raw_text is None:
                raw_text = text_loader(d_data["_eid"]) if text_loader else None
            chunks = chunks_loader(d_data["_eid"]) if chunks_loader else []
            # Verbatim vectors are only safe when the target KB embeds the same
            # way. Model name and dimension are the only signals a bundle can
            # carry; mixing two models' vectors in one index makes every
            # similarity score meaningless without erroring anywhere.
            reusable = bool(chunks) and (
                kb_data.get("embedding_model") == kb.embedding_model
                and (kb_data.get("embedding_dim") or 0) == kb.embedding_dim
            )

            if current is not None:
                # Promotion: the source changed this document. Replace its text
                # and chunks in place (same row, so links to it hold); never
                # delete a document the source no longer has.
                await record_db.execute(
                    text("DELETE FROM kb_chunks WHERE document_id = :d"), {"d": current.id},
                )
                current.raw_text = raw_text
                current.char_count = len(raw_text) if raw_text else 0
                current.status = "ready" if reusable else "pending"
                current.chunk_count = len(chunks) if reusable else 0
                current.chunking = d_data.get("chunking") or current.chunking
                await record_db.flush()
                eid_map[d_data["_eid"]] = current.id
                if reusable:
                    await self._insert_kb_chunks(record_db, kb, current, chunks)
                else:
                    needs_reindex.append(title)
                    self.kb_report["pending"] += 1
                updated.append(title)
                self.kb_report["updated"] += 1
                continue

            doc = KbDocument(
                id=_new_id(),
                knowledge_base_id=kb.id,
                app_id=app.id,
                title=title[:512],
                source_type=d_data.get("source_type") or "text",
                source_filename=d_data.get("source_filename"),
                mime_type=d_data.get("mime_type"),
                raw_text=raw_text,
                status="ready" if reusable else "pending",
                char_count=len(raw_text) if raw_text else (d_data.get("char_count") or 0),
                chunk_count=len(chunks) if reusable else 0,
                chunking=d_data.get("chunking") or "auto",
                # Remapped by `_import_attachments`, whose map is merged into
                # `eid_map` before this runs. A template whose .docx did not
                # travel keeps a NULL here rather than the source app's id.
                source_attachment_id=eid_map.get(
                    d_data.get("_source_attachment_eid") or ""
                ),
            )
            record_db.add(doc)
            await record_db.flush()
            eid_map[d_data["_eid"]] = doc.id

            self.kb_report["added"] += 1
            if reusable:
                await self._insert_kb_chunks(record_db, kb, doc, chunks)
            elif raw_text:
                needs_reindex.append(title)
                self.kb_report["pending"] += 1
            else:
                # No vectors AND no text: there is nothing to rebuild from. The
                # row is kept so the document is visible and re-uploadable
                # rather than vanishing from the KB without comment.
                self._issue(
                    "kb_document_empty", f"{kb.name}/{title}",
                    "Neither this document's text nor its embeddings were in the "
                    "bundle, so it imported as an empty placeholder. Upload the "
                    "source file again to restore it.",
                )

        if updated:
            self._issue(
                "kb_documents_updated", kb.name,
                f"{len(updated)} document(s) changed at the source and were updated here: "
                f"{_and_list(updated)}.",
                severity="info",
            )
        if skipped:
            self._issue(
                "kb_documents_skipped", kb.name,
                f"{len(skipped)} document(s) were already in this knowledge base "
                f"under the same title and were left as they are: "
                f"{_and_list(skipped)}. Delete the existing copy and re-import if "
                "the bundle's version is the one you want.",
            )
        if needs_reindex:
            self._issue(
                "kb_reindex_required", kb.name,
                f"{len(needs_reindex)} document(s) arrived with their text but no "
                "usable embeddings, so they are not searchable yet: "
                f"{_and_list(needs_reindex)}. Reindex the knowledge base to embed "
                "them — nothing needs re-uploading.",
            )

    async def _insert_kb_chunks(
        self, record_db: AsyncSession, kb: KnowledgeBase, doc: KbDocument,
        chunks: list[dict],
    ) -> None:
        """Write one document's chunks with their vectors exactly as exported.

        The vector goes in as the pgvector text literal the export read out of
        `embedding::text`, so no float is ever re-parsed and re-rounded on the
        way through.

        The cast is doubled — `CAST(CAST(:emb AS text) AS vector)` — and that is
        not redundant. With a single cast asyncpg infers the parameter's type as
        `vector`, hands it to the registered pgvector codec, and the codec
        rejects the string because it wants a list of floats. Casting through
        `text` first pins the inferred type to the one being sent.

        The timestamps come from SQL rather than Python because `TimestampMixin`
        maps them to a naive `DateTime`, which asyncpg will not accept an
        aware datetime for; `timezone('utc', now())` is the naive-UTC value the
        ORM default would have written.
        """
        await record_db.execute(
            text(
                "INSERT INTO kb_chunks (id, document_id, knowledge_base_id, app_id, "
                "chunk_index, content, token_count, embedding, metadata_json, "
                "embed_text, created_at, updated_at) "
                "VALUES (:id, :doc, :kb, :app, :idx, :content, :tok, "
                "CAST(CAST(:emb AS text) AS vector), CAST(:meta AS JSON), "
                ":embed_text, timezone('utc', now()), timezone('utc', now()))"
            ),
            [
                {
                    "id": _new_id(), "doc": doc.id, "kb": kb.id, "app": doc.app_id,
                    "idx": c.get("chunk_index", i), "content": c.get("content") or "",
                    "tok": c.get("token_count"), "emb": c.get("embedding"),
                    "meta": json.dumps(c.get("metadata_json") or {}),
                    "embed_text": c.get("embed_text"),
                }
                for i, c in enumerate(chunks)
            ],
        )

    def _report_unmapped_blob_refs(self, bundle: dict, att_map: dict) -> None:
        """Name every workflow whose file refs this import could not repoint.

        Run before the workflows are built, against the BUNDLE, so the report
        describes what the user exported rather than what survived. The usual
        cause is an export taken without "Include attachments": the
        `generate_document` steps arrive intact but their templates did not come
        with them, and nothing else in the import report would say so.
        """
        for wf in bundle.get("workflows", []):
            configs = [wf.get("flow_graph")] + [
                s.get("action_config") for s in wf.get("steps", [])
            ]
            missing = {
                ref for cfg in configs for ref in _collect_blob_refs(cfg)
                if ref not in att_map
            }
            if not missing:
                continue
            self._issue(
                "blob_ref_unmapped", f"workflow:{wf.get('name')}",
                f"{len(missing)} file reference(s) could not be repointed at this "
                "app's own files, so the steps using them still name the source "
                "app's. Re-export with attachments included, or set the file on "
                "each step by hand.",
            )

    async def _load_runtime_ids(self, org_id: str) -> None:
        """Runtimes in the target org (and global ones), by lower-cased name —
        what bundle `runtime_name`s bind to. The org's own runtime wins a
        name clash with a global one."""
        from app.models.runtime import Runtime
        rows = (await self.db.execute(
            select(Runtime.id, Runtime.name, Runtime.org_id).where(
                (Runtime.org_id == org_id) | (Runtime.org_id.is_(None))
            )
        )).all()
        ids: dict[str, str] = {}
        for rid, name, rorg in sorted(rows, key=lambda r: r[2] is not None):
            ids[str(name or "").strip().lower()] = rid
        self._rt_ids = ids

    def _bind_runtime_name(self, name) -> str | None:
        if not name:
            return None
        rid = self._rt_ids.get(str(name).strip().lower())
        if rid is None:
            self._rt_unmatched.add(str(name))
        return rid

    def _bind_runtimes(self, obj):
        """The inverse of `_portable_runtimes`: `runtime_name` → this org's
        runtime of that name (`runtime_id`). Unmatched names run on Auto and are
        reported once. Any raw `runtime_id` (another environment's) is dropped."""
        if isinstance(obj, list):
            return [self._bind_runtimes(i) for i in obj]
        if isinstance(obj, dict):
            out = {}
            for k, v in obj.items():
                if k == "runtime_id":
                    continue
                if k == "runtime_name":
                    rid = self._bind_runtime_name(v)
                    if rid:
                        out["runtime_id"] = rid
                    continue
                out[k] = self._bind_runtimes(v)
            return out
        return obj

    def _report_unmatched_runtimes(self) -> None:
        if self._rt_unmatched:
            names = sorted(self._rt_unmatched)
            self._issue(
                "runtime_unmatched", ", ".join(names),
                "These runtimes are not set up in this organization, so the steps and triggers "
                f"that used them run on Auto: {', '.join(repr(n) for n in names)}. Create a "
                "runtime with the same name (Org → Runtimes) and re-import, or pick one on the step.",
            )
            self._rt_unmatched = set()

    def _issue(self, kind: str, entity: str, detail: str, severity: str = "warning") -> None:
        self.issues.append(
            {"severity": severity, "kind": kind, "entity": entity, "detail": detail}
        )
        logger.warning(
            "import_issue", kind=kind, entity=entity, detail=detail, severity=severity
        )

    # Every list the bundle carries whose rows land 1:1 in an app-scoped table,
    # keyed by (bundle key → model, human label). KB documents and attachments
    # are absent on purpose: both have their own dedup/skip reporting.
    _COMPLETENESS_CHECKS = (
        ("dashboards", Dashboard, "page"),
        ("sections", Section, "section"),
        ("forms", Form, "form"),
        ("reports", Report, "report"),
        ("views", View, "view"),
        ("workflows", Workflow, "workflow"),
        ("lookups", Lookup, "lookup"),
        ("data_grids", DataGrid, "data grid"),
        ("tools", Tool, "tool"),
        ("mcp_servers", McpServer, "MCP server"),
        ("agents", Agent, "agent"),
        ("roles", Role, "role"),
    )

    async def _verify_derived_completeness(self, app_id: str, bundle: dict) -> None:
        """Compare what the bundle carried against what actually landed.

        An import that silently loses rows is worse than one that fails. This pass
        turns any such loss — whatever the cause — into a loud per-entity issue
        in the import result and the audit trail.
        """
        for key, model, label in self._COMPLETENESS_CHECKS:
            wanted = [
                str(item.get("name") or "") for item in (bundle.get(key) or [])
            ]
            if not wanted:
                continue
            landed = list((await self.db.execute(
                select(model.name).where(model.app_id == app_id)
            )).scalars())
            # Multiset difference: duplicate names are legal (no unique
            # constraint), so count instances rather than set membership.
            remaining = list(landed)
            missing: list[str] = []
            for name in wanted:
                if name in remaining:
                    remaining.remove(name)
                else:
                    missing.append(name)
            if missing:
                self._issue(
                    "import_incomplete",
                    f"{label}s",
                    f"{len(missing)} {label}(s) in the bundle did not survive the "
                    f"import: {_and_list(sorted(missing))}. Re-run the import, and "
                    "report this if it recurs — the bundle itself carries them.",
                    severity="error",
                )

    def _sql_for_target(
        self, sql: str | None, phys_map: dict[str, str], kind: str, entity: str
    ) -> str | None:
        """Rewrite a stored SQL string to name the imported tables, and report
        anything in it that still points outside this app."""
        out = _remap_physical_names(sql, phys_map)
        leftover = _unresolved_schema_refs(out, set(phys_map.values()))
        if leftover:
            self._issue(
                kind, entity,
                "References a table this bundle did not include: "
                + ", ".join(sorted(leftover))
                + ". It will not return data until the query is edited.",
            )
        return out

    # ── App version propagation ───────────────────────────────────────────────

    async def _assert_version_advances(self, app: App, bundle: dict) -> None:
        """Refuse an import that would not move `app` FORWARD to the bundle's
        version.

        The rule an app's version has to satisfy to be worth anything is that
        the same number means the same app everywhere. That only holds if a
        given version lands on a target once: re-running version 4 over a
        target already at 4 — or at 7 — would leave two installs calling
        different schemas "version 4", which is exactly the confusion versions
        exist to prevent. So `target >= bundle` is refused rather than merged.

        Compared against the target's HIGHEST version rather than the one
        `current_version_id` points at. Today they always coincide — publish
        and revert both move current to a newly minted top number — but the
        number that has to stay unique is the maximum, and reading it directly
        keeps that true if a version is ever retired or current ever moves
        back.

        Silent when the bundle carries no version (see
        `_bundle_version_number`) — nothing to enforce and nothing to break.
        """
        incoming = _bundle_version_number(bundle)
        if incoming is None:
            return
        current = await AppVersionRepository(self.db).get_latest_version_number(app.id)
        if current and current >= incoming:
            raise PikeException(
                code="APP_VERSION_CONFLICT",
                message=(
                    f"This bundle is version {incoming} of the app, but "
                    f"'{app.name}' is already at version {current}. Import a "
                    "newer export, or publish a new version at the source."
                ),
                status_code=409,
            )

    async def _stamp_version(self, app: App, bundle: dict, actor_id: str) -> None:
        """Publish `app` at the bundle's version number.

        Taken AFTER the import has written everything, because the snapshot
        records table/field ids and physical table names, and the importer
        remaps every one of them — a snapshot copied from the source would
        describe rows that do not exist here.

        Joins the caller's transaction (nothing below commits), so an app
        either lands fully imported AND at the right version, or not at all.
        """
        incoming = _bundle_version_number(bundle)
        if incoming is None:
            return
        notes = (bundle.get("app_version") or {}).get("release_notes")
        await PublishingService(self.db).publish_at(
            app.id, incoming, actor_id=actor_id, release_notes=notes,
        )

    async def _rollback_physical(self, engine: AsyncEngine | None) -> None:
        """Drop what this import provisioned. Shared with the model importer,
        which provisions into the same ledger — see `drop_provisioned`."""
        from app.services.table_transfer_service import drop_provisioned

        await drop_provisioned(engine, self._created_physical)

    # ── Export ────────────────────────────────────────────────────────────────

    async def _import_grid_attachments(self, attachments, eid_map: dict) -> list | None:
        """Rebind a form's related grids in the target org: the grid id is
        remapped, and the relationship is found by its two tables and FK
        column (`_rel`). An attachment whose relationship can't be found is
        dropped rather than left pointing at another org's relationship."""
        if not attachments:
            return None
        out: list[dict] = []
        for a in attachments:
            if not isinstance(a, dict):
                continue
            rel_desc = a.get("_rel") or {}
            entry = {k: v for k, v in a.items() if k != "_rel"}
            entry["data_grid_id"] = eid_map.get(a.get("data_grid_id"), a.get("data_grid_id"))
            # Where its rows drill to — a page of this bundle (pre-mapped), or
            # dropped rather than left pointing at another app's page.
            if a.get("record_page_id"):
                page_id = eid_map.get(a["record_page_id"])
                if page_id:
                    entry["record_page_id"] = page_id
                elif a["record_page_id"] not in eid_map.values():
                    entry.pop("record_page_id", None)
            from_id = eid_map.get(rel_desc.get("_from_table_eid"))
            to_id = eid_map.get(rel_desc.get("_to_table_eid"))
            if from_id and to_id:
                stmt = select(TableRelationship.id).where(
                    or_(
                        (TableRelationship.from_table_id == from_id) & (TableRelationship.to_table_id == to_id),
                        (TableRelationship.from_table_id == to_id) & (TableRelationship.to_table_id == from_id),
                    )
                )
                if rel_desc.get("fk_column_name"):
                    stmt = stmt.where(TableRelationship.fk_column_name == rel_desc["fk_column_name"])
                rel_id = (await self.db.execute(stmt.limit(1))).scalar_one_or_none()
                if not rel_id:
                    continue
                entry["relationship_id"] = rel_id
            elif a.get("relationship_id") not in eid_map.values():
                # Old bundle without `_rel`: keep it only when it's this org's own.
                exists = (await self.db.execute(
                    select(TableRelationship.id).where(TableRelationship.id == a.get("relationship_id"))
                )).scalar_one_or_none()
                if not exists:
                    continue
            out.append(entry)
        return out or None

    async def export_app(
        self,
        app_id: str,
        *,
        data_db: AsyncSession | None = None,
        include_attachments: bool = False,
        include_kb_embeddings: bool = False,
    ) -> dict:
        """Build a 2.0 export bundle for `app_id` — the app, not its schema.

        What is NOT here is the point of the format: no tables, no fields, no
        relationships and no records. Those are the ORG's, and they move as a
        versioned model bundle of their own. What this carries instead is
        `data_model` — a reference manifest naming the tables and fields this
        app's artifacts actually use, which the import binds against whatever
        the target org already holds. An app that cannot bind every reference
        is refused by name rather than quietly rebuilt against a second copy of
        someone else's tables.

        `data_db` is the session for the org's SHARD — where the physical tables
        live. It defaults to `self.db`; the HTTP route passes
        `data_db_for_app(...)`, without which a sharded org exports attachment
        counts of zero and no error.

        `include_attachments` only controls whether the attachment LIST is
        emitted (the bytes are the zip writer's job); the counts are reported
        either way so the export modal can price the choice. Only files not yet
        linked into a record cell appear here — a linked one is part of the
        record, and travels with the model. Document-template files are the one
        exception and always travel: a template bank without its .docx files is
        a set of workflow steps that cannot run.

        `include_kb_embeddings` controls only the `kb_chunks/*.jsonl` entries.
        Knowledge bases, their documents and the documents' text always travel —
        it is the VECTORS that are optional, because they are both the bulk of
        the bytes and the one part the target can rebuild for itself.
        """
        record_db = data_db or self.db
        # App
        app_row = (await self.db.execute(select(App).where(App.id == app_id))).scalar_one()
        source_org_schema = (await self.db.execute(
            select(Org.db_schema).where(Org.id == app_row.org_id)
        )).scalar_one_or_none()

        # The version the source app is published at. It travels with the
        # bundle so the target can land on the SAME number — "version 4 of
        # Inspections" has to mean one thing across every org and install, not
        # whatever each environment's own publish counter happened to reach.
        # An unpublished app has no `current_version_id` and ships no version.
        source_version = None
        if app_row.current_version_id:
            source_version = (await self.db.execute(
                select(AppVersion.version_number, AppVersion.release_notes)
                .where(AppVersion.id == app_row.current_version_id)
            )).first()

        # Every table in the org, because any of them may be referenced and the
        # bundle has to be able to NAME what it uses. Tables are org assets with
        # no owning app, and an app routinely reads a table another app set up.
        # Only the referenced ones reach the manifest — see
        # `_data_model_manifest` — but the filter needs the full set to scan.
        tables_rows = (await self.db.execute(
            select(Table).where(Table.org_id == app_row.org_id)
        )).scalars().all()

        # Fields
        table_ids = [t.id for t in tables_rows]
        fields_rows = []
        if table_ids:
            fields_rows = (await self.db.execute(
                select(Field).where(Field.table_id.in_(table_ids))
            )).scalars().all()

        # Relationships are NOT exported. They are part of the data model — a
        # link between two org tables, not an app artifact — and `app_id` on
        # that row is a leftover from when tables had owning apps. Shipping them
        # here is how an app bundle came to assert schema it did not own.

        # Forms + FormFields
        forms_rows = (await self.db.execute(
            select(Form).where(Form.app_id == app_id)
        )).scalars().all()
        form_ids = [f.id for f in forms_rows]
        # A form's related grids name a relationship by id. Relationships are
        # the org's and don't travel in an app bundle, so each attachment also
        # carries what identifies it (its two tables and FK column); import
        # finds the matching relationship in the target org.
        rels_by_id: dict[str, TableRelationship] = {}
        rel_ids = {
            a.get("relationship_id") for f in forms_rows for a in (f.data_grid_attachments or [])
            if isinstance(a, dict) and a.get("relationship_id")
        }
        if rel_ids:
            rels_by_id = {r.id: r for r in (await self.db.execute(
                select(TableRelationship).where(TableRelationship.id.in_(rel_ids))
            )).scalars().all()}
        form_fields_rows = []
        if form_ids:
            form_fields_rows = (await self.db.execute(
                select(FormField).where(FormField.form_id.in_(form_ids))
            )).scalars().all()

        # Reports
        reports_rows = (await self.db.execute(
            select(Report).where(Report.app_id == app_id)
        )).scalars().all()

        # Dashboards
        dashboards_rows = (await self.db.execute(
            select(Dashboard).where(Dashboard.app_id == app_id)
        )).scalars().all()

        # Sections — reusable AI-built UI blocks embedded into pages via the
        # `section` widget.
        sections_rows = (await self.db.execute(
            select(Section).where(Section.app_id == app_id)
        )).scalars().all()

        # Views
        views_rows = (await self.db.execute(
            select(View).where(View.app_id == app_id)
        )).scalars().all()

        # Workflows + Steps
        workflows_rows = (await self.db.execute(
            select(Workflow).where(Workflow.app_id == app_id)
        )).scalars().all()
        wf_ids = [w.id for w in workflows_rows]
        steps_rows = []
        trigger_rows = []
        if wf_ids:
            steps_rows = (await self.db.execute(
                select(WorkflowStep).where(WorkflowStep.workflow_id.in_(wf_ids))
            )).scalars().all()
            trigger_rows = (await self.db.execute(
                select(WorkflowTrigger).where(WorkflowTrigger.workflow_id.in_(wf_ids))
            )).scalars().all()

        # Lookups
        lookups_rows = (await self.db.execute(
            select(Lookup).where(Lookup.app_id == app_id)
        )).scalars().all()

        # Data grids (PITAI-308) — per-table grid configs incl. column_overrides.
        data_grids_rows = (await self.db.execute(
            select(DataGrid).where(DataGrid.app_id == app_id)
        )).scalars().all()

        # Tools (PITAI-308) — user-defined, app-scoped only (system tools are
        # platform-wide and re-seeded, never exported).
        tools_rows = (await self.db.execute(
            select(Tool).where(Tool.app_id == app_id, Tool.is_system == False)  # noqa: E712
        )).scalars().all()

        # MCP servers (PITAI-308)
        mcp_rows = (await self.db.execute(
            select(McpServer).where(McpServer.app_id == app_id)
        )).scalars().all()

        # Agents (PITAI-308) + their tool / mcp-server attachments (app-scoped).
        agents_rows = (await self.db.execute(
            select(Agent).where(Agent.app_id == app_id, Agent.is_system == False)  # noqa: E712
        )).scalars().all()
        agent_ids = [a.id for a in agents_rows]
        agent_tool_rows = []
        agent_mcp_rows = []
        if agent_ids:
            agent_tool_rows = (await self.db.execute(
                select(AgentTool).where(AgentTool.agent_id.in_(agent_ids))
            )).scalars().all()
            agent_mcp_rows = (await self.db.execute(
                select(AgentMcpServer).where(AgentMcpServer.agent_id.in_(agent_ids))
            )).scalars().all()
        # Tool names (incl. system tools) so agent→tool links can be re-resolved
        # on import — by new id for app tools, by name for system tools.
        tool_name_by_id = {t.id: t.name for t in tools_rows}
        sys_tool_ids = {at.tool_id for at in agent_tool_rows} - set(tool_name_by_id)
        if sys_tool_ids:
            for t in (await self.db.execute(
                select(Tool).where(Tool.id.in_(sys_tool_ids))
            )).scalars().all():
                tool_name_by_id[t.id] = t.name
        at_by_agent: dict[str, list] = {}
        for at in agent_tool_rows:
            at_by_agent.setdefault(at.agent_id, []).append(at)
        amcp_by_agent: dict[str, list] = {}
        for am in agent_mcp_rows:
            amcp_by_agent.setdefault(am.agent_id, []).append(am)

        # Rules (PITAI-308) + their bindings. Bindings are polymorphic: scope_id
        # is a form_field/workflow_step/table id (remapped on import) EXCEPT for
        # grid_column scope where it's the column NAME (migrates as-is).
        rules_rows = (await self.db.execute(
            select(Rule).where(Rule.app_id == app_id)
        )).scalars().all()
        rule_ids = [r.id for r in rules_rows]
        rule_binding_rows = []
        if rule_ids:
            rule_binding_rows = (await self.db.execute(
                select(RuleBinding).where(RuleBinding.rule_id.in_(rule_ids))
            )).scalars().all()
        bindings_by_rule: dict[str, list] = {}
        for b in rule_binding_rows:
            bindings_by_rule.setdefault(b.rule_id, []).append(b)

        # Saved views (column visibility, ordering, default-view flag). Scoped
        # by APP, not by the org's tables: a saved view has an `app_id` and is
        # one app's way of looking at a shared table, so exporting every org
        # saved view into every app bundle — which is what selecting by
        # `table_id IN (org tables)` did — handed each imported app a pile of
        # views belonging to apps that were never in the bundle.
        saved_views_rows = (await self.db.execute(
            select(TableSavedView).where(TableSavedView.app_id == app_id)
        )).scalars().all()

        # Roles + permissions
        roles_rows = (await self.db.execute(
            select(Role).where(Role.app_id == app_id)
        )).scalars().all()
        role_ids = [r.id for r in roles_rows]
        grants_rows = []
        field_perms_rows = []
        row_sec_rows = []
        if role_ids:
            grants_rows = (await self.db.execute(
                select(PermissionGrant).where(PermissionGrant.role_id.in_(role_ids))
            )).scalars().all()
            field_perms_rows = (await self.db.execute(
                select(FieldPermission).where(FieldPermission.role_id.in_(role_ids))
            )).scalars().all()
            row_sec_rows = (await self.db.execute(
                select(RowSecurityFilter).where(RowSecurityFilter.role_id.in_(role_ids))
            )).scalars().all()

        # Build form_fields grouped by form
        ff_by_form: dict[str, list] = {}
        for ff in form_fields_rows:
            ff_by_form.setdefault(ff.form_id, []).append(ff)

        # Build steps grouped by workflow
        steps_by_wf: dict[str, list] = {}
        for s in steps_rows:
            steps_by_wf.setdefault(s.workflow_id, []).append(s)

        # Build triggers grouped by workflow
        triggers_by_wf: dict[str, list] = {}
        for t in trigger_rows:
            triggers_by_wf.setdefault(t.workflow_id, []).append(t)

        # Build grants/perms grouped by role
        grants_by_role: dict[str, list] = {}
        for g in grants_rows:
            grants_by_role.setdefault(g.role_id, []).append(g)
        fperms_by_role: dict[str, list] = {}
        for fp in field_perms_rows:
            fperms_by_role.setdefault(fp.role_id, []).append(fp)
        rowsec_by_role: dict[str, list] = {}
        for rs in row_sec_rows:
            rowsec_by_role.setdefault(rs.role_id, []).append(rs)

        # ── Knowledge bases ───────────────────────────────────────────────────
        # App-scoped (`knowledge_bases.app_id`), so they belong in this bundle
        # and not in the model one. Documents live on the org's SHARD, hence
        # `record_db`. Chunks are counted here but written by the zip writer —
        # see `_kb_chunk_rows`.
        kb_rows = (await self.db.execute(
            select(KnowledgeBase).where(KnowledgeBase.app_id == app_id)
        )).scalars().all()
        kb_ids = [k.id for k in kb_rows]
        kb_doc_rows = []
        if kb_ids:
            kb_doc_rows = (await record_db.execute(
                select(KbDocument)
                .where(KbDocument.knowledge_base_id.in_(kb_ids))
                .order_by(KbDocument.created_at)
            )).scalars().all()
        docs_by_kb: dict[str, list] = {}
        for d in kb_doc_rows:
            docs_by_kb.setdefault(d.knowledge_base_id, []).append(d)
        akb_rows = []
        if agent_ids:
            akb_rows = (await self.db.execute(
                select(AgentKnowledgeBase).where(AgentKnowledgeBase.agent_id.in_(agent_ids))
            )).scalars().all()
        akb_by_agent: dict[str, list[str]] = {}
        for link in akb_rows:
            akb_by_agent.setdefault(link.agent_id, []).append(link.knowledge_base_id)

        # ── Attachments ───────────────────────────────────────────────────────
        # Only the UNLINKED ones. A file already referenced by a record cell is
        # part of that record and travels with the data model, which is where
        # the rows holding `pikeblob:{id}` now live — listing it here too would
        # import the same file twice, under two ids, with only one of them
        # reachable. An upload that has not been linked into a cell yet belongs
        # to nothing but the app, so it has nowhere else to go.
        attachment_rows = (await record_db.execute(
            select(Attachment).where(
                Attachment.app_id == app_id, Attachment.table_id.is_(None)
            )
        )).scalars().all()
        attachment_bytes = sum(a.size or 0 for a in attachment_rows)

        # Template files travel whether or not attachments were asked for. The
        # user ticking "include attachments" is pricing a pile of uploads; a
        # .docx a workflow step names is app structure, and leaving it behind
        # ships a `generate_document` action with nothing to generate from.
        # (Ordinary KB source files are NOT forced through — for those the
        # extracted text is what matters and the original can be large.)
        template_kb_ids = {k.id for k in kb_rows if k.purpose == "templates"}
        template_att_ids = {
            d.source_attachment_id for d in kb_doc_rows
            if d.knowledge_base_id in template_kb_ids and d.source_attachment_id
        }
        exported_attachments = [
            a for a in attachment_rows
            if include_attachments or a.id in template_att_ids
        ]

        # Runtimes travel by name — see `_portable_runtimes`.
        from app.models.runtime import Runtime
        rt_names = {
            rid: name for rid, name in (await self.db.execute(
                select(Runtime.id, Runtime.name).where(
                    (Runtime.org_id == app_row.org_id) | (Runtime.org_id.is_(None))
                )
            )).all()
        }

        bundle = {
            "pike_export_version": CURRENT_BUNDLE_VERSION,
            "exported_at": datetime.now(timezone.utc).isoformat(),
            # The SOURCE APP's version, not the bundle format's — kept apart
            # from `pike_export_version` (which describes the file) and from
            # `app` (which is a straight map of App columns) because it is
            # neither. `None` when the source was never published.
            "app_version": (
                {
                    "version_number": source_version.version_number,
                    "release_notes": source_version.release_notes,
                }
                if source_version else None
            ),
            "export_options": {
                "include_attachments": include_attachments,
                "include_kb_embeddings": include_kb_embeddings,
            },
            # `tables` here counts what this app REFERENCES, filled in below once
            # the artifacts are built and can be scanned. It is not the org's
            # table count, and an app bundle no longer has a record count at all.
            "counts": {
                "tables": 0,
                "attachments": len(attachment_rows),
                "attachment_bytes": attachment_bytes,
                "knowledge_bases": len(kb_rows),
                "kb_documents": len(kb_doc_rows),
                "kb_chunks": sum(d.chunk_count or 0 for d in kb_doc_rows),
            },
            # Only emitted when the bytes travel with them — a list without the
            # files behind it would make every import report missing blobs.
            "attachments": [
                {
                    "_eid": a.id,
                    "_table_eid": a.table_id,
                    "_record_id": a.record_id,
                    "filename": a.filename,
                    "content_type": a.content_type,
                    "size": a.size or 0,
                    "is_svg": a.is_svg,
                }
                for a in exported_attachments
            ],
            # Config and document METADATA only. `raw_text` and the chunks are
            # streamed as their own zip entries (`kb_text/`, `kb_chunks/`): this
            # manifest is POSTed whole to build an import plan, and a single
            # document's text runs to 2 MB with a 1536-dim vector per chunk
            # behind it.
            "knowledge_bases": [
                {
                    "_eid": k.id,
                    "name": k.name,
                    "description": k.description,
                    "purpose": k.purpose,
                    "embedding_provider": k.embedding_provider,
                    "embedding_model": k.embedding_model,
                    "embedding_dim": k.embedding_dim,
                    "chunk_size": k.chunk_size,
                    "chunk_overlap": k.chunk_overlap,
                    "documents": [
                        {
                            "_eid": d.id,
                            "title": d.title,
                            "source_type": d.source_type,
                            "source_filename": d.source_filename,
                            "mime_type": d.mime_type,
                            "chunking": d.chunking,
                            "char_count": d.char_count,
                            "chunk_count": d.chunk_count,
                            # Remapped on import like any other id; left NULL
                            # with an issue if the file did not travel.
                            "_source_attachment_eid": d.source_attachment_id,
                        }
                        for d in docs_by_kb.get(k.id, [])
                    ],
                }
                for k in kb_rows
            ],
            "app": {
                "name": app_row.name,
                # Same app across environments — see App.lineage_id.
                "lineage_id": app_row.lineage_id,
                "description": app_row.description,
                "icon": app_row.icon,
                "icon_color": app_row.icon_color,
                "config": app_row.config or {},
                "designer_canvas": app_row.designer_canvas,
                # The source ORG's Postgres schema. Informational only —
                # import always targets the destination org's own schema.
                # Kept in the payload so older bundles stay readable and so
                # "where did this come from" is answerable from the file.
                "db_schema": source_org_schema,
            },
            # Per-table column visibility, ordering and filters — an APP
            # artifact that happens to be keyed by table, so it is listed flat
            # with a `_table_eid` instead of nested inside a table the bundle no
            # longer carries. `config.col_order` holds FIELD ids, which is why
            # every field named here has to be bindable.
            "saved_views": [
                {
                    "_eid": sv.id,
                    "_table_eid": sv.table_id,
                    "name": sv.name,
                    # `hidden_cols`, `sort_col` and `filters` are keyed by column
                    # NAME and migrate as-is; `col_order` is remapped on import.
                    "config": sv.config or {},
                    "is_default": sv.is_default,
                }
                for sv in saved_views_rows
            ],
            "forms": [
                {
                    "_eid": f.id,
                    "_table_eid": f.table_id,
                    "name": f.name,
                    "description": f.description,
                    "is_public": f.is_public,
                    "steps_config": f.steps_config,
                    "success_config": f.success_config,
                    "child_sections": f.child_sections,
                    "layout_config": f.layout_config,
                    "data_grid_attachments": _export_grid_attachments(f.data_grid_attachments, rels_by_id),
                    "form_fields": [
                        {
                            "_eid": ff.id,
                            "_field_eid": ff.field_id,
                            "display_order": ff.display_order,
                            "is_required": ff.is_required,
                            "label": ff.label,
                            "col_span": ff.col_span,
                            "field_type_override": ff.field_type_override,
                            "visibility_condition": ff.visibility_condition,
                            "step_number": ff.step_number,
                            "validation_rules": ff.validation_rules,
                        }
                        for ff in ff_by_form.get(f.id, [])
                    ],
                }
                for f in forms_rows
            ],
            "reports": [
                {
                    "_eid": r.id,
                    "_table_eid": r.table_id,
                    "_view_eid": r.view_id,
                    "name": r.name,
                    "report_type": r.report_type,
                    "config": r.config,
                    # The snapshot the published portal serves. Without it an
                    # imported copy of a live app renders an empty portal while
                    # looking perfectly fine in the builder.
                    "published_config": r.published_config,
                }
                for r in reports_rows
            ],
            "dashboards": [
                {
                    "_eid": d.id,
                    "name": d.name,
                    "description": d.description,
                    "layout": _portable_runtimes(d.layout, rt_names),
                    "published_layout": _portable_runtimes(d.published_layout, rt_names),
                    "display_order": d.display_order,
                    # Custom (AI-built) pages carry their HTML/CSS/JS here — without
                    # these a custom page imports as a blank standard page.
                    "page_kind": getattr(d, "page_kind", "standard"),
                    "custom_content": d.custom_content,
                    "published_custom_content": d.published_custom_content,
                }
                for d in dashboards_rows
            ],
            "sections": [
                {
                    "_eid": s.id,
                    "name": s.name,
                    "description": s.description,
                    "content": s.content,
                    "published_content": s.published_content,
                    "display_order": s.display_order,
                }
                for s in sections_rows
            ],
            "views": [
                {
                    "_eid": v.id,
                    "name": v.name,
                    "sql_query": v.sql_query,
                }
                for v in views_rows
            ],
            "workflows": [
                {
                    "_eid": w.id,
                    "_table_eid": w.table_id,
                    "name": w.name,
                    "description": w.description,
                    "is_active": w.is_active,
                    "trigger_type": w.trigger_type,
                    "trigger_config": w.trigger_config,
                    "cron_expression": w.cron_expression,
                    "flow_graph": _portable_runtimes(w.flow_graph, rt_names),
                    "steps": [
                        {
                            "_eid": s.id,
                            "node_type": s.node_type,
                            "label": s.label,
                            "action_type": s.action_type,
                            "action_config": _portable_runtimes(s.action_config, rt_names),
                            "next_step_id": s.next_step_id,
                            "branches": s.branches,
                            "loop_config": s.loop_config,
                            "position_x": s.position_x,
                            "position_y": s.position_y,
                        }
                        for s in steps_by_wf.get(w.id, [])
                    ],
                    # workflow_triggers rows — the ONLY table record dispatch
                    # and the scheduler read; without these an imported app's
                    # workflows never fire. The runtime travels by NAME (ids
                    # are per environment) and is rebound by name on import.
                    "triggers": [
                        {
                            "_eid": t.id,
                            "_table_eid": t.table_id,
                            "_depends_on_workflow_eid": t.depends_on_workflow_id,
                            "name": t.name,
                            "trigger_type": t.trigger_type,
                            "trigger_config": t.trigger_config or {},
                            "cron_expression": t.cron_expression,
                            "is_active": t.is_active,
                            "concurrency_policy": t.concurrency_policy,
                            "timeout_minutes": t.timeout_minutes,
                            "initial_context": t.initial_context,
                            "runtime_name": rt_names.get(t.runtime_id or ""),
                        }
                        for t in triggers_by_wf.get(w.id, [])
                    ],
                }
                for w in workflows_rows
            ],
            "lookups": [
                {
                    "_eid": lk.id,
                    "name": lk.name,
                    "description": lk.description,
                    "lookup_type": lk.lookup_type,
                    "options": lk.options,
                    "sql_query": lk.sql_query,
                    "value_field": lk.value_field,
                    "label_field": lk.label_field,
                    # Multi-column metadata used by the auto-populate UI on
                    # lookup-typed fields (auto-populated on first SQL resolve).
                    "columns": lk.columns,
                }
                for lk in lookups_rows
            ],
            "data_grids": [
                {
                    "_eid": dg.id,
                    "_table_eid": dg.table_id,
                    "_default_view_eid": dg.default_view_id,
                    "name": dg.name,
                    "description": dg.description,
                    "column_overrides": dg.column_overrides or {},
                    "is_editable": dg.is_editable,
                    "save_mode": dg.save_mode,
                    "freeze_first_column": dg.freeze_first_column,
                    "show_totals_row": dg.show_totals_row,
                }
                for dg in data_grids_rows
            ],
            "tools": [
                {
                    "_eid": t.id,
                    "name": t.name,
                    "description": t.description,
                    "code": t.code,
                    "input_schema": t.input_schema,
                }
                for t in tools_rows
            ],
            "mcp_servers": [
                {
                    "_eid": m.id,
                    "name": m.name,
                    "url": m.url,
                    "description": m.description,
                    "secret_name": m.secret_name,
                    "allowed_tools": m.allowed_tools,
                }
                for m in mcp_rows
            ],
            "agents": [
                {
                    "_eid": a.id,
                    "name": a.name,
                    "description": a.description,
                    "system_prompt": a.system_prompt,
                    "model": a.model,
                    "max_tokens": a.max_tokens,
                    "tools": [
                        {
                            "_tool_eid": at.tool_id,
                            "tool_name": tool_name_by_id.get(at.tool_id),
                            "is_system": at.tool_id not in tool_name_by_id or at.tool_id not in {t.id for t in tools_rows},
                            "sort_order": at.sort_order,
                        }
                        for at in at_by_agent.get(a.id, [])
                    ],
                    "mcp_servers": [
                        {"_mcp_eid": am.mcp_server_id}
                        for am in amcp_by_agent.get(a.id, [])
                    ],
                    # An ALLOW-LIST, where empty is not the same as absent: zero
                    # rows means "search every KB in the app", so an agent that
                    # exported with no links must import with no links rather
                    # than inherit whatever the target happens to hold.
                    "knowledge_bases": [
                        {"_kb_eid": kb_id} for kb_id in akb_by_agent.get(a.id, [])
                    ],
                }
                for a in agents_rows
            ],
            "rules": [
                {
                    "_eid": r.id,
                    "_table_eid": r.table_id,
                    "name": r.name,
                    "description": r.description,
                    "kind": r.kind,
                    "severity": r.severity,
                    "predicate_sql": r.predicate_sql,
                    "default_value_template": r.default_value_template,
                    "predicate_json": r.predicate_json,
                    "formula_expression": r.formula_expression,
                    "condition_json": r.condition_json,
                    "default_set_json": r.default_set_json,
                    "targets_json": r.targets_json,
                    "formula_sql": r.formula_sql,
                    "formula_set_json": r.formula_set_json,
                    "structured_predicate_json": r.structured_predicate_json,
                    "folder": r.folder,
                    "error_message_template": r.error_message_template,
                    "params_schema": r.params_schema,
                    "bindings": [
                        {
                            "scope": b.scope,
                            # scope_id: form_field/workflow_step/table id (remap)
                            # or, for grid_column, the column NAME (keep as-is).
                            "scope_id": b.scope_id,
                            "params": b.params,
                            "sort_order": b.sort_order,
                            "fire_on": b.fire_on,
                            "only_on_change": b.only_on_change,
                            "disabled": b.disabled,
                        }
                        for b in bindings_by_rule.get(r.id, [])
                    ],
                }
                for r in rules_rows
            ],
            "roles": [
                {
                    "_eid": r.id,
                    "name": r.name,
                    "description": r.description,
                    "is_builtin": r.is_builtin,
                    "permission_grants": [
                        {
                            "resource_type": g.resource_type,
                            "resource_id": g.resource_id,
                            "action": g.action,
                            "allowed": g.allowed,
                        }
                        for g in grants_by_role.get(r.id, [])
                    ],
                    "field_permissions": [
                        {
                            "_field_eid": fp.field_id,
                            "is_hidden": fp.is_hidden,
                            "is_readonly": fp.is_readonly,
                        }
                        for fp in fperms_by_role.get(r.id, [])
                    ],
                    "row_security_filters": [
                        {
                            "_table_eid": rs.table_id,
                            "filter_expr": rs.filter_expr,
                        }
                        for rs in rowsec_by_role.get(r.id, [])
                    ],
                }
                for r in roles_rows
            ],
        }

        bundle["data_model"] = await self._data_model_manifest(
            app_row.org_id, bundle, tables_rows, fields_rows,
        )
        bundle["counts"]["tables"] = len(bundle["data_model"]["tables"])
        return bundle

    async def _data_model_manifest(
        self,
        org_id: str,
        bundle: dict,
        tables_rows: list[Table],
        fields_rows: list[Field],
    ) -> dict:
        """Name the tables and fields this app's artifacts actually reference.

        Found by SCANNING the finished artifact sections rather than by walking
        a list of the places a table id can hide. There are around twenty of
        those — forms, grids, reports, saved views, dashboard layouts, workflow
        step configs, rules, role grants, row-security filters, section content,
        custom-page HTML — and a hand-maintained list is wrong the first time
        someone adds the twenty-first. Scanning is accurate by construction:
        what the bundle mentions is exactly what the import will have to rebind.

        Bare substring matching over the serialised bundle, deliberately. Ids
        turn up inside strings that are not JSON structure at all — a custom
        page's HTML, a rule's SQL — and a structural walk would miss every one
        of those while looking thorough.

        `_physical` travels per table because `_remap_physical_names` repoints
        the SQL in views, lookups and rules at the target's physical tables, and
        that machinery needs the source name to replace.
        """
        blob = json.dumps(bundle, default=str)
        fields_by_table: dict[str, list[Field]] = {}
        for f in fields_rows:
            fields_by_table.setdefault(f.table_id, []).append(f)

        version = await DataModelService(self.db).status(org_id)
        out = []
        for t in tables_rows:
            used = [f for f in fields_by_table.get(t.id, []) if _mentions(blob, f)]
            # A table is referenced if an artifact names its id, one of its
            # fields, or its physical table in a SQL string.
            if not (t.id in blob or used or (t.physical_table_name or "") in blob):
                continue
            out.append({
                "_eid": t.id,
                "_physical": t.physical_table_name,
                "name": t.name,
                # Only the fields in use. Listing all of them would make an
                # import fail over a column this app never touches.
                "fields": [_manifest_field(f) for f in used],
            })

        return {
            # What the app was built against. A mismatch is a warning, not a
            # refusal — the app needs the tables it names, not the whole org's
            # schema to be identical — but it is the first thing to look at when
            # a bound app behaves oddly.
            "version_number": version["version_number"],
            "fingerprint": version["current_fingerprint"],
            "drifted": version["drifted"],
            "tables": out,
        }

    async def export_zip(
        self,
        app_id: str,
        *,
        data_db: AsyncSession | None = None,
        include_attachments: bool = False,
        include_kb_embeddings: bool = False,
    ):
        """Build a 2.0 zip export and return the open temp file to stream.

        The manifest is written first and uncompressed so a client can read it
        out of the head of the file (see `export_bundle`). There is no
        `records/` directory in a 2.0 app bundle — rows belong to the data model
        and stream out of `TableTransferService.export_model_zip` instead. The
        zip remains the delivery format so attachments have somewhere to go, and
        so one reader handles both generations of file.
        """
        from app.services.export_bundle import BundleWriter

        record_db = data_db or self.db
        manifest = await self.export_app(
            app_id, data_db=record_db, include_attachments=include_attachments,
            include_kb_embeddings=include_kb_embeddings,
        )

        writer = BundleWriter()
        try:
            writer.write_manifest(manifest)

            await self._write_kb_content(
                manifest, writer, record_db,
                include_embeddings=include_kb_embeddings,
            )
            # Not gated on `include_attachments`: a manifest can list files the
            # user did not tick for — the document templates a workflow needs.
            if manifest.get("attachments"):
                await self._write_attachments(
                    app_id, manifest, writer, record_db, required=include_attachments,
                )
        except BaseException:
            # A half-built archive has no reader — drop it and its temp file
            # here rather than leaving both to the garbage collector.
            writer.abort()
            raise

        return writer.finish()

    async def _write_kb_content(
        self, manifest: dict, writer, record_db: AsyncSession,
        *, include_embeddings: bool,
    ) -> None:
        """Stream each KB document's text, and its chunks when asked for.

        Text always travels — it is what `reindex` rebuilds from, so a bundle
        carrying it can always be made searchable in the target even with no
        vectors and a different embedding model. Vectors are opt-in because
        they are ~20 KB of float text per chunk and the target can regenerate
        them, at a price the user may or may not want to pay.

        The vector is read as `embedding::text`, the pgvector literal, and goes
        back in through `CAST(… AS vector)` on import. That keeps the whole
        round trip independent of whether the asyncpg pgvector codec happens to
        be registered on the engine this export is running through.
        """
        doc_eids = [
            d["_eid"]
            for kb in manifest.get("knowledge_bases", [])
            for d in kb.get("documents", [])
        ]
        if not doc_eids:
            return

        for row in (await record_db.execute(
            select(KbDocument.id, KbDocument.raw_text)
            .where(KbDocument.id.in_(doc_eids), KbDocument.raw_text.isnot(None))
        )).all():
            writer.write_kb_text(row.id, row.raw_text)

        if not include_embeddings:
            return

        for doc_eid in doc_eids:
            result = await record_db.stream(
                text(
                    "SELECT chunk_index, content, embed_text, token_count, "
                    "metadata_json, embedding::text AS embedding "
                    "FROM kb_chunks WHERE document_id = :doc ORDER BY chunk_index"
                ).bindparams(doc=doc_eid).execution_options(stream_results=True)
            )
            wrote = False
            handle = None
            try:
                async for block in result.mappings().partitions(200):
                    if handle is None:
                        # Opened lazily so a document with no chunks leaves no
                        # empty entry for the importer to misread as "exported
                        # with zero chunks" rather than "not exported".
                        handle = writer.open_kb_chunks(doc_eid)
                    handle.write(b"".join(
                        json.dumps(dict(row), default=str).encode() + b"\n"
                        for row in block
                    ))
                    wrote = True
            finally:
                if handle is not None:
                    handle.close()
            if not wrote:
                logger.debug("export_kb_doc_no_chunks", document_id=doc_eid)

    async def _write_attachments(
        self, app_id: str, manifest: dict, writer, record_db: AsyncSession,
        *, required: bool = True,
    ) -> None:
        """Copy each attachment's bytes into the archive.

        Read through `get_storage_backend(db, app_id)` — the same factory every
        other reader uses — so an export can never see blobs the app itself
        cannot. A file that fails to download is dropped from the manifest
        rather than listed without its bytes, which would turn into a phantom
        broken link in every app imported from this bundle.
        """
        from app.services.storage.factory import get_storage_backend

        backend = await get_storage_backend(self.db, app_id)
        if backend is None:
            if not required:
                # The only files here are the document templates this export
                # forces through regardless of the checkbox. Failing the whole
                # export over them would leave no way to export the app at all —
                # the user never asked for files, so there is nothing to tell
                # them to untick. Drop them and log it.
                logger.warning(
                    "export_templates_unavailable", app_id=app_id,
                    listed=len(manifest["attachments"]),
                )
                manifest["attachments"] = []
                return
            raise PikeException(
                code="STORAGE_UNAVAILABLE",
                message=(
                    "This app has no blob storage configured, so its attachments "
                    "cannot be exported. Export without attachments, or configure "
                    "the Azure Blob integration first."
                ),
                status_code=400,
            )

        # `attachments` is a data-plane table — it lives on the org's shard,
        # which only `record_db` can see. `self.db` would come back empty on
        # any org that has been moved off the default shard, and every file
        # would be dropped from the export without a word.
        blob_key_by_id = {
            a.id: a.blob_key
            for a in (await record_db.execute(
                select(Attachment).where(Attachment.app_id == app_id)
            )).scalars().all()
        }
        kept, dropped_bytes = [], 0
        for att in manifest["attachments"]:
            key = blob_key_by_id.get(att["_eid"])
            if not key:
                dropped_bytes += att.get("size") or 0
                continue
            try:
                data = await backend.download(key)
            except Exception as exc:  # noqa: BLE001 — one bad blob, not the export
                logger.warning(
                    "export_attachment_failed", app_id=app_id,
                    attachment_id=att["_eid"], error=str(exc),
                )
                dropped_bytes += att.get("size") or 0
                continue
            writer.write_attachment(att["_eid"], att["filename"], data)
            kept.append(att)

        if len(kept) != len(manifest["attachments"]):
            # The manifest is already written — this only corrects the copy the
            # caller may still inspect, not the archive. The archive's own
            # manifest lists files it does not contain; the import treats a
            # missing entry as an `attachment_missing` issue, which is the
            # honest outcome and the reason it is only a warning there.
            logger.warning(
                "export_attachments_incomplete", app_id=app_id,
                listed=len(manifest["attachments"]), written=len(kept),
                missing_bytes=dropped_bytes,
            )
            manifest["attachments"] = kept

    # ── Import ────────────────────────────────────────────────────────────────

    # ── 1.x compatibility ─────────────────────────────────────────────────────

    async def _absorb_legacy_model(
        self, org_id: str, bundle: dict, app_id: str, actor_id: str | None,
        *, engine: AsyncEngine | None, data_db: AsyncSession | None,
        record_mode: str = "merge",
    ) -> dict:
        """Split a 1.0/1.1 bundle in two and land its model half first.

        Old files stay importable, and they import through the SAME code as a
        new pair of bundles: the `tables` / `relationships` / `attachments`
        sections and any `records/*.jsonl` are lifted out, handed to the model
        importer in converge mode, and what is left continues down the 2.0 path.
        One table-creation implementation, not two.

        Converge, not copy, deliberately. A 1.x bundle carries the whole source
        ORG's schema, so importing two apps from the same org — which was the
        normal way to move an org before this change — used to build the model
        twice. Converging means the second one matches what the first created.

        The model lands UNVERSIONED (`stamp_version=False`): a 1.x bundle was
        taken before data model versions existed, so there is no number on it,
        and inventing one would put a version on the target that means nothing
        anywhere else.
        """
        if bundle.get("pike_export_version") not in _LEGACY_BUNDLE_VERSIONS:
            return bundle

        from app.services.table_transfer_service import (
            MODEL_BUNDLE_KIND, MODEL_BUNDLE_VERSION, TableTransferService as _TTS,
        )

        legacy_tables = bundle.get("tables") or []
        model_bundle = {
            "kind": MODEL_BUNDLE_KIND,
            "version": MODEL_BUNDLE_VERSION,
            "data_model_version": None,
            "tables": [
                {
                    **{k: v for k, v in td.items() if k != "saved_views"},
                    # 1.x always carried rows when it carried a table — either
                    # inline (1.0) or in `records/` (1.1). An export taken with
                    # records off has empty lists, which converge-merge treats
                    # as "nothing to add", so this is safe either way.
                    "has_records": True,
                }
                for td in legacy_tables
            ],
            "relationships": bundle.get("relationships") or [],
            "attachments": bundle.get("attachments") or [],
            # The loaders are how 1.1's streamed rows and files reach the model
            # importer without being materialised here first.
            "_records_loader": bundle.get("_records_loader"),
            "_attachment_loader": bundle.get("_attachment_loader"),
        }

        result = await _TTS(
            self.db, issues=self.issues, created_physical=self._created_physical,
        ).import_model(
            org_id, model_bundle, actor_id, app_id=app_id,
            engine=engine, data_db=data_db, record_mode=record_mode,
            stamp_version=False,
        )
        logger.info(
            "legacy_bundle_model_absorbed", org_id=org_id, app_id=app_id,
            source_version=bundle.get("pike_export_version"),
            created=len(result["created"]), matched=len(result["matched"]),
        )
        return self._as_current_bundle(bundle)

    def _as_current_bundle(self, bundle: dict) -> dict:
        """Reshape a 1.x bundle into the 2.0 shape, without touching the DB.

        The model has already been landed by `_absorb_legacy_model`, so what is
        needed here is the reference manifest the 2.0 path binds against —
        synthesised from the very tables that were just imported, which is why
        every reference in it is guaranteed to resolve. Saved views move out of
        the per-table entries into the flat section 2.0 keeps them in.

        No fingerprint and no version: a 1.x file was taken before either
        existed. Claiming one would assert an equality nobody checked.
        """
        if bundle.get("pike_export_version") not in _LEGACY_BUNDLE_VERSIONS:
            return bundle

        out = dict(bundle)
        legacy_tables = bundle.get("tables") or []
        out["data_model"] = {
            "version_number": None,
            "fingerprint": None,
            "drifted": False,
            "tables": [
                {
                    "_eid": td["_eid"],
                    "_physical": td.get("_physical"),
                    "name": td["name"],
                    # Every field, including system and PK ones: a 1.x artifact
                    # may name any of them, and the model import mapped all of
                    # them into `eid_map` already. The bind only has to agree.
                    # `field_type`/`formula` ride along for lookup fields, which
                    # the 2.0 path rewrites once this app's lookups exist.
                    "fields": [
                        {
                            "_eid": fd["_eid"],
                            "name": fd["name"],
                            **(
                                {"field_type": "lookup", "formula": fd["formula"]}
                                if fd.get("field_type") == "lookup" and fd.get("formula")
                                else {}
                            ),
                        }
                        for fd in td.get("fields") or []
                    ],
                }
                for td in legacy_tables
            ],
        }
        out["saved_views"] = [
            {**sv, "_table_eid": td["_eid"]}
            for td in legacy_tables
            for sv in (td.get("saved_views") or [])
        ]
        # The model half has been dealt with. Leaving it in place would let a
        # later reader take a 2.0-shaped bundle as still carrying its schema.
        out.pop("tables", None)
        out.pop("relationships", None)
        out["pike_export_version"] = CURRENT_BUNDLE_VERSION
        out["_converted_from"] = bundle.get("pike_export_version")
        return out

    async def _bind_data_model(
        self, org_id: str, bundle: dict,
        eid_map: dict[str, str], phys_map: dict[str, str],
    ) -> None:
        """Resolve the bundle's table and field references against `org_id`.

        This replaced table CREATION, and the difference is the whole change.
        Creating meant an app bundle asserted schema that was not its to assert:
        import two apps from the same org and the second one built a second
        "Work Orders" beside the first, with its own rows, and nothing
        afterwards could tell which was meant. Binding says instead: these are
        the tables I need — the org either has them or it does not.

        Matching is by NAME, case-insensitively, because a name is the only
        thing stable across installs. Ids are regenerated by every import and
        physical names are deduped per schema, so neither identifies a table
        anywhere but the org it came from.

        A reference that will not bind is fatal, and fatal all at once: every
        unresolved table and field is collected and named in a single error. The
        alternative — stopping at the first — makes a user who is missing four
        tables import four times to find that out.

        A version or fingerprint difference is only a WARNING. The app needs the
        tables it names, not an org identical to the one it left; refusing over
        a whole-org fingerprint would block an import because of an unrelated
        sibling table nobody in this app has heard of.
        """
        manifest = bundle.get("data_model") or {}
        missing_tables, missing_fields = await self._resolve_data_model(
            org_id, manifest, eid_map, phys_map,
        )

        if missing_tables or missing_fields:
            target_version = await DataModelService(self.db).latest_version_number(org_id)
            source_version = manifest.get("version_number")
            parts = []
            if missing_tables:
                parts.append(
                    f"it needs {_and_list(missing_tables)}, which "
                    + ("is" if len(missing_tables) == 1 else "are")
                    + " not in this organisation"
                )
            if missing_fields:
                parts.append(f"it needs the field(s) {_and_list(missing_fields)}")
            where = (
                f"This organisation's data model is at version {target_version}"
                if target_version else "This organisation has no published data model"
            )
            against = (
                f"; the app was exported against version {source_version}."
                if source_version else "."
            )
            raise PikeException(
                code="DATA_MODEL_MISMATCH",
                message=(
                    f"This app cannot be imported here: {'; and '.join(parts)}. "
                    f"{where}{against} Import the matching data model bundle "
                    "first, then import the app."
                ),
                status_code=409,
            )

        # Bound cleanly — now say whether it bound to the model it expected.
        source_version = manifest.get("version_number")
        source_fp = manifest.get("fingerprint")
        if source_fp and source_fp != await DataModelService(self.db).fingerprint(org_id):
            target_version = await DataModelService(self.db).latest_version_number(org_id)
            self._issue(
                "data_model_differs", "data model",
                f"Every table this app needs was found, but this organisation's "
                f"data model (version {target_version or 'unpublished'}) is not the "
                f"one the app was exported against (version "
                f"{source_version or 'unpublished'}). The app will work, but "
                "columns added since may not be reflected in its pages.",
            )

    async def _resolve_data_model(
        self, org_id: str, manifest: dict,
        eid_map: dict[str, str], phys_map: dict[str, str],
    ) -> tuple[list[str], list[str]]:
        """Match every manifest table and field to one in `org_id`, filling the
        two maps and returning what would not bind.

        Separate from `_bind_data_model` so `import_plan` can run exactly the
        matching the import will run — against throwaway maps — and report the
        refusal BEFORE an admin confirms it. A preview computed any other way
        is a preview that can disagree with the thing it previews.
        """
        org_tables = (await self.db.execute(
            select(Table).where(Table.org_id == org_id)
        )).scalars().all()
        by_name = {(t.name or "").strip().lower(): t for t in org_tables}

        fields_by_table: dict[str, dict[str, Field]] = {}
        if org_tables:
            for f in (await self.db.execute(
                select(Field).where(Field.table_id.in_([t.id for t in org_tables]))
            )).scalars().all():
                fields_by_table.setdefault(f.table_id, {})[(f.name or "").strip().lower()] = f

        missing_tables: list[str] = []
        missing_fields: list[str] = []
        for td in manifest.get("tables") or []:
            target = by_name.get((td.get("name") or "").strip().lower())
            if target is None:
                missing_tables.append(td.get("name") or "(unnamed)")
                continue
            eid_map[td["_eid"]] = target.id
            if td.get("_physical"):
                phys_map[td["_physical"]] = target.physical_table_name
            have = fields_by_table.get(target.id, {})
            for fd in td.get("fields") or []:
                match = have.get((fd.get("name") or "").strip().lower())
                if match is None:
                    missing_fields.append(f"{target.name}.{fd.get('name')}")
                else:
                    eid_map[fd["_eid"]] = match.id
        return missing_tables, missing_fields

    async def import_app(
        self,
        org_id: str,
        bundle: dict,
        creator_user_id: str,
        engine: AsyncEngine | None = None,
        *,
        app_name_override: str | None = None,
        data_db: AsyncSession | None = None,
        model_bundle: dict | None = None,
        model_record_mode: str = "upsert",
    ) -> App:
        """Import a bundle into `org_id`, undoing its DDL if it fails.

        `model_bundle` (app promotion): a data model bundle applied in the SAME
        transaction, right after the app row exists and before the bind — so
        the model and the app land together or not at all.

        The compensating drop is the point of this wrapper. Every `*_safe` DDL
        helper commits on its own connection, so `self.db.rollback()` removes
        the `tables`/`fields` rows but leaves the real tables and columns in
        the org schema. Left there they are invisible orphans that the next
        import's `CREATE TABLE IF NOT EXISTS` silently adopts, stale rows and
        all. A 2.0 app bundle creates no tables of its own, but the 1.x shim
        lands a data model through this same wrapper, so the compensation is
        still load-bearing.
        """
        try:
            return await self._import_app_inner(
                org_id, bundle, creator_user_id, engine,
                app_name_override=app_name_override, data_db=data_db,
                model_bundle=model_bundle, model_record_mode=model_record_mode,
            )
        except Exception:
            await self.db.rollback()
            await self._rollback_physical(engine)
            raise

    async def _import_app_inner(
        self,
        org_id: str,
        bundle: dict,
        creator_user_id: str,
        engine: AsyncEngine | None = None,
        *,
        app_name_override: str | None = None,
        data_db: AsyncSession | None = None,
        model_bundle: dict | None = None,
        model_record_mode: str = "upsert",
    ) -> App:
        """Import a bundle into `org_id`.

        Name policy:
          - If `app_name_override` is provided (user-typed in the Import
            modal), use it verbatim and reject with APP_NAME_DUPLICATE if
            another app in this org already has the same name (case-
            insensitive). No auto-renaming.
          - When it is omitted, fall back to the tolerant auto-derivation
            (`<clean> (imported)`) so plain "click Import" still works.

        Schema: there is no choice to make. Tables always land in the target
        org's schema; the bundle's own `db_schema` is informational only.
        """
        # Validate bundle
        if bundle.get("pike_export_version") not in _SUPPORTED_BUNDLE_VERSIONS:
            raise ValueError("Unsupported export version")

        record_db = data_db or self.db
        await self._load_runtime_ids(org_id)
        eid_map: dict[str, str] = {}  # old_id → new_id
        # old physical table name → new one, for the SQL strings in views,
        # lookups and rules that name physical tables directly.
        phys_map: dict[str, str] = {}

        def new_mapped(old_id: str | None) -> str | None:
            if not old_id:
                return None
            nid = _new_id()
            eid_map[old_id] = nid
            return nid

        def resolve(old_id: str | None) -> str | None:
            if not old_id:
                return None
            return eid_map.get(old_id)

        # ── App ────────────────────────────────────────────────────────────────
        app_data = bundle["app"]
        # Strip any trailing `(imported)` markers from the source name so a
        # second/third re-import doesn't keep accumulating them in the
        # display name OR the schema slug. The new app still gets a single
        # `(imported)` suffix on its display name to mark it as a copy
        # (unless the user supplied an explicit override).
        clean_base_name = _strip_imported_suffix(app_data["name"])

        new_app_id = _new_id()

        # ── Effective app name ───────────────────────────────────────────────
        # User-typed override → strict per-org dedup, fail on conflict.
        # No override → tolerant default (`<clean> (imported)`); duplicates in
        # the org are allowed since the user didn't explicitly pick this name.
        if app_name_override is not None and app_name_override.strip():
            new_app_name = app_name_override.strip()
            dup_app = (await self.db.execute(
                select(App.id).where(
                    App.org_id == org_id,
                    func.lower(App.name) == new_app_name.lower(),
                ).limit(1)
            )).scalar_one_or_none()
            if dup_app:
                raise PikeException(
                    code="APP_NAME_DUPLICATE",
                    message="An app with this name already exists in this organization.",
                    status_code=409,
                )
        else:
            new_app_name = f"{clean_base_name} (imported)"

        # ── Target schema ────────────────────────────────────────────────────
        # No choice to make: the imported app's tables go into the destination
        # org's schema alongside every other app in that org. The bundle's own
        # `db_schema` is the SOURCE org/app schema — logged for diagnostics,
        # never reused, since it may belong to a different org (or this one).
        app_schema = await OrgService(self.db).ensure_org_schema(org_id)

        logger.info(
            "import_app_schema_resolved",
            bundle_schema=app_data.get("db_schema"),
            resolved_schema=app_schema,
        )

        app = App(
            id=new_app_id,
            org_id=org_id,
            name=new_app_name,
            # Keep the source's lineage so later promotions recognise this as
            # the same app; fall back to a fresh one if the org already has an
            # app of that lineage (an explicit "create a copy").
            lineage_id=await self._free_lineage(org_id, app_data.get("lineage_id")) or new_app_id,
            description=app_data.get("description"),
            icon=app_data.get("icon"),
            icon_color=app_data.get("icon_color"),
            status="draft",
            created_by=creator_user_id,
            config=app_data.get("config") or {},
            designer_canvas=app_data.get("designer_canvas"),
        )
        self.db.add(app)
        await self.db.flush()

        # The org schema normally already exists and is committed. But if
        # `ensure_org_schema` just created it, that CREATE SCHEMA is still
        # sitting uncommitted on the ORM session — and the
        # `create_physical_table_safe` calls below open their OWN connections,
        # which would not see it. Probe from a fresh connection and, only if
        # it's genuinely invisible, create+commit it there.
        if engine:
            async def _visible() -> bool:
                async with engine.connect() as _conn:
                    return bool((await _conn.execute(
                        text("SELECT 1 FROM information_schema.schemata WHERE schema_name = :s"),
                        {"s": app_schema},
                    )).scalar_one_or_none())

            if not await _visible():
                await ProvisioningService.create_schema_safe(engine, app_schema)
                if not await _visible():
                    raise ValueError(
                        f"Import failed: schema '{app_schema}' was not visible after CREATE SCHEMA. "
                        f"This usually means the backend is running stale code — restart uvicorn (`make run`) and retry. "
                        f"If it persists, check that the DB user has CREATE on this database."
                    )

        # A 1.x file still carries the org's schema inside it. Land that half
        # first — converging onto whatever this org already has — so the bind
        # below has something to resolve against. A 2.0 bundle passes straight
        # through; the model arrived separately, or it did not and the bind says
        # so by name.
        if model_bundle is not None:
            await self._apply_promoted_model(
                org_id, model_bundle, app.id, creator_user_id,
                engine=engine, data_db=record_db, record_mode=model_record_mode,
            )
        bundle = await self._absorb_legacy_model(
            org_id, bundle, app.id, creator_user_id, engine=engine, data_db=record_db,
        )

        # ── Bind the data model ──────────────────────────────────────
        # A 2.0 bundle creates nothing here. It names the tables and fields its
        # artifacts use and resolves them against what the org already holds,
        # filling the same two maps the old creation code filled: `eid_map`
        # (source table/field eid → target id) and `phys_map` (source physical
        # name → the target's). Nothing downstream can tell a bound table from
        # one that had just been created, which is what let ~300 lines of table
        # reconciliation — and the create-vs-sync divergence that lived in the
        # gap between two near-identical copies of it — be deleted outright.
        await self._bind_data_model(org_id, bundle, eid_map, phys_map)

        # Files the source app had uploaded but never linked into a record cell.
        # The linked ones arrived with the data model, alongside the rows that
        # reference them — a 2.0 app bundle carries no records to remap.
        #
        # The old→new map joins `eid_map` so that every artifact loop below
        # repoints its file references for free: `_remap_json` rewrites both
        # bare ids and `pikeblob:` refs, and `_remap_ids_in_text` catches ids
        # embedded in a custom page's js. Discarding this map is what used to
        # leave a workflow's `generate_document` template naming a file in the
        # app it was exported from.
        att_map = await self._import_attachments(app.id, bundle, eid_map, record_db)
        self._report_unmapped_blob_refs(bundle, att_map)
        eid_map.update(att_map)
        records_loaded = 0

        # ── Views ──────────────────────────────────────────────────────────────
        for v_data in bundle.get("views", []):
            old_v_id = v_data["_eid"]
            new_v_id = new_mapped(old_v_id)
            self.db.add(View(
                id=new_v_id,
                app_id=app.id,
                name=v_data["name"],
                # The query names physical tables. Left verbatim it points at
                # the SOURCE org's schema and quietly returns nothing.
                sql_query=self._sql_for_target(
                    v_data["sql_query"], phys_map, "view_sql_unresolved", v_data["name"]
                ),
            ))
        await self.db.flush()

        # ── Lookups ────────────────────────────────────────────────────────────
        for lk_data in bundle.get("lookups", []):
            old_lk_id = lk_data["_eid"]
            new_lk_id = new_mapped(old_lk_id)
            self.db.add(Lookup(
                id=new_lk_id,
                app_id=app.id,
                org_id=app.org_id,
                name=lk_data["name"],
                description=lk_data.get("description"),
                lookup_type=lk_data["lookup_type"],
                options=lk_data.get("options"),
                sql_query=self._sql_for_target(
                    lk_data.get("sql_query"), phys_map, "lookup_sql_unresolved", lk_data["name"]
                ),
                value_field=lk_data.get("value_field"),
                label_field=lk_data.get("label_field"),
                columns=lk_data.get("columns"),
            ))
        await self.db.flush()

        # ── Remap lookup-field formula values ─────────────────────────────────
        # A `field_type='lookup'` field keeps the lookup's id in its `formula`
        # column. The field belongs to the data model, the lookup belongs to
        # this app — so the target's field still points at the SOURCE install's
        # lookup id until this rewrites it onto the row just created. Fields
        # whose source lookup wasn't in the bundle (orphan) are left as-is so
        # the corruption is visible.
        await _remap_link_lookups(self.db, bundle, eid_map)
        for tbl_data in (bundle.get("data_model") or {}).get("tables") or []:
            for fld_data in tbl_data.get("fields", []):
                if fld_data.get("field_type") != "lookup":
                    continue
                old_lookup_id = fld_data.get("formula")
                if not old_lookup_id:
                    continue
                new_fld_id = eid_map.get(fld_data["_eid"])
                new_lookup_id = eid_map.get(old_lookup_id)
                if new_fld_id and new_lookup_id:
                    await self.db.execute(
                        text("UPDATE fields SET formula = :f WHERE id = :id"),
                        {"f": new_lookup_id, "id": new_fld_id},
                    )

        # ── Saved views ───────────────────────────────────────────────────────
        # Restore column visibility, ordering, filters, sort, and the
        # `is_default` flag. `config.col_order` holds FIELD ids — remapped via
        # `eid_map`. `hidden_cols`/`sort_col`/`filters` are keyed by column NAMES
        # so they migrate as-is. Done here, after lookups and after the bind, so
        # every id remapping is available.
        for sv_data in bundle.get("saved_views", []) or []:
            new_tbl_id = eid_map.get(sv_data.get("_table_eid") or "")
            if not new_tbl_id:
                continue
            cfg = dict(sv_data.get("config") or {})
            old_col_order = cfg.get("col_order") or []
            if old_col_order:
                cfg["col_order"] = [
                    eid_map[old_fid] for old_fid in old_col_order
                    if old_fid in eid_map
                ]
            self.db.add(TableSavedView(
                id=_new_id(),
                table_id=new_tbl_id,
                app_id=app.id,
                name=sv_data.get("name") or "Saved view",
                config=cfg,
                is_default=bool(sv_data.get("is_default")),
                created_by=creator_user_id,
            ))
        await self.db.flush()

        # ── Pre-map data-grid ids ──────────────────────────────────────────────
        # Data-grid ROWS are created later (after tables + lookups exist), but
        # forms, reports and dashboards can reference a data grid BY ID inside
        # their JSON — most importantly a dashboard page's `data_grid` widget
        # carries the grid id in `source_id`. Register the new grid ids now so
        # the `_remap_json` passes below rewrite those references to the new
        # grid. Without this, an imported page points at the SOURCE app's
        # (non-existent) grid id and the grid widget renders blank / errors.
        for dg_data in bundle.get("data_grids", []):
            new_mapped(dg_data["_eid"])

        # ── Pre-map section ids ────────────────────────────────────────────────
        # Section ROWS are created below, but a dashboard page's `section` widget
        # references the section id inside layout JSON (config.section_id). Register
        # the new ids now so the `_remap_json` pass on dashboard layout rewrites
        # those references to the imported section.
        for s_data in bundle.get("sections", []):
            new_mapped(s_data["_eid"])

        # ── Pre-map dashboard (page) ids ───────────────────────────────────────
        # Dashboard ROWS are created later, but forms (`success_config`), reports
        # and other pages' layouts (link widget `config.target_dashboard_id`) can
        # reference a page BY ID — including pages that appear LATER in the
        # bundle. Register the new ids now so every `_remap_json` pass below
        # rewrites those references; otherwise a forward reference keeps the
        # SOURCE app's page id and the clone silently edits the original app.
        for d_data in bundle.get("dashboards", []):
            new_mapped(d_data["_eid"])

        # ── Pre-map tool / MCP / agent ids ─────────────────────────────────────
        # Their ROWS are created near the end, but a workflow step's
        # `action_config.agent_id` / `tool_id` (and the flow_graph copy the
        # builder reads, plus page agent-widgets) reference them BY ID. Register
        # the new ids now so the `_remap_json` passes below rewrite those
        # references; otherwise an imported Agent node keeps the SOURCE app's
        # agent id — the builder shows it as "Just an LLM" and the step fails
        # at run time.
        for t_data in bundle.get("tools", []):
            new_mapped(t_data["_eid"])
        for m_data in bundle.get("mcp_servers", []):
            new_mapped(m_data["_eid"])
        for a_data in bundle.get("agents", []):
            new_mapped(a_data["_eid"])

        # ── Pre-map workflow ids ───────────────────────────────────────────────
        # Workflow ROWS are created after pages, sections and forms, but those
        # reference workflows BY ID — an action button's `config.workflow_id`,
        # a section or custom page's JS calling a workflow, a form's on-submit
        # run. Without this the remap passes below leave the SOURCE app's
        # workflow ids in place, and every such button points at a workflow
        # that doesn't exist here.
        for wf_data in bundle.get("workflows", []):
            new_mapped(wf_data["_eid"])

        # ── Sections ───────────────────────────────────────────────────────────
        for s_data in bundle.get("sections", []):
            # Id was pre-mapped above so dashboard `section` widgets resolve to it
            # — reuse it rather than minting a second, divergent id.
            self.db.add(Section(
                id=eid_map.get(s_data["_eid"]) or new_mapped(s_data["_eid"]),
                app_id=app.id,
                name=s_data["name"],
                description=s_data.get("description"),
                content=_remap_custom_content(s_data.get("content"), eid_map),
                # The snapshot the published portal serves. Dropping it is why
                # an imported copy of a live app used to render an empty portal.
                published_content=_remap_custom_content(
                    s_data.get("published_content"), eid_map
                ),
                display_order=s_data.get("display_order", 0),
            ))
        await self.db.flush()

        # ── Forms ──────────────────────────────────────────────────────────────
        for f_data in bundle.get("forms", []):
            old_f_id = f_data["_eid"]
            new_f_id = new_mapped(old_f_id)
            new_tbl_id = eid_map.get(f_data["_table_eid"])
            if not new_tbl_id:
                continue

            form = Form(
                id=new_f_id,
                app_id=app.id,
                table_id=new_tbl_id,
                name=f_data["name"],
                description=f_data.get("description"),
                is_public=f_data.get("is_public", False),
                steps_config=_remap_json(f_data.get("steps_config"), eid_map),
                success_config=_remap_json(f_data.get("success_config"), eid_map),
                child_sections=_remap_json(f_data.get("child_sections"), eid_map),
                layout_config=f_data.get("layout_config"),
                data_grid_attachments=await self._import_grid_attachments(
                    f_data.get("data_grid_attachments"), eid_map,
                ),
            )
            self.db.add(form)
            await self.db.flush()

            for ff_data in f_data.get("form_fields", []):
                old_ff_id = ff_data["_eid"]
                new_ff_id = new_mapped(old_ff_id)
                new_fld_id = eid_map.get(ff_data["_field_eid"])
                if not new_fld_id:
                    continue
                self.db.add(FormField(
                    id=new_ff_id,
                    form_id=new_f_id,
                    field_id=new_fld_id,
                    display_order=ff_data.get("display_order", 0),
                    is_required=ff_data.get("is_required", False),
                    label=ff_data.get("label"),
                    col_span=ff_data.get("col_span", 2),
                    field_type_override=ff_data.get("field_type_override"),
                    visibility_condition=_remap_json(ff_data.get("visibility_condition"), eid_map),
                    step_number=ff_data.get("step_number", 0),
                    validation_rules=ff_data.get("validation_rules"),
                ))
            await self.db.flush()

        # ── Reports ────────────────────────────────────────────────────────────
        for r_data in bundle.get("reports", []):
            old_r_id = r_data["_eid"]
            new_r_id = new_mapped(old_r_id)
            new_tbl_id = eid_map.get(r_data.get("_table_eid") or "")
            new_view_id = eid_map.get(r_data.get("_view_eid") or "")
            self.db.add(Report(
                id=new_r_id,
                app_id=app.id,
                table_id=new_tbl_id,
                view_id=new_view_id,
                name=r_data["name"],
                report_type=r_data["report_type"],
                config=_remap_json(r_data.get("config") or {}, eid_map),
                published_config=_remap_json(r_data.get("published_config"), eid_map),
            ))
        await self.db.flush()

        # ── Dashboards ─────────────────────────────────────────────────────────
        for d_data in bundle.get("dashboards", []):
            old_d_id = d_data["_eid"]
            # Id was pre-mapped above so cross-page references resolve to it —
            # reuse it rather than minting a second, divergent id (which would
            # overwrite the map entry forms/reports were already remapped with).
            new_d_id = eid_map.get(old_d_id) or new_mapped(old_d_id)
            self.db.add(Dashboard(
                id=new_d_id,
                app_id=app.id,
                name=d_data["name"],
                description=d_data.get("description"),
                # Strip org-scoped runtime_id from agent-widget configs (not portable).
                layout=self._bind_runtimes(_remap_json(d_data.get("layout") or {}, eid_map)),
                # The published snapshot, through the same remap as the draft.
                # Without it the imported app's portal is blank while the
                # builder looks complete.
                published_layout=self._bind_runtimes(_remap_json(d_data.get("published_layout"), eid_map)
                ),
                display_order=d_data.get("display_order", 0),
                page_kind=d_data.get("page_kind", "standard"),
                # Custom (AI) pages: carry the HTML/CSS/JS. Remap any embedded ids,
                # including ones inside the js/html code strings.
                custom_content=_remap_custom_content(d_data.get("custom_content"), eid_map),
                published_custom_content=_remap_custom_content(
                    d_data.get("published_custom_content"), eid_map
                ),
            ))
        await self.db.flush()

        # ── Workflows ──────────────────────────────────────────────────────────
        for wf_data in bundle.get("workflows", []):
            old_wf_id = wf_data["_eid"]
            # Pre-mapped above — reuse, don't mint a divergent second id.
            new_wf_id = eid_map.get(old_wf_id) or new_mapped(old_wf_id)
            new_tbl_id = eid_map.get(wf_data.get("_table_eid") or "")

            # Pre-map all step IDs so next_step_id / branches can be resolved
            step_eid_map: dict[str, str] = {}
            for s_data in wf_data.get("steps", []):
                old_s_id = s_data["_eid"]
                new_s_id = _new_id()
                step_eid_map[old_s_id] = new_s_id
                eid_map[old_s_id] = new_s_id

            merged_map = {**eid_map, **step_eid_map}

            wf = Workflow(
                id=new_wf_id,
                app_id=app.id,
                name=wf_data["name"],
                description=wf_data.get("description"),
                table_id=new_tbl_id,
                is_active=False,  # import disabled by default
                trigger_type=wf_data["trigger_type"],
                trigger_config=_remap_json(wf_data.get("trigger_config") or {}, merged_map),
                cron_expression=wf_data.get("cron_expression"),
                # Strip org-scoped runtime_id from Tool/Agent node configs (not portable).
                flow_graph=self._bind_runtimes(_remap_json(wf_data.get("flow_graph"), merged_map)),
            )
            self.db.add(wf)
            await self.db.flush()

            for s_data in wf_data.get("steps", []):
                new_s_id = step_eid_map[s_data["_eid"]]
                self.db.add(WorkflowStep(
                    id=new_s_id,
                    workflow_id=new_wf_id,
                    node_type=s_data["node_type"],
                    label=s_data.get("label"),
                    action_type=s_data.get("action_type"),
                    action_config=self._bind_runtimes(_remap_json(s_data.get("action_config") or {}, merged_map)),
                    next_step_id=merged_map.get(s_data.get("next_step_id") or ""),
                    branches=_remap_json(s_data.get("branches"), merged_map),
                    loop_config=_remap_json(s_data.get("loop_config"), merged_map),
                    position_x=s_data.get("position_x", 0),
                    position_y=s_data.get("position_y", 0),
                ))
            await self.db.flush()

        # Second pass once every workflow id is mapped (depends_on may point
        # at a workflow later in the bundle).
        await self._recreate_workflow_triggers(bundle, eid_map, new_mapped)

        # ── Roles ──────────────────────────────────────────────────────────────
        role_repo = RoleRepository(self.db)
        # The three built-ins are seeded fresh for the new app — their ids are
        # not portable, and the creator's membership has to point at this app's
        # Admin. But the SOURCE app's built-ins can carry customised grants,
        # field permissions and row filters, so once seeded we match them back
        # up BY NAME and apply the bundle's permissions to them too. (Skipping
        # that is what used to silently open up — or lock down — an imported
        # app relative to the one it was copied from.)
        builtin_defs = [
            {"name": "Admin", "description": "Full access — schema changes, publish, manage members, configure roles and workflows."},
            {"name": "Contributor", "description": "View + create/edit/delete records, submit forms. Cannot modify app schema or settings."},
            {"name": "Viewer", "description": "Read records, view reports and dashboards. Cannot create, edit, or delete anything."},
        ]
        admin_role = None
        builtin_by_name: dict[str, Role] = {}
        for bd in builtin_defs:
            role = await role_repo.create(app_id=app.id, name=bd["name"], description=bd["description"], is_builtin=True)
            builtin_by_name[bd["name"]] = role
            if bd["name"] == "Admin":
                admin_role = role

        # Add creator as Admin
        if admin_role:
            membership_repo = AppMembershipRepository(self.db)
            await membership_repo.create(app_id=app.id, user_id=creator_user_id, role_id=admin_role.id)

        imported_roles: list[Role] = list(builtin_by_name.values())
        for r_data in bundle.get("roles", []):
            if r_data.get("is_builtin"):
                # Reuse the seeded built-in of the same name rather than making
                # a second "Admin". A built-in name we do not seed (an older or
                # newer platform version) still comes across, as a built-in.
                role = builtin_by_name.get(r_data["name"])
                if role is None:
                    role = Role(
                        id=new_mapped(r_data["_eid"]), app_id=app.id,
                        name=r_data["name"], description=r_data.get("description"),
                        is_builtin=True,
                    )
                    self.db.add(role)
                    await self.db.flush()
                    imported_roles.append(role)
                new_r_id = role.id
                # Point any grant/permission reference at the seeded role.
                eid_map[r_data["_eid"]] = new_r_id
            else:
                new_r_id = new_mapped(r_data["_eid"])
                role = Role(
                    id=new_r_id,
                    app_id=app.id,
                    name=r_data["name"],
                    description=r_data.get("description"),
                    is_builtin=False,
                )
                self.db.add(role)
                await self.db.flush()
                imported_roles.append(role)

            for g_data in r_data.get("permission_grants", []):
                res_id = g_data.get("resource_id")
                self.db.add(PermissionGrant(
                    id=_new_id(),
                    role_id=new_r_id,
                    resource_type=g_data["resource_type"],
                    resource_id=eid_map.get(res_id) if res_id else None,
                    action=g_data["action"],
                    allowed=g_data["allowed"],
                ))

            for fp_data in r_data.get("field_permissions", []):
                new_fld_id = eid_map.get(fp_data.get("_field_eid") or "")
                if not new_fld_id:
                    continue
                self.db.add(FieldPermission(
                    id=_new_id(),
                    role_id=new_r_id,
                    field_id=new_fld_id,
                    is_hidden=fp_data.get("is_hidden", False),
                    is_readonly=fp_data.get("is_readonly", False),
                ))

            for rs_data in r_data.get("row_security_filters", []):
                new_tbl_id = eid_map.get(rs_data.get("_table_eid") or "")
                if not new_tbl_id:
                    continue
                self.db.add(RowSecurityFilter(
                    id=_new_id(),
                    role_id=new_r_id,
                    table_id=new_tbl_id,
                    filter_expr=_remap_json(rs_data.get("filter_expr"), eid_map),
                ))

            await self.db.flush()

        # The system "Roles" lookup is derived from the role rows, not exported
        # with them — `app_service.create_app` builds it on the interactive
        # path. Without this call every form field bound to it is empty.
        try:
            await LookupService(self.db).rebuild_roles_lookup(app.id, imported_roles)
        except Exception as exc:  # noqa: BLE001 — a missing lookup must not fail the import
            self._issue("roles_lookup_failed", "Roles", str(exc))

        # ── Data grids (PITAI-308) ───────────────────────────────────────────
        for dg_data in bundle.get("data_grids", []):
            # Id was pre-mapped (before forms/reports/dashboards) so their JSON
            # references to this grid resolve to the new id — reuse it rather
            # than minting a second one that would diverge from those refs.
            new_dg_id = eid_map.get(dg_data["_eid"]) or new_mapped(dg_data["_eid"])
            new_tbl_id = eid_map.get(dg_data.get("_table_eid") or "")
            if not new_tbl_id:
                continue
            self.db.add(DataGrid(
                id=new_dg_id,
                app_id=app.id,
                table_id=new_tbl_id,
                default_view_id=eid_map.get(dg_data.get("_default_view_eid") or ""),
                name=dg_data["name"],
                description=dg_data.get("description"),
                # column_overrides reference column NAMES + lookup/form ids;
                # remap any embedded ids (lookup_id, linked_form_id) via eid_map.
                column_overrides=_remap_json(dg_data.get("column_overrides") or {}, eid_map),
                is_editable=dg_data.get("is_editable", True),
                save_mode=dg_data.get("save_mode", "cell"),
                # Absent in bundles exported before these settings existed —
                # those grids come back with the chrome off, which is the
                # default for a new grid too.
                freeze_first_column=dg_data.get("freeze_first_column", False),
                show_totals_row=dg_data.get("show_totals_row", False),
            ))
        await self.db.flush()

        # ── Tools (PITAI-308) ─────────────────────────────────────────────────
        for t_data in bundle.get("tools", []):
            # Id was pre-mapped above so workflow Tool nodes resolve to it —
            # reuse it rather than minting a second, divergent id.
            new_tool_id = eid_map.get(t_data["_eid"]) or new_mapped(t_data["_eid"])
            self.db.add(Tool(
                id=new_tool_id,
                app_id=app.id,
                is_system=False,
                name=t_data["name"],
                description=t_data.get("description"),
                code=t_data.get("code") or "",
                input_schema=t_data.get("input_schema"),
            ))
        await self.db.flush()

        # ── MCP servers (PITAI-308) ───────────────────────────────────────────
        for m_data in bundle.get("mcp_servers", []):
            new_mcp_id = eid_map.get(m_data["_eid"]) or new_mapped(m_data["_eid"])
            self.db.add(McpServer(
                id=new_mcp_id,
                app_id=app.id,
                name=m_data["name"],
                url=m_data["url"],
                description=m_data.get("description"),
                secret_name=m_data.get("secret_name"),
                allowed_tools=m_data.get("allowed_tools"),
                created_by_user_id=creator_user_id,
            ))
        await self.db.flush()

        # ── Knowledge bases ───────────────────────────────────────────────────
        # Before the agents, because an agent's KB allow-list is resolved out of
        # `eid_map` and these are what put the KB ids in it.
        await self._import_knowledge_bases(app, bundle, eid_map, record_db)

        # ── Agents (PITAI-308) + tool / mcp attachments ───────────────────────
        # System tools (not in the bundle) are re-linked by name against the
        # target's platform tools.
        sys_tools_by_name = {
            t.name: t.id for t in (await self.db.execute(
                select(Tool).where(Tool.is_system == True)  # noqa: E712
            )).scalars().all()
        }
        for a_data in bundle.get("agents", []):
            # Id was pre-mapped above so workflow Agent nodes resolve to it —
            # reuse it rather than minting a second, divergent id.
            new_agent_id = eid_map.get(a_data["_eid"]) or new_mapped(a_data["_eid"])
            self.db.add(Agent(
                id=new_agent_id,
                app_id=app.id,
                is_system=False,
                name=a_data["name"],
                description=a_data.get("description"),
                system_prompt=a_data.get("system_prompt"),
                model=a_data.get("model") or "claude-haiku-4-5-20251001",
                max_tokens=a_data.get("max_tokens", 2048),
            ))
            await self.db.flush()
            for at_data in a_data.get("tools", []):
                tool_id = eid_map.get(at_data.get("_tool_eid") or "")
                if not tool_id and at_data.get("is_system"):
                    tool_id = sys_tools_by_name.get(at_data.get("tool_name") or "")
                if not tool_id:
                    continue  # unresolved (system tool missing in target) — skip link
                self.db.add(AgentTool(
                    agent_id=new_agent_id, tool_id=tool_id,
                    sort_order=at_data.get("sort_order", 0),
                ))
            for am_data in a_data.get("mcp_servers", []):
                mcp_id = eid_map.get(am_data.get("_mcp_eid") or "")
                if mcp_id:
                    self.db.add(AgentMcpServer(agent_id=new_agent_id, mcp_server_id=mcp_id))
            # An allow-list: no rows means "every KB in the app", so an agent
            # that exported unrestricted must import unrestricted. Only links
            # the bundle actually carried are written — never a default.
            for akb_data in a_data.get("knowledge_bases", []):
                kb_id = eid_map.get(akb_data.get("_kb_eid") or "")
                if kb_id:
                    self.db.add(AgentKnowledgeBase(
                        agent_id=new_agent_id, knowledge_base_id=kb_id,
                    ))
        await self.db.flush()

        # ── Rules (PITAI-308) + bindings ──────────────────────────────────────
        # Imported last so every binding target (form fields, grid columns,
        # workflow steps, tables) already exists in eid_map. grid_column
        # bindings key off the column NAME, so they migrate as-is.
        for rule_data in bundle.get("rules", []):
            new_rule_id = new_mapped(rule_data["_eid"])
            self.db.add(Rule(
                id=new_rule_id,
                app_id=app.id,
                table_id=eid_map.get(rule_data.get("_table_eid") or ""),
                name=rule_data["name"],
                description=rule_data.get("description"),
                kind=rule_data.get("kind", "validation"),
                severity=rule_data.get("severity", "error"),
                # Raw SQL names the SOURCE schema and physical table base, which
                # mean nothing here — repoint both at the tables this import made.
                predicate_sql=self._sql_for_target(
                    rule_data.get("predicate_sql") or "", phys_map,
                    "rule_predicate_sql", rule_data["name"],
                ) or "",
                default_value_template=rule_data.get("default_value_template"),
                predicate_json=_remap_json(rule_data.get("predicate_json"), eid_map),
                formula_expression=rule_data.get("formula_expression"),
                condition_json=_remap_json(rule_data.get("condition_json"), eid_map),
                default_set_json=_remap_json(rule_data.get("default_set_json"), eid_map),
                targets_json=_remap_json(rule_data.get("targets_json"), eid_map),
                formula_sql=self._sql_for_target(
                    rule_data.get("formula_sql"), phys_map,
                    "rule_formula_sql", rule_data["name"],
                ),
                formula_set_json=_remap_json(rule_data.get("formula_set_json"), eid_map),
                structured_predicate_json=_remap_json(rule_data.get("structured_predicate_json"), eid_map),
                folder=rule_data.get("folder"),
                error_message_template=rule_data.get("error_message_template"),
                params_schema=rule_data.get("params_schema"),
            ))
            await self.db.flush()
            for b_data in rule_data.get("bindings", []):
                scope = b_data["scope"]
                old_scope_id = b_data.get("scope_id") or ""
                # grid_column scope_id is a column name — keep verbatim. Other
                # scopes are ids → remap (fall back to original if not found).
                scope_id = old_scope_id if scope == "grid_column" else eid_map.get(old_scope_id, old_scope_id)
                self.db.add(RuleBinding(
                    id=_new_id(),
                    rule_id=new_rule_id,
                    scope=scope,
                    scope_id=scope_id,
                    params=_remap_json(b_data.get("params"), eid_map),
                    sort_order=b_data.get("sort_order", 0),
                    fire_on=b_data.get("fire_on", "always"),
                    only_on_change=b_data.get("only_on_change", False),
                    disabled=b_data.get("disabled", False),
                ))
        await self.db.flush()

        # Everything the bundle carried should now be rows. Verify before the
        # audit event so a silent loss shows up in it (and in the UI result).
        await self._verify_derived_completeness(app.id, bundle)

        # An import creates an app out of nothing and can carry a whole org's
        # data with it — it belongs in the audit log next to APP_CREATED.
        # `emit_event` joins this transaction, so it commits with the import.
        await emit_event(
            db=self.db,
            org_id=org_id,
            event_category=EventCategory.ADMIN,
            event_type="APP_IMPORTED",
            actor_id=creator_user_id,
            app_id=app.id,
            resource_type="app",
            resource_id=app.id,
            after={
                "name": app.name,
                "source_name": (bundle.get("app") or {}).get("name"),
                "bundle_version": bundle.get("pike_export_version"),
                # Tables BOUND, not created — a 2.0 import makes none.
                "tables": len((bundle.get("data_model") or {}).get("tables") or []),
                "records": records_loaded,
                "issues": len(self.issues),
                "issue_list": self.issues[:50],
            },
        )

        # A new app has no version history, so there is nothing to gate against
        # — but it still adopts the source's number rather than starting at 1,
        # which is the whole point: importing version 4 into a fresh org gives
        # you version 4 there too. That also makes the app `published` rather
        # than `draft`; a copy of something that was published is published.
        await self._stamp_version(app, bundle, creator_user_id)

        await self.db.commit()
        return app

    # ── Update an existing app (full sync) ─────────────────────────────────────

    async def _free_lineage(self, org_id: str, lineage_id: str | None) -> str | None:
        """`lineage_id` if no app in `org_id` holds it yet, else None."""
        if not lineage_id:
            return None
        taken = (await self.db.execute(
            select(App.id).where(App.org_id == org_id, App.lineage_id == lineage_id).limit(1)
        )).first()
        return None if taken else lineage_id

    async def match_app(self, org_id: str, bundle: dict) -> tuple[App | None, str | None]:
        """The app in `org_id` this bundle represents, and how it was matched:
        ``"lineage"`` (the same app, promoted before — survives renames) or
        ``"name"`` (the legacy heuristic below)."""
        lineage = (bundle.get("app") or {}).get("lineage_id")
        if lineage:
            m = (await self.db.execute(
                select(App).where(App.org_id == org_id, App.lineage_id == lineage).limit(1)
            )).scalar_one_or_none()
            if m:
                return m, "lineage"
        m = await self._match_app_by_name(org_id, bundle)
        return (m, "name") if m else (None, None)

    async def find_matching_app(self, org_id: str, bundle: dict) -> App | None:
        return (await self.match_app(org_id, bundle))[0]

    async def _match_app_by_name(self, org_id: str, bundle: dict) -> App | None:
        """Find an existing app in `org_id` that this bundle likely represents,
        so an import can offer to UPDATE it instead of creating a duplicate.

        Match priority: (1) the source name, (2) the source name with a
        trailing `(imported)` (the suffix the first import added). Returns None
        when nothing matches.

        The bundle's `db_schema` used to be the strongest signal — it named the
        source app's own schema. Schemas are per-org now, so it identifies an
        org rather than an app and can no longer disambiguate.
        """
        app_data = bundle.get("app") or {}
        base = _strip_imported_suffix(app_data.get("name") or "")
        for candidate in ([base, f"{base} (imported)"] if base else []):
            m = (await self.db.execute(
                select(App).where(
                    App.org_id == org_id, func.lower(App.name) == candidate.lower()
                ).limit(1)
            )).scalar_one_or_none()
            if m:
                return m
        return None

    async def import_plan(
        self, org_id: str, manifest: dict, target_app_id: str | None = None,
        *, record_mode: str = "merge",
    ) -> dict:
        """What would an import of `manifest` do — before it does it.

        Computed from the manifest alone (no records, no blobs), by the same
        name matching the import itself uses — `_resolve_data_model` is shared
        with `_bind_data_model` — so the preview cannot disagree with what
        actually runs. With no `target_app_id` it answers only "is there an app
        this looks like", which is what the modal needs to offer Update.

        Since 2.0 the schema diff is gone. An app bundle no longer carries
        tables, columns, relationships or rows, so there is nothing to diff:
        the only schema question left is whether every table the app NAMES is
        already here, which is what `data_model` answers. That question is
        asked in both modes, because create mode is where a missing table is
        most likely and where the refusal is most expensive to discover late.
        """
        match = await self.find_matching_app(org_id, manifest)
        counts = manifest.get("counts") or {}
        out: dict = {
            "match": ({"id": match.id, "name": match.name} if match else None),
            "source_name": (manifest.get("app") or {}).get("name"),
            "bundle_version": manifest.get("pike_export_version"),
            # The source APP's version (`bundle_version` above is the FILE
            # format's). Filled in with the target's own version and the
            # verdict below once there is a target to compare against.
            "app_version": {
                "bundle": _bundle_version_number(manifest),
                "target": None,
                "blocked": False,
            },
            "export_options": manifest.get("export_options") or {},
            "attachments": {
                "count": counts.get("attachments", 0),
                "bytes": counts.get("attachment_bytes", 0),
                # Listed ≠ carried: a bundle exported without attachments
                # reports the source's totals but ships no files.
                "included": bool(manifest.get("attachments")),
            },
            "data_model": await self._data_model_plan(org_id, manifest),
            "knowledge_bases": _kb_plan(manifest),
        }
        out["records"] = {
            "mode": record_mode,
            # An app bundle has carried no rows since 2.0 — they travel with
            # the data model. `replace` is refused on arrival rather than read
            # as "empty every table", so say so while Update can still be
            # greyed out. A 1.x bundle still has its rows and is unaffected.
            "blocked": record_mode == "replace" and not out["data_model"]["legacy_bundle"],
        }
        if not target_app_id:
            # Create mode: every app artifact in the bundle is an insert, and
            # the schema it names is bound to what the org already has.
            out["mode"] = "create"
            out["replaced"] = {}
            out["preserved"] = []
            return out

        out["mode"] = "update"
        app = (await self.db.execute(
            select(App).where(App.id == target_app_id)
        )).scalar_one_or_none()
        if app is None or app.org_id != org_id:
            raise NotFoundError("Target app not found in this organization")

        # Say up front whether the import will be refused on its version, so
        # the modal can grey out Update instead of letting an admin confirm a
        # destructive sync that is going to 409 on arrival. Same comparison
        # `_assert_version_advances` makes, for the same reason `data_model`
        # above is computed by the same matching the import runs.
        incoming_version = out["app_version"]["bundle"]
        target_version = await AppVersionRepository(self.db).get_latest_version_number(app.id)
        out["app_version"]["target"] = target_version or None
        out["app_version"]["blocked"] = bool(
            incoming_version and target_version and target_version >= incoming_version
        )

        # Everything below is wiped and rebuilt from the bundle, unconditionally.
        out["replaced"] = {
            "forms": len(manifest.get("forms", [])),
            "reports": len(manifest.get("reports", [])),
            "pages": len(manifest.get("dashboards", [])),
            "sections": len(manifest.get("sections", [])),
            "workflows": len(manifest.get("workflows", [])),
            "workflow_triggers": sum(
                len(w.get("triggers") or []) for w in manifest.get("workflows", [])
            ),
            "lookups": len(manifest.get("lookups", [])),
            "views": len(manifest.get("views", [])),
            "data_grids": len(manifest.get("data_grids", [])),
            "tools": len(manifest.get("tools", [])),
            "agents": len(manifest.get("agents", [])),
            "rules": len(manifest.get("rules", [])),
        }
        out["preserved"] = [
            # First, because it is the change people need to see: a sync used
            # to reconcile the schema and could drop a column.
            "tables, columns and records (the data model is imported separately)",
            "app memberships",
            # The target's existing version rows are never deleted — but a
            # versioned bundle appends one, so don't imply nothing changes.
            "app versions (a new one is added)" if incoming_version else "app versions",
            "built-in role rows",
            # Knowledge bases are converged, not replaced: existing documents
            # and their embeddings are never deleted by a sync, and a document
            # whose title is already here is left as it is.
            "existing knowledge base documents and embeddings",
            "integration credentials", "workflow secrets",
        ]
        return out

    async def _data_model_plan(self, org_id: str, manifest: dict) -> dict:
        """Can this bundle's schema references be satisfied by `org_id`?

        The one hard gate on an app import since 2.0, so it is answered in both
        create and update mode and before anything else is computed.

        A 1.0/1.1 bundle is the exception: it still carries its own tables and
        the shim lands them first, so nothing it names can be missing. Saying
        `blocked: true` for one would be a refusal that never happens.
        """
        legacy = manifest.get("pike_export_version") in _LEGACY_BUNDLE_VERSIONS
        md = manifest.get("data_model") or {}
        status = await DataModelService(self.db).status(org_id)

        if legacy:
            required = [td.get("name") for td in manifest.get("tables") or []]
            missing_tables: list[str] = []
            missing_fields: list[str] = []
        else:
            required = [td.get("name") for td in md.get("tables") or []]
            missing_tables, missing_fields = await self._resolve_data_model(
                org_id, md, {}, {},
            )

        source_fp = md.get("fingerprint")
        return {
            "legacy_bundle": legacy,
            "required": required,
            "bundle_version": md.get("version_number"),
            "target_version": status["version_number"],
            # Three-valued on purpose: None means the bundle carries no
            # fingerprint to compare (1.x, or an unpublished source), which is
            # not the same as "compared and differs".
            "fingerprint_matches": (
                None if not source_fp else source_fp == status["current_fingerprint"]
            ),
            "missing_tables": missing_tables,
            "missing_fields": missing_fields,
            "blocked": bool(missing_tables or missing_fields),
        }

    async def sync_app(
        self, target_app_id: str, bundle: dict, actor_id: str,
        engine: AsyncEngine | None = None,
        *, data_db: AsyncSession | None = None, record_mode: str = "merge",
        model_bundle: dict | None = None, model_record_mode: str = "upsert",
        workflow_policy: str = "off",
    ) -> App:
        """Full destructive sync of an existing app to match `bundle`.

        Destructive to the APP, never to the data model. All derived metadata
        (forms, reports, pages, workflows, lookups, data grids, tools, MCP
        servers, agents, rules, saved views) is wiped and recreated from the
        bundle; tables, columns and rows are bound to, not reconciled. Built-in
        roles and memberships are preserved; custom roles are upserted by name.

        `record_mode` only means anything for a 1.0/1.1 bundle, which still
        carries its rows and lands them through the compatibility shim:

        * **merge** (default) — additive. An existing row keeps the target's
          version; a row the source deleted stays.
        * **replace** — the tables end up mirroring the bundle: existing rows
          are overwritten column-for-column and rows absent from the bundle are
          DELETED. Refused for a 2.0 bundle, which has no rows to mirror.

        See `docs/export-import.md` for the full contract.
        """
        if record_mode not in ("merge", "replace"):
            raise ValueError("record_mode must be 'merge' or 'replace'")
        try:
            return await self._sync_app_inner(
                target_app_id, bundle, actor_id, engine,
                data_db=data_db, record_mode=record_mode,
                model_bundle=model_bundle, model_record_mode=model_record_mode,
                workflow_policy=workflow_policy,
            )
        except Exception:
            # Same compensation as import: the `*_safe` DDL helpers commit on
            # their own connections, so an ORM rollback alone would leave the
            # tables and columns this sync added standing with no metadata row.
            await self.db.rollback()
            await self._rollback_physical(engine)
            raise

    async def _sync_app_inner(
        self, target_app_id: str, bundle: dict, actor_id: str,
        engine: AsyncEngine | None = None,
        *, data_db: AsyncSession | None = None, record_mode: str = "merge",
        model_bundle: dict | None = None, model_record_mode: str = "upsert",
        workflow_policy: str = "off",
    ) -> App:
        # `replace` means "mirror the bundle's rows onto the target, deleting
        # what is not in it". A 2.0 bundle has no rows, so there is nothing
        # honest for it to mean — and the one reading of it that is mechanically
        # possible, emptying every table, is the opposite of what anyone asking
        # for it wants. A 1.x bundle still carries its rows, and they land
        # through the shim below, so there it keeps its old meaning.
        if record_mode == "replace" and bundle.get(
            "pike_export_version"
        ) not in _LEGACY_BUNDLE_VERSIONS:
            raise ValueError(
                "An app bundle no longer carries records, so 'replace' has "
                "nothing to mirror. Import the organisation's data model bundle "
                "in replace mode to overwrite rows, then sync the app."
            )

        app = (await self.db.execute(select(App).where(App.id == target_app_id))).scalar_one()
        # The target becomes "the same app" as the source from here on, so the
        # next promotion matches it by lineage even if one side is renamed.
        bundle_lineage = (bundle.get("app") or {}).get("lineage_id")
        if bundle_lineage and bundle_lineage != app.lineage_id and await self._free_lineage(app.org_id, bundle_lineage):
            app.lineage_id = bundle_lineage
        # Before anything is written: a sync that is not going to be allowed to
        # claim the bundle's version must not rewrite the target's pages first.
        await self._assert_version_advances(app, bundle)
        await OrgService(self.db).ensure_org_schema(app.org_id)
        # Attachments live on the org's shard; `self.db` is control.
        record_db = data_db or self.db
        await self._load_runtime_ids(app.org_id)
        eid_map: dict[str, str] = {}
        # source physical table name → the one it maps to in THIS org, so the
        # stored SQL of views/lookups/rules can be repointed (see _sql_for_target).
        phys_map: dict[str, str] = {}

        def new_mapped(old_id: str | None) -> str | None:
            if not old_id:
                return None
            nid = _new_id()
            eid_map[old_id] = nid
            return nid

        # A 1.x file still carries the schema inside it. Land that half first,
        # converging onto what the org already has, so the bind below has
        # something to resolve against.
        if model_bundle is not None:
            await self._apply_promoted_model(
                app.org_id, model_bundle, app.id, actor_id,
                engine=engine, data_db=record_db, record_mode=model_record_mode,
            )
        bundle = await self._absorb_legacy_model(
            app.org_id, bundle, app.id, actor_id, engine=engine, data_db=record_db,
            record_mode=record_mode,
        )

        # ── Bind the data model ──────────────────────────────────────
        # The same binder the create path uses, and that sameness is the point.
        # There were two table reconcilers here — one for import, one for sync —
        # differing in ways that were accidents rather than decisions: one
        # created tables it could not find, the other also DROPPED columns the
        # bundle had stopped carrying, taking the rows in them. Neither is a
        # choice an app sync should be making about an org's schema. Syncing an
        # app now changes the app; the data model is changed by importing one.
        await self._bind_data_model(app.org_id, bundle, eid_map, phys_map)

        # Files the source app had uploaded but never linked into a record cell.
        # A re-sync adds NEW attachment rows for them; the target's own existing
        # attachments are left alone. Linked files belong to records, which a 2.0
        # bundle does not carry.
        # As in the create path, the old→new map is merged into `eid_map` so the
        # recreated artifacts point at the files this sync just wrote.
        att_map = await self._import_attachments(app.id, bundle, eid_map, record_db)
        self._report_unmapped_blob_refs(bundle, att_map)
        eid_map.update(att_map)
        records_loaded = 0
        records_deleted = 0

        # ── Wipe + recreate all derived metadata from the bundle ──────────────
        keep_ids: set[str] | None = None
        if workflow_policy == "preserve":
            keep_ids = await self._prepare_workflow_preserve(app.id, bundle)
        await self._wipe_derived(app.id, keep_workflow_ids=keep_ids)
        await self._recreate_derived(
            app=app, org_id=app.org_id, bundle=bundle, eid_map=eid_map,
            engine=engine, creator_user_id=actor_id, new_mapped=new_mapped,
            record_db=record_db, phys_map=phys_map,
        )

        await self._verify_derived_completeness(app.id, bundle)

        # A sync overwrites an app in place and can drop columns and whole
        # tables. It must leave a trace.
        await emit_event(
            db=self.db,
            org_id=app.org_id,
            event_category=EventCategory.ADMIN,
            event_type="APP_SYNCED",
            actor_id=actor_id,
            app_id=app.id,
            resource_type="app",
            resource_id=app.id,
            after={
                "name": app.name,
                "source_name": (bundle.get("app") or {}).get("name"),
                "bundle_version": bundle.get("pike_export_version"),
                # Tables BOUND, not reconciled — a 2.0 sync creates and drops none.
                "tables": len((bundle.get("data_model") or {}).get("tables") or []),
                "record_mode": record_mode,
                "records_written": records_loaded,
                "records_deleted": records_deleted,
                "issues": len(self.issues),
                "issue_list": self.issues[:50],
            },
        )

        # The target now holds the source's app — it should say so with the
        # source's version number. Last, because the snapshot has to describe
        # what was just written.
        await self._stamp_version(app, bundle, actor_id)

        await self.db.commit()
        return app

    async def _recreate_workflow_triggers(self, bundle: dict, eid_map: dict, new_mapped) -> None:
        """Recreate workflow_triggers rows from the bundle — the ONLY table
        record dispatch and the scheduler read, so a bundle imported without
        them produces workflows that never fire.

        Runs as a second pass after ALL workflows exist: a trigger's
        `depends_on_workflow_id` may point at a workflow later in the bundle.
        Unresolvable table/dependency ids drop to None — `table_id` has no FK
        and dispatch matches it with no org filter, so a kept source id would
        fire on the SOURCE org's table; a dangling dependency silently never
        fires. `is_active` is preserved: dispatch and the scheduler both also
        gate on Workflow.is_active, which import forces False, so nothing
        fires until the user activates the workflow."""
        for wf_data in bundle.get("workflows", []):
            new_wf_id = eid_map.get(wf_data["_eid"])
            if not new_wf_id:
                continue
            for t_data in wf_data.get("triggers", []):
                self.db.add(WorkflowTrigger(
                    id=new_mapped(t_data.get("_eid")) or _new_id(),
                    workflow_id=new_wf_id,
                    name=t_data.get("name"),
                    trigger_type=t_data["trigger_type"],
                    table_id=eid_map.get(t_data.get("_table_eid") or ""),
                    trigger_config=_remap_json(t_data.get("trigger_config") or {}, eid_map),
                    cron_expression=t_data.get("cron_expression"),
                    is_active=t_data.get("is_active", True),
                    # A kept workflow's trigger keeps the target's own binding;
                    # otherwise the bundle's runtime is bound by NAME.
                    runtime_id=(getattr(self, "_trigger_runtime", None) or {}).get(
                        (new_wf_id, str(t_data.get("name") or "").strip().lower())
                    ) or self._bind_runtime_name(t_data.get("runtime_name")),
                    concurrency_policy=t_data.get("concurrency_policy", "allow"),
                    depends_on_workflow_id=eid_map.get(t_data.get("_depends_on_workflow_eid") or ""),
                    timeout_minutes=t_data.get("timeout_minutes"),
                    initial_context=_remap_json(t_data.get("initial_context"), eid_map),
                ))
        await self.db.flush()
        self._report_unmatched_runtimes()

    async def workflow_diff(self, target_app_id: str, bundle: dict) -> dict:
        """How a promotion's "preserve" policy would treat the target's
        workflows: kept (same unique name — keeps id, runs, on/off, runtime),
        new (arrive OFF), removed (in the target, not in the bundle), and
        ambiguous (a duplicated name on either side — treated as new)."""
        existing = (await self.db.execute(
            select(Workflow.id, Workflow.name, Workflow.is_active).where(Workflow.app_id == target_app_id)
        )).all()
        def key(n: object) -> str:
            return str(n or "").strip().lower()
        ex_counts: dict[str, int] = {}
        for _id, name, _a in existing:
            ex_counts[key(name)] = ex_counts.get(key(name), 0) + 1
        bundle_names = [w.get("name") for w in bundle.get("workflows", [])]
        b_counts: dict[str, int] = {}
        for n in bundle_names:
            b_counts[key(n)] = b_counts.get(key(n), 0) + 1
        ambiguous = sorted({key(n) for n in list(ex_counts) + list(b_counts)
                            if ex_counts.get(key(n), 0) > 1 or b_counts.get(key(n), 0) > 1})
        kept, new_off = [], []
        keep_ids: dict[str, str] = {}
        by_key = {key(name): (wid, name, active) for wid, name, active in existing}
        for n in bundle_names:
            k = key(n)
            if k in by_key and k not in ambiguous:
                wid, name, active = by_key[k]
                keep_ids[k] = wid
                kept.append({"name": name, "is_active": bool(active)})
            else:
                new_off.append(n)
        removed = [name for wid, name, _a in existing if key(name) not in b_counts]
        return {
            "kept": kept, "new_off": new_off, "removed": removed,
            "ambiguous": ambiguous, "_keep_ids": keep_ids,
        }

    async def _prepare_workflow_preserve(self, app_id: str, bundle: dict) -> set[str]:
        diff = await self.workflow_diff(app_id, bundle)
        self._wf_keep = diff.pop("_keep_ids")
        self.workflow_report = diff
        kept_ids = set(self._wf_keep.values())
        self._trigger_runtime = {}
        if kept_ids:
            for wf_id, tname, runtime_id in (await self.db.execute(
                select(WorkflowTrigger.workflow_id, WorkflowTrigger.name, WorkflowTrigger.runtime_id)
                .where(WorkflowTrigger.workflow_id.in_(kept_ids), WorkflowTrigger.runtime_id.isnot(None))
            )).all():
                self._trigger_runtime[(wf_id, str(tname or "").strip().lower())] = runtime_id
        # A runtime picked on a step in THIS environment is environment
        # configuration: it stays, matched by the step's label, whatever the
        # bundle says (runtime names may differ between environments).
        self._step_runtime = {}
        if kept_ids:
            for wf_id, label, cfg in (await self.db.execute(
                select(WorkflowStep.workflow_id, WorkflowStep.label, WorkflowStep.action_config)
                .where(WorkflowStep.workflow_id.in_(kept_ids))
            )).all():
                rid = (cfg or {}).get("runtime_id") if isinstance(cfg, dict) else None
                if rid and label:
                    self._step_runtime[(wf_id, str(label).strip().lower())] = rid
        return kept_ids

    async def _apply_promoted_model(
        self, org_id: str, model_bundle: dict, app_id: str, actor_id: str | None,
        *, engine: AsyncEngine | None, data_db: AsyncSession | None, record_mode: str = "upsert",
    ) -> dict:
        """Land a promotion's data model bundle inside this import's transaction
        (shared issue list and created-physical ledger, so a later failure
        drops what this created). Version-aware: see `import_model(version_policy="auto")`."""
        from app.services.table_transfer_service import TableTransferService as _TTS

        result = await _TTS(
            self.db, issues=self.issues, created_physical=self._created_physical,
        ).import_model(
            org_id, model_bundle, actor_id, app_id=app_id, engine=engine,
            data_db=data_db, record_mode=record_mode, stamp_version=True,
            version_policy="auto",
        )
        self.model_action = result.get("action")
        self.model_result = {k: result.get(k) for k in ("action", "fields_added", "records")}
        self.model_result["created"] = [t.get("name") for t in result.get("created", []) if isinstance(t, dict)]
        return result

    async def _wipe_derived(self, app_id: str, keep_workflow_ids: set[str] | None = None) -> None:
        """Delete all derived (non-data-bearing) metadata for an app so a sync
        can recreate it from the bundle. Tables/fields, built-in roles, and
        memberships are left intact. Custom roles are upserted by name in
        `_recreate_derived`, not wiped here (memberships reference them).

        `keep_workflow_ids`: workflow ROWS to keep (promotion's "preserve"
        policy). Their steps and triggers are still replaced, but the row —
        and with it run history, pending approvals, on/off state and runtime
        binding — survives; `_recreate_derived` updates it in place."""
        d = self.db.execute
        await d(delete(RuleBinding).where(RuleBinding.rule_id.in_(select(Rule.id).where(Rule.app_id == app_id))))
        await d(delete(Rule).where(Rule.app_id == app_id))
        agent_ids = select(Agent.id).where(Agent.app_id == app_id, Agent.is_system == False)  # noqa: E712
        await d(delete(AgentTool).where(AgentTool.agent_id.in_(agent_ids)))
        await d(delete(AgentMcpServer).where(AgentMcpServer.agent_id.in_(agent_ids)))
        await d(delete(Agent).where(Agent.app_id == app_id, Agent.is_system == False))  # noqa: E712
        await d(delete(McpServer).where(McpServer.app_id == app_id))
        await d(delete(Tool).where(Tool.app_id == app_id, Tool.is_system == False))  # noqa: E712
        await d(delete(DataGrid).where(DataGrid.app_id == app_id))
        await d(delete(WorkflowTrigger).where(WorkflowTrigger.workflow_id.in_(select(Workflow.id).where(Workflow.app_id == app_id))))
        await d(delete(WorkflowStep).where(WorkflowStep.workflow_id.in_(select(Workflow.id).where(Workflow.app_id == app_id))))
        if keep_workflow_ids:
            await d(delete(Workflow).where(Workflow.app_id == app_id, Workflow.id.notin_(keep_workflow_ids)))
        else:
            await d(delete(Workflow).where(Workflow.app_id == app_id))
        await d(delete(Dashboard).where(Dashboard.app_id == app_id))
        await d(delete(Section).where(Section.app_id == app_id))
        await d(delete(Report).where(Report.app_id == app_id))
        await d(delete(FormField).where(FormField.form_id.in_(select(Form.id).where(Form.app_id == app_id))))
        await d(delete(Form).where(Form.app_id == app_id))
        await d(delete(View).where(View.app_id == app_id))
        await d(delete(Lookup).where(Lookup.app_id == app_id))
        await d(delete(TableSavedView).where(TableSavedView.app_id == app_id))
        await self.db.flush()

    async def _recreate_derived(
        self, *, app, org_id, bundle, eid_map, engine, creator_user_id, new_mapped,
        record_db: AsyncSession,
        phys_map: dict[str, str] | None = None,
    ) -> None:
        """Recreate derived metadata from the bundle into an existing app after
        `_wipe_derived`. Mirrors import_app's Views→Rules creation, but reuses
        the eid_map built from the (already-reconciled) tables/fields, upserts
        custom roles by name, and never touches built-in roles or memberships."""
        phys_map = phys_map or {}
        # ── Views ──
        for v_data in bundle.get("views", []):
            self.db.add(View(
                id=new_mapped(v_data["_eid"]), app_id=app.id,
                name=v_data["name"],
                # The query names physical tables — repoint it at this org's.
                sql_query=self._sql_for_target(
                    v_data["sql_query"], phys_map, "view_sql_unresolved", v_data["name"]
                ) or v_data["sql_query"],
            ))
        await self.db.flush()

        # ── Lookups ──
        for lk_data in bundle.get("lookups", []):
            self.db.add(Lookup(
                id=new_mapped(lk_data["_eid"]), app_id=app.id, org_id=app.org_id,
                name=lk_data["name"], description=lk_data.get("description"),
                lookup_type=lk_data["lookup_type"], options=lk_data.get("options"),
                sql_query=self._sql_for_target(
                    lk_data.get("sql_query"), phys_map,
                    "lookup_sql_unresolved", lk_data["name"],
                ),
                value_field=lk_data.get("value_field"),
                label_field=lk_data.get("label_field"), columns=lk_data.get("columns"),
            ))
        await self.db.flush()

        # Repoint lookup-typed fields' `formula` (source lookup id) at the new lookup.
        await _remap_link_lookups(self.db, bundle, eid_map)
        for td in (bundle.get("data_model") or {}).get("tables") or []:
            for fd in td.get("fields", []):
                if fd.get("field_type") != "lookup":
                    continue
                old_lookup_id = fd.get("formula")
                new_fld_id = eid_map.get(fd["_eid"])
                new_lookup_id = eid_map.get(old_lookup_id) if old_lookup_id else None
                if new_fld_id and new_lookup_id:
                    await self.db.execute(
                        text("UPDATE fields SET formula = :f WHERE id = :id"),
                        {"f": new_lookup_id, "id": new_fld_id},
                    )

        # ── Saved views ──
        for sv_data in bundle.get("saved_views", []) or []:
            new_tbl_id = eid_map.get(sv_data.get("_table_eid") or "")
            if not new_tbl_id:
                continue
            cfg = dict(sv_data.get("config") or {})
            old_col_order = cfg.get("col_order") or []
            if old_col_order:
                cfg["col_order"] = [eid_map[c] for c in old_col_order if c in eid_map]
            self.db.add(TableSavedView(
                id=_new_id(), table_id=new_tbl_id, app_id=app.id,
                name=sv_data.get("name") or "Saved view", config=cfg,
                is_default=bool(sv_data.get("is_default")), created_by=creator_user_id,
            ))
        await self.db.flush()

        # Pre-map data-grid ids so forms/reports/pages JSON references resolve.
        for dg_data in bundle.get("data_grids", []):
            new_mapped(dg_data["_eid"])
        # Pre-map section ids so a page's `section` widget (config.section_id)
        # resolves to the recreated section.
        for s_data in bundle.get("sections", []):
            new_mapped(s_data["_eid"])
        # Pre-map dashboard (page) ids so forward references — a form's
        # `success_config`, a link widget's `config.target_dashboard_id`, a
        # page's js — resolve to the recreated page, not the source app's.
        for d_data in bundle.get("dashboards", []):
            new_mapped(d_data["_eid"])
        # Pre-map tool / MCP / agent ids: workflow step configs (and the
        # flow_graph copies, plus page agent-widgets) reference them BY ID,
        # and the workflow remap pass runs before their rows are recreated.
        # Without this an imported Agent node keeps the SOURCE app's agent id
        # — the builder shows "Just an LLM" and the step fails at run time.
        for t_data in bundle.get("tools", []):
            new_mapped(t_data["_eid"])
        for m_data in bundle.get("mcp_servers", []):
            new_mapped(m_data["_eid"])
        for a_data in bundle.get("agents", []):
            new_mapped(a_data["_eid"])
        # Pre-map workflow ids — pages, sections and forms reference workflows
        # BY ID (action buttons, custom-page JS, on-submit runs) and are
        # recreated before the workflows are. A workflow kept by promotion's
        # "preserve" policy keeps its id here, so references land on it.
        kept_by_name: dict[str, str] = getattr(self, "_wf_keep", None) or {}
        for wf_data in bundle.get("workflows", []):
            kept_id = kept_by_name.get(str(wf_data.get("name") or "").strip().lower())
            if kept_id:
                eid_map[wf_data["_eid"]] = kept_id
            else:
                new_mapped(wf_data["_eid"])

        # ── Sections ──
        for s_data in bundle.get("sections", []):
            self.db.add(Section(
                id=eid_map.get(s_data["_eid"]) or new_mapped(s_data["_eid"]),
                app_id=app.id,
                name=s_data["name"], description=s_data.get("description"),
                content=_remap_custom_content(s_data.get("content"), eid_map),
                # The published snapshot is what the portal renders; without it
                # a synced app looks complete in the builder and blank live.
                published_content=_remap_custom_content(
                    s_data.get("published_content"), eid_map
                ),
                display_order=s_data.get("display_order", 0),
            ))
        await self.db.flush()

        # ── Forms ──
        for f_data in bundle.get("forms", []):
            new_f_id = new_mapped(f_data["_eid"])
            new_tbl_id = eid_map.get(f_data["_table_eid"])
            if not new_tbl_id:
                continue
            self.db.add(Form(
                id=new_f_id, app_id=app.id, table_id=new_tbl_id,
                name=f_data["name"], description=f_data.get("description"),
                is_public=f_data.get("is_public", False),
                steps_config=_remap_json(f_data.get("steps_config"), eid_map),
                success_config=_remap_json(f_data.get("success_config"), eid_map),
                child_sections=_remap_json(f_data.get("child_sections"), eid_map),
                layout_config=f_data.get("layout_config"),
                data_grid_attachments=await self._import_grid_attachments(
                    f_data.get("data_grid_attachments"), eid_map,
                ),
            ))
            await self.db.flush()
            for ff_data in f_data.get("form_fields", []):
                new_fld_id = eid_map.get(ff_data["_field_eid"])
                if not new_fld_id:
                    continue
                self.db.add(FormField(
                    id=new_mapped(ff_data["_eid"]), form_id=new_f_id, field_id=new_fld_id,
                    display_order=ff_data.get("display_order", 0),
                    is_required=ff_data.get("is_required", False), label=ff_data.get("label"),
                    col_span=ff_data.get("col_span", 2),
                    field_type_override=ff_data.get("field_type_override"),
                    visibility_condition=_remap_json(ff_data.get("visibility_condition"), eid_map),
                    step_number=ff_data.get("step_number", 0),
                    validation_rules=ff_data.get("validation_rules"),
                ))
            await self.db.flush()

        # ── Reports ──
        for r_data in bundle.get("reports", []):
            self.db.add(Report(
                id=new_mapped(r_data["_eid"]), app_id=app.id,
                table_id=eid_map.get(r_data.get("_table_eid") or ""),
                view_id=eid_map.get(r_data.get("_view_eid") or ""),
                name=r_data["name"], report_type=r_data["report_type"],
                config=_remap_json(r_data.get("config") or {}, eid_map),
                published_config=_remap_json(r_data.get("published_config"), eid_map),
            ))
        await self.db.flush()

        # ── Dashboards (pages) ──
        for d_data in bundle.get("dashboards", []):
            self.db.add(Dashboard(
                # Pre-mapped above — reuse, don't mint a divergent second id.
                id=eid_map.get(d_data["_eid"]) or new_mapped(d_data["_eid"]),
                app_id=app.id,
                name=d_data["name"], description=d_data.get("description"),
                layout=self._bind_runtimes(_remap_json(d_data.get("layout") or {}, eid_map)),
                published_layout=self._bind_runtimes(_remap_json(d_data.get("published_layout"), eid_map)
                ),
                display_order=d_data.get("display_order", 0),
                page_kind=d_data.get("page_kind", "standard"),
                custom_content=_remap_custom_content(d_data.get("custom_content"), eid_map),
                published_custom_content=_remap_custom_content(
                    d_data.get("published_custom_content"), eid_map
                ),
            ))
        await self.db.flush()

        # ── Workflows + steps ──
        for wf_data in bundle.get("workflows", []):
            kept_id = kept_by_name.get(str(wf_data.get("name") or "").strip().lower())
            if kept_id:
                new_wf_id = kept_id
                eid_map[wf_data["_eid"]] = kept_id
            else:
                # Pre-mapped above — reuse, don't mint a divergent second id.
                new_wf_id = eid_map.get(wf_data["_eid"]) or new_mapped(wf_data["_eid"])
            step_eid_map: dict[str, str] = {}
            for s_data in wf_data.get("steps", []):
                new_s_id = _new_id()
                step_eid_map[s_data["_eid"]] = new_s_id
                eid_map[s_data["_eid"]] = new_s_id
            merged_map = {**eid_map, **step_eid_map}
            wf_values = dict(
                name=wf_data["name"],
                description=wf_data.get("description"),
                table_id=eid_map.get(wf_data.get("_table_eid") or ""),
                trigger_type=wf_data["trigger_type"],
                trigger_config=_remap_json(wf_data.get("trigger_config") or {}, merged_map),
                cron_expression=wf_data.get("cron_expression"),
                flow_graph=self._bind_runtimes(_remap_json(wf_data.get("flow_graph"), merged_map)),
            )
            if kept_id:
                # Same workflow as before: definition from the bundle, but the
                # target's on/off switch and runtime binding stay.
                await self.db.execute(update(Workflow).where(Workflow.id == kept_id).values(**wf_values))
            else:
                self.db.add(Workflow(id=new_wf_id, app_id=app.id, is_active=False, **wf_values))
            await self.db.flush()
            kept_runtimes = {
                label: rid for (wf_id, label), rid in (getattr(self, "_step_runtime", None) or {}).items()
                if kept_id and wf_id == kept_id
            }
            if kept_runtimes:
                await self.db.execute(update(Workflow).where(Workflow.id == kept_id).values(
                    flow_graph=_graph_with_runtimes(wf_values["flow_graph"], kept_runtimes),
                ))
            for s_data in wf_data.get("steps", []):
                cfg = self._bind_runtimes(_remap_json(s_data.get("action_config") or {}, merged_map))
                kept_rt = kept_runtimes.get(str(s_data.get("label") or "").strip().lower())
                if kept_rt:
                    cfg["runtime_id"] = kept_rt
                    self._rt_unmatched.discard(str((s_data.get("action_config") or {}).get("runtime_name") or ""))
                self.db.add(WorkflowStep(
                    id=step_eid_map[s_data["_eid"]], workflow_id=new_wf_id,
                    node_type=s_data["node_type"], label=s_data.get("label"),
                    action_type=s_data.get("action_type"),
                    action_config=cfg,
                    next_step_id=merged_map.get(s_data.get("next_step_id") or ""),
                    branches=_remap_json(s_data.get("branches"), merged_map),
                    loop_config=_remap_json(s_data.get("loop_config"), merged_map),
                    position_x=s_data.get("position_x", 0), position_y=s_data.get("position_y", 0),
                ))
            await self.db.flush()

        # Second pass once every workflow id is mapped (depends_on may point
        # at a workflow later in the bundle).
        await self._recreate_workflow_triggers(bundle, eid_map, new_mapped)

        # ── Roles (upsert by name; role ROWS and memberships survive) ──
        # Built-ins are matched by name and keep their id — memberships point at
        # them — but their permissions are replaced from the bundle like any
        # other role's. Skipping built-ins (as this used to) silently left the
        # target's own Admin/Contributor/Viewer permissions in place while
        # claiming the app now matches the bundle.
        existing_by_name = {
            r.name: r for r in (await self.db.execute(
                select(Role).where(Role.app_id == app.id)
            )).scalars().all()
        }
        for r_data in bundle.get("roles", []):
            is_builtin = bool(r_data.get("is_builtin"))
            ex_role = existing_by_name.get(r_data["name"])
            if ex_role is not None:
                new_r_id = ex_role.id
                eid_map[r_data["_eid"]] = new_r_id
                if not ex_role.is_builtin:
                    # Built-in descriptions are platform copy, not app content.
                    ex_role.description = r_data.get("description")
                await self.db.execute(delete(PermissionGrant).where(PermissionGrant.role_id == new_r_id))
                await self.db.execute(delete(FieldPermission).where(FieldPermission.role_id == new_r_id))
                await self.db.execute(delete(RowSecurityFilter).where(RowSecurityFilter.role_id == new_r_id))
            else:
                new_r_id = new_mapped(r_data["_eid"])
                new_role = Role(
                    id=new_r_id, app_id=app.id, name=r_data["name"],
                    description=r_data.get("description"), is_builtin=is_builtin,
                )
                self.db.add(new_role)
                await self.db.flush()
                existing_by_name[r_data["name"]] = new_role
            for g_data in r_data.get("permission_grants", []):
                res_id = g_data.get("resource_id")
                self.db.add(PermissionGrant(
                    id=_new_id(), role_id=new_r_id, resource_type=g_data["resource_type"],
                    resource_id=eid_map.get(res_id) if res_id else None,
                    action=g_data["action"], allowed=g_data["allowed"],
                ))
            for fp_data in r_data.get("field_permissions", []):
                new_fld_id = eid_map.get(fp_data.get("_field_eid") or "")
                if not new_fld_id:
                    continue
                self.db.add(FieldPermission(
                    id=_new_id(), role_id=new_r_id, field_id=new_fld_id,
                    is_hidden=fp_data.get("is_hidden", False),
                    is_readonly=fp_data.get("is_readonly", False),
                ))
            for rs_data in r_data.get("row_security_filters", []):
                new_tbl_id = eid_map.get(rs_data.get("_table_eid") or "")
                if not new_tbl_id:
                    continue
                self.db.add(RowSecurityFilter(
                    id=_new_id(), role_id=new_r_id, table_id=new_tbl_id,
                    filter_expr=_remap_json(rs_data.get("filter_expr"), eid_map),
                ))
            await self.db.flush()

        # `_wipe_derived` deleted the system Roles lookup along with the rest;
        # the bundle's copy lists the SOURCE app's role ids. Rebuild it against
        # the roles this app actually has, or every form field bound to it is
        # empty after a sync.
        try:
            await LookupService(self.db).rebuild_roles_lookup(
                app.id, list(existing_by_name.values())
            )
        except Exception as exc:  # noqa: BLE001 — must not fail the sync
            self._issue("roles_lookup_failed", "Roles", str(exc))

        # ── Data grids ──
        for dg_data in bundle.get("data_grids", []):
            new_dg_id = eid_map.get(dg_data["_eid"]) or new_mapped(dg_data["_eid"])
            new_tbl_id = eid_map.get(dg_data.get("_table_eid") or "")
            if not new_tbl_id:
                continue
            self.db.add(DataGrid(
                id=new_dg_id, app_id=app.id, table_id=new_tbl_id,
                default_view_id=eid_map.get(dg_data.get("_default_view_eid") or ""),
                name=dg_data["name"], description=dg_data.get("description"),
                column_overrides=_remap_json(dg_data.get("column_overrides") or {}, eid_map),
                is_editable=dg_data.get("is_editable", True),
                save_mode=dg_data.get("save_mode", "cell"),
                freeze_first_column=dg_data.get("freeze_first_column", False),
                show_totals_row=dg_data.get("show_totals_row", False),
            ))
        await self.db.flush()

        # ── Tools ──
        for t_data in bundle.get("tools", []):
            self.db.add(Tool(
                # Pre-mapped above so workflow Tool nodes resolve to this row.
                id=eid_map.get(t_data["_eid"]) or new_mapped(t_data["_eid"]),
                app_id=app.id, is_system=False,
                name=t_data["name"], description=t_data.get("description"),
                code=t_data.get("code") or "", input_schema=t_data.get("input_schema"),
            ))
        await self.db.flush()

        # ── MCP servers ──
        for m_data in bundle.get("mcp_servers", []):
            self.db.add(McpServer(
                id=eid_map.get(m_data["_eid"]) or new_mapped(m_data["_eid"]),
                app_id=app.id, name=m_data["name"],
                url=m_data["url"], description=m_data.get("description"),
                secret_name=m_data.get("secret_name"), allowed_tools=m_data.get("allowed_tools"),
                created_by_user_id=creator_user_id,
            ))
        await self.db.flush()

        # ── Knowledge bases ──
        # Converged, not recreated: `_wipe_derived` deliberately left them
        # alone, so this adds what the bundle has that the target does not.
        await self._import_knowledge_bases(app, bundle, eid_map, record_db)

        # ── Agents + tool / mcp attachments ──
        sys_tools_by_name = {
            t.name: t.id for t in (await self.db.execute(
                select(Tool).where(Tool.is_system == True)  # noqa: E712
            )).scalars().all()
        }
        for a_data in bundle.get("agents", []):
            # Pre-mapped above so workflow Agent nodes resolve to this row.
            new_agent_id = eid_map.get(a_data["_eid"]) or new_mapped(a_data["_eid"])
            self.db.add(Agent(
                id=new_agent_id, app_id=app.id, is_system=False, name=a_data["name"],
                description=a_data.get("description"), system_prompt=a_data.get("system_prompt"),
                model=a_data.get("model") or "claude-haiku-4-5-20251001",
                max_tokens=a_data.get("max_tokens", 2048),
            ))
            await self.db.flush()
            for at_data in a_data.get("tools", []):
                tool_id = eid_map.get(at_data.get("_tool_eid") or "")
                if not tool_id and at_data.get("is_system"):
                    tool_id = sys_tools_by_name.get(at_data.get("tool_name") or "")
                if not tool_id:
                    continue
                self.db.add(AgentTool(
                    agent_id=new_agent_id, tool_id=tool_id, sort_order=at_data.get("sort_order", 0),
                ))
            for am_data in a_data.get("mcp_servers", []):
                mcp_id = eid_map.get(am_data.get("_mcp_eid") or "")
                if mcp_id:
                    self.db.add(AgentMcpServer(agent_id=new_agent_id, mcp_server_id=mcp_id))
            # An allow-list: no rows means "every KB in the app", so an agent
            # that exported unrestricted must import unrestricted. Only links
            # the bundle actually carried are written — never a default.
            for akb_data in a_data.get("knowledge_bases", []):
                kb_id = eid_map.get(akb_data.get("_kb_eid") or "")
                if kb_id:
                    self.db.add(AgentKnowledgeBase(
                        agent_id=new_agent_id, knowledge_base_id=kb_id,
                    ))
        await self.db.flush()

        # ── Rules + bindings ──
        for rule_data in bundle.get("rules", []):
            new_rule_id = new_mapped(rule_data["_eid"])
            self.db.add(Rule(
                id=new_rule_id, app_id=app.id,
                table_id=eid_map.get(rule_data.get("_table_eid") or ""),
                name=rule_data["name"], description=rule_data.get("description"),
                kind=rule_data.get("kind", "validation"), severity=rule_data.get("severity", "error"),
                # Raw SQL names the SOURCE schema/table base — repoint it.
                predicate_sql=self._sql_for_target(
                    rule_data.get("predicate_sql") or "", phys_map,
                    "rule_predicate_sql", rule_data["name"],
                ) or "",
                default_value_template=rule_data.get("default_value_template"),
                predicate_json=_remap_json(rule_data.get("predicate_json"), eid_map),
                formula_expression=rule_data.get("formula_expression"),
                condition_json=_remap_json(rule_data.get("condition_json"), eid_map),
                default_set_json=_remap_json(rule_data.get("default_set_json"), eid_map),
                targets_json=_remap_json(rule_data.get("targets_json"), eid_map),
                formula_sql=self._sql_for_target(
                    rule_data.get("formula_sql"), phys_map,
                    "rule_formula_sql", rule_data["name"],
                ),
                formula_set_json=_remap_json(rule_data.get("formula_set_json"), eid_map),
                structured_predicate_json=_remap_json(rule_data.get("structured_predicate_json"), eid_map),
                folder=rule_data.get("folder"),
                error_message_template=rule_data.get("error_message_template"),
                params_schema=rule_data.get("params_schema"),
            ))
            await self.db.flush()
            for b_data in rule_data.get("bindings", []):
                scope = b_data["scope"]
                old_scope_id = b_data.get("scope_id") or ""
                scope_id = old_scope_id if scope == "grid_column" else eid_map.get(old_scope_id, old_scope_id)
                self.db.add(RuleBinding(
                    id=_new_id(), rule_id=new_rule_id, scope=scope, scope_id=scope_id,
                    params=_remap_json(b_data.get("params"), eid_map),
                    sort_order=b_data.get("sort_order", 0), fire_on=b_data.get("fire_on", "always"),
                    only_on_change=b_data.get("only_on_change", False),
                    disabled=b_data.get("disabled", False),
                ))
        await self.db.flush()
