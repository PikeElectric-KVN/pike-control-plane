"""Moving tables between installs — a few tables at a time, or a whole org's
data model.

Two bundle kinds live here, sharing one writer:

* ``pike-tables`` — the Tables page's "export these tables". Lands them as NEW
  tables in the destination org, deduping names (`Widgets` → `Widgets 2`). The
  user asked for a copy, so a copy is what they get.
* ``pike-data-model`` — the ORG's whole schema as a versioned asset. This is the
  half that used to ride inside every app bundle. It CONVERGES rather than
  copies: a table the target already has by name is matched and extended, never
  duplicated and never dropped. Its counterpart is
  :mod:`app.services.data_model_service`, which gives the result a version
  number and a fingerprint so two installs can be compared instead of eyeballed.

The split exists because tables stopped belonging to apps. While every app
bundle carried the whole org's schema, two apps in an org shipped two bundles
that each claimed the same tables — importing both did the schema work twice,
with two chances to diverge — and no app change could ship without re-shipping
the data model behind it.

Cross-references inside a bundle use ``_eid`` (the original id) and are remapped
on import. Two things are deliberately handled differently:

* **Table / field ids** are *regenerated*, since the physical table and columns
  are provisioned fresh. Old→new is tracked in ``eid_map``, which is also what
  an app bundle's artifacts are rebound through.
* **Record ids are preserved verbatim.** Relation columns store the *record id*
  of the linked row, so keeping ids stable is what keeps those links valid when
  a set of related tables moves together.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

import structlog
from sqlalchemy import String, bindparam, select, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.core.errors import PikeException
from app.models.app import App
from app.models.attachment import Attachment
from app.models.field import Field
from app.models.org import Org
from app.models.relationship import TableRelationship
from app.models.table import Table
from app.schemas.field import FieldCreate
from app.schemas.relationship import RelationshipCreate
from app.schemas.table import TableCreate
from app.services._naming import (
    junction_table_name,
    schema_of,
    slugify,
    unique_display_table_name,
    unique_table_name,
)
from app.services.data_model_service import DataModelService
from app.services.field_service import FieldService
from app.services.provisioning_service import ProvisioningService
from app.services.storage.refs import is_blob_ref, make_blob_ref, parse_blob_ref
from app.services.table_service import TableService
from app.services.type_inference import coerce_value

logger = structlog.get_logger()

BUNDLE_KIND = "pike-tables"
#: Unchanged, and deliberately so. The model bundle arriving alongside did not
#: alter a single field of what `export_tables` writes, and bumping a format
#: version that nothing about the format changed would tell every reader of an
#: old file something untrue about it.
BUNDLE_VERSION = 1

#: The org's whole data model, versioned. Read by `import_model`; produced by
#: `export_model` and by the 1.x shim that splits an old app bundle in two.
MODEL_BUNDLE_KIND = "pike-data-model"
#: The model bundle's own FORMAT version — not the org's data model version,
#: which is the whole point of the thing and lives in `data_model_version`.
MODEL_BUNDLE_VERSION = 1

#: How an incoming table meets one the target already has.
#:
#: * ``copy`` — always a new table; a clashing name is suffixed. What the Tables
#:   page has always done, and what someone exporting three tables to try
#:   something out expects.
#: * ``converge`` — match by name, add what is missing, drop nothing. What a
#:   data model needs: importing v7 twice must not leave two "Work Orders", and
#:   must not silently delete a column someone's records depend on.
MODE_COPY = "copy"
MODE_CONVERGE = "converge"

#: Rows per `executemany` batch. Big enough that the per-round-trip cost stops
#: dominating, small enough that one batch's parameters stay bounded.
_INSERT_CHUNK = 500

# Actor columns dropped on import — the source app's user ids may not resolve
# in the target app (FK to users), so they're left NULL. Timestamps and the PK
# (id) ARE preserved: stable record ids keep relation-column FKs valid.
_SYSTEM_COLS = {"created_by", "updated_by"}
_TYPED = {"date", "datetime", "number", "boolean"}


def _coerce(v: str, ftype: str):
    """Reload a bundle JSON value (always a string here) into the native type
    asyncpg needs for `ftype`. Uses ISO parsing — `_json_safe` wrote timestamps
    with `.isoformat()` — so it round-trips microseconds/`T`/offset that the
    looser shared coerce_value formats miss. Falls back to coerce_value, then
    to None on anything unparseable (better a null than a failed import)."""
    import datetime
    import decimal
    s = v.strip()
    if not s:
        return None
    try:
        if ftype == "datetime":
            return datetime.datetime.fromisoformat(s)
        if ftype == "date":
            return datetime.date.fromisoformat(s[:10])
        if ftype == "number":
            return decimal.Decimal(s)
    except (ValueError, decimal.InvalidOperation):
        # Not a strict-ISO / decimal value — defer to the shared coercer, which
        # accepts the looser formats; it returns None on anything it can't parse.
        return coerce_value(v, ftype)
    return coerce_value(v, ftype)


def _pg_to_field_type(pg_type: str) -> str | None:
    """Map an information_schema data_type to the coerce_value field_type so
    JSON values reload as native Python types asyncpg accepts."""
    t = (pg_type or "").lower()
    if t.startswith("timestamp"):
        return "datetime"
    if t == "date":
        return "date"
    if t in ("numeric", "integer", "bigint", "smallint", "double precision", "real"):
        return "number"
    if t == "boolean":
        return "boolean"
    return None


def _remap_blob_refs(records: list[dict], att_map: dict[str, str]) -> list[dict]:
    """Rewrite `pikeblob:{old_id}` cells to the imported attachment ids.

    A file cell holds only the attachment id; the row that maps it to a blob key
    is app-scoped, so an un-rewritten cell points at an attachment the new app is
    not allowed to read — a dead link with no error. Cells whose id is not in
    `att_map` (attachments left out of the export, or one that failed to copy)
    are cleared rather than left dangling, so the app shows an empty file cell
    instead of a broken download.
    """
    if not records:
        return records
    for rec in records:
        for key, val in rec.items():
            if not is_blob_ref(val):
                continue
            old_id = parse_blob_ref(val)
            new_id = att_map.get(old_id or "")
            rec[key] = make_blob_ref(new_id) if new_id else None
    return records


def _has_blob_refs(records: list[dict]) -> bool:
    return any(is_blob_ref(v) for rec in records for v in rec.values())


def _wants_records(td: dict) -> bool:
    """Whether this table's ROWS are part of the import at all.

    A model bundle says so explicitly, because the answer has to survive the zip
    — there the rows are not in the manifest to look at, and "no rows here" and
    "rows deliberately left out" would otherwise be the same empty absence. Older
    bundles and the `pike-tables` format carry no flag, so key-presence is the
    answer there; both of those always write the key when they mean it.

    Distinct from `records == []`, which in replace mode means "and empty it".
    """
    if "has_records" in td:
        return bool(td["has_records"])
    return "records" in td


# Field attributes carried in the bundle (mirrors FieldCreate, minus cross-app
# refs we resolve separately).
_FIELD_ATTRS = [
    "name", "label", "field_type", "is_required", "is_unique", "is_indexed",
    "is_readonly", "formula", "display_order", "default_value", "result_format",
]


async def drop_provisioned(
    engine: AsyncEngine | None, created: list[tuple[str, str]]
) -> None:
    """Drop what an import provisioned, newest first, and clear the ledger.

    Physical DDL goes through the `*_safe` helpers, which commit on their own
    connection — so an ORM rollback does not undo it, and an orphan left behind
    in the shared org schema silently absorbs the NEXT import's rows through
    `CREATE TABLE IF NOT EXISTS`. This is the compensating action.

    Best-effort on purpose: it runs while a failure is already unwinding and
    must not mask the original exception.

    Module-level because both importers need it over the same ledger —
    `ExportImportService` owns the list and shares it by reference with
    `TableTransferService`, and whichever of the two is driving has to be able
    to undo what the other provisioned.
    """
    if engine is None:
        return
    for kind, name in reversed(created):
        try:
            if kind in ("table", "junction"):
                await ProvisioningService.drop_physical_table_safe(engine, name)
            elif kind == "column":
                phys, _, col = name.rpartition(":")
                async with engine.connect() as conn:
                    await conn.execute(
                        text(f'ALTER TABLE {phys} DROP COLUMN IF EXISTS "{col}"')
                    )
                    await conn.commit()
        except Exception as exc:  # noqa: BLE001
            logger.error("import_rollback_failed", kind=kind, name=name, error=str(exc))
    created.clear()


class TableTransferService:
    def __init__(
        self,
        db,
        *,
        issues: list[dict] | None = None,
        created_physical: list[tuple[str, str]] | None = None,
    ):
        self.db = db
        self.tables = TableService(db)
        self.fields = FieldService(db)
        # Both ledgers are shared by reference when `ExportImportService` drives
        # this, and that sharing is load-bearing in opposite directions:
        # `issues` so a column this service could not create reaches the import
        # report the user actually sees, and `created_physical` so the app
        # importer's compensating drop knows about tables THIS service
        # provisioned. The `*_safe` DDL helpers commit on their own connection,
        # so a rolled-back import leaves real tables behind unless something
        # remembers them — see `ExportImportService._rollback_physical`.
        self.issues = issues if issues is not None else []
        self._created_physical = created_physical if created_physical is not None else []

    def _issue(self, kind: str, entity: str, detail: str, severity: str = "warning") -> None:
        self.issues.append(
            {"severity": severity, "kind": kind, "entity": entity, "detail": detail}
        )
        logger.warning(
            "import_issue", kind=kind, entity=entity, detail=detail, severity=severity
        )

    async def rollback_physical(self, engine: AsyncEngine | None) -> None:
        """Undo this service's physical DDL. `import_model` joins the caller's
        transaction and never commits, so the route that owns the commit also
        owns this — an ORM rollback alone leaves the real tables standing."""
        await drop_provisioned(engine, self._created_physical)

    # ------------------------------------------------------------------ export
    async def export_tables(self, app_id: str, table_ids: list[str]) -> dict:
        if not table_ids:
            raise ValueError("No tables selected for export.")

        # Org-scoped, not owner-scoped: an app can export any table it can see,
        # and it can see every table in its org. The org bound still matters —
        # it is the tenancy boundary — so it is enforced here rather than dropped.
        org_id = (await self.db.execute(
            select(App.org_id).where(App.id == app_id)
        )).scalar_one()
        rows = (await self.db.execute(
            select(Table).where(
                Table.id.in_(table_ids), Table.org_id == org_id
            )
        )).scalars().all()
        found = {t.id for t in rows}
        missing = [tid for tid in table_ids if tid not in found]
        if missing:
            raise ValueError(f"Tables not found in this org: {', '.join(missing)}")

        tables_out = []
        for t in rows:
            field_rows = (await self.db.execute(
                select(Field).where(Field.table_id == t.id).order_by(Field.display_order)
            )).scalars().all()
            fields_out = []
            for f in field_rows:
                if f.is_system:
                    continue
                fields_out.append({
                    "_eid": f.id,
                    **{a: getattr(f, a, None) for a in _FIELD_ATTRS},
                    "related_table_eid": f.related_table_id,
                })

            # Records — every column of the physical table, ids preserved.
            records = []
            res = await self.db.execute(text(f"SELECT * FROM {t.physical_table_name}"))
            for m in res.mappings().all():
                records.append({k: _json_safe(v) for k, v in m.items()})

            tables_out.append({
                "_eid": t.id,
                "name": t.name,
                "display_name": t.display_name,
                "display_field": getattr(t, "display_field", None),
                "description": t.description,
                "fields": fields_out,
                "records": records,
            })

        # Relationships where BOTH ends are in the selected set (a dangling
        # relationship to a non-exported table can't be rebuilt).
        rel_rows = (await self.db.execute(
            select(TableRelationship).where(
                TableRelationship.from_table_id.in_(table_ids),
                TableRelationship.to_table_id.in_(table_ids),
            )
        )).scalars().all()
        rels_out = [{
            "from_table_eid": r.from_table_id,
            "to_table_eid": r.to_table_id,
            "from_field_eid": r.from_field_id,
            "to_field_eid": r.to_field_id,
            "relationship_type": r.relationship_type,
            "fk_column_name": r.fk_column_name,
        } for r in rel_rows]

        return {
            "kind": BUNDLE_KIND,
            "version": BUNDLE_VERSION,
            "exported_from_app_id": app_id,
            "tables": tables_out,
            "relationships": rels_out,
        }

    # ------------------------------------------------------- export (the model)
    async def export_model(
        self,
        org_id: str,
        *,
        record_tables: set[str] | None = None,
        data_db: AsyncSession | None = None,
        inline_records: bool = True,
        include_attachments: bool = False,
    ) -> dict:
        """The whole org's data model as one bundle.

        `record_tables` is the set of table IDS whose rows travel; every other
        table ships schema only. Records are opt-in per table because the two
        reasons to move a model pull in opposite directions — promoting a schema
        to production wants no rows at all, cloning an org for testing wants all
        of them — and a single switch forces one of those to be wrong.

        The distinction between "no rows wanted" and "no rows exist" is carried
        by `has_records`, not by whether the list is empty: an opted-in table
        whose rows all happen to be gone still says `True`, and the importer in
        replace mode then empties the target to match. An opted-out table says
        `False`, and the importer does not touch its rows at all. The flag is
        what survives the zip, where the rows are not in the manifest to look
        at. `record_count` is filled in either way so an import plan can size
        the work without reading a single row.

        `inline_records=False` leaves the rows out of the returned dict — the
        zip writer streams them per table instead, and never holds a whole
        table in memory.

        `data_db` is the session for the org's SHARD, where the physical tables
        live. `self.db` resolves the catalogue; only this can see the rows, and
        in a single-database deployment they are the same session.

        The `tables` and `relationships` sections are shaped exactly like the
        ones a 1.x APP bundle carried. That is deliberate and worth keeping: it
        is what lets the compatibility shim lift those sections straight out of
        an old bundle and hand them here, instead of maintaining a second
        translation that could drift.
        """
        record_db = data_db or self.db
        opted_in = record_tables or set()

        org = (await self.db.execute(select(Org).where(Org.id == org_id))).scalar_one()
        tables_rows = (await self.db.execute(
            # Replicas of other orgs' shared tables are not this org's model.
            select(Table).where(Table.org_id == org_id, Table.share_subscription_id.is_(None))
            .order_by(Table.name)
        )).scalars().all()
        table_ids = [t.id for t in tables_rows]

        fields_rows: list[Field] = []
        rel_rows: list[TableRelationship] = []
        if table_ids:
            fields_rows = (await self.db.execute(
                select(Field).where(Field.table_id.in_(table_ids))
            )).scalars().all()
            # Scoped by TABLE, not by `app_id`. The column still exists, but a
            # relationship between two org tables belongs to the model whichever
            # app happened to draw it — and scoping by app is exactly how an app
            # export shipped a table while leaving behind the relationship that
            # gave it meaning.
            rel_rows = (await self.db.execute(
                select(TableRelationship).where(
                    TableRelationship.from_table_id.in_(table_ids),
                    TableRelationship.to_table_id.in_(table_ids),
                )
            )).scalars().all()

        fields_by_table: dict[str, list[Field]] = {}
        for f in fields_rows:
            fields_by_table.setdefault(f.table_id, []).append(f)

        tables_out = []
        record_count = 0
        for t in tables_rows:
            wants_records = t.id in opted_in
            records = []
            count = 0
            if wants_records and inline_records:
                res = await record_db.execute(text(f"SELECT * FROM {t.physical_table_name}"))
                records = [{k: _json_safe(v) for k, v in m.items()} for m in res.mappings().all()]
                count = len(records)
            else:
                # Schema-only, but the UI still has to be able to say what a
                # full export would cost. A table whose physical name has gone
                # missing counts as zero rather than failing the whole export.
                try:
                    count = (await record_db.execute(
                        text(f"SELECT count(*) FROM {t.physical_table_name}")
                    )).scalar() or 0
                except Exception as exc:  # noqa: BLE001
                    logger.warning(
                        "export_model_count_failed",
                        table=t.physical_table_name, error=str(exc),
                    )
            record_count += count if wants_records else 0

            entry: dict = {
                "_eid": t.id,
                # The source physical name. An app bundle's stored view / lookup
                # / rule SQL names it literally, and `phys_map` is what repoints
                # that SQL at the target's tables.
                "_physical": t.physical_table_name,
                "name": t.name,
                "display_name": t.display_name,
                "display_field": getattr(t, "display_field", None),
                "description": t.description,
                "fields": [_field_out(f) for f in sorted(
                    fields_by_table.get(t.id, []), key=lambda f: f.display_order
                )],
                "record_count": count,
                "has_records": wants_records,
            }
            if wants_records and inline_records:
                entry["records"] = records
            tables_out.append(entry)

        # ── Attachments ──────────────────────────────────────────────────────
        # Selected by TABLE, because that is what an attachment belongs to here:
        # it is a file in a record's cell, and a record is part of the data
        # model, not of whichever app happened to upload it. Files with no
        # `table_id` — uploaded and never linked into a cell — cannot be
        # attributed to a table and stay with the app bundle.
        attachment_rows = []
        if include_attachments and table_ids:
            attachment_rows = (await record_db.execute(
                select(Attachment).where(Attachment.table_id.in_(table_ids))
            )).scalars().all()

        version = await DataModelService(self.db).status(org_id)

        return {
            "kind": MODEL_BUNDLE_KIND,
            "version": MODEL_BUNDLE_VERSION,
            "exported_at": datetime.now(timezone.utc).isoformat(),
            # What the target lands on, and what proves it landed faithfully.
            # `drifted` travels too: a bundle taken from an org that had been
            # edited since it published is still importable, but the number on
            # it is not the whole truth and the import should be able to say so.
            "data_model_version": {
                "version_number": version["version_number"],
                "fingerprint": version["current_fingerprint"],
                "published_fingerprint": version["published_fingerprint"],
                "drifted": version["drifted"],
            },
            "org": {
                # Informational — an import always targets the destination org's
                # own schema. Kept so "where did this come from" is answerable
                # from the file alone.
                "name": org.name,
                "db_schema": org.db_schema,
            },
            "export_options": {
                "record_tables": sorted(opted_in),
                "include_attachments": include_attachments,
            },
            "counts": {
                "tables": len(tables_out),
                "records": record_count,
                "attachments": len(attachment_rows),
                "attachment_bytes": sum(a.size or 0 for a in attachment_rows),
            },
            # Listed only when the bytes travel with them. A list with no files
            # behind it would make every import report missing blobs.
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
                for a in attachment_rows
            ],
            "tables": tables_out,
            "relationships": [_relationship_out(r) for r in rel_rows],
        }

    async def export_model_zip(
        self,
        org_id: str,
        *,
        record_tables: set[str] | None = None,
        data_db: AsyncSession | None = None,
        include_attachments: bool = False,
    ):
        """The model bundle as a streamed archive. Returns the open temp file.

        The JSON form holds every row in memory at once, which is fine for a
        schema and untenable for an org's data. Here the manifest is written
        first and uncompressed so a client can read it out of the head of the
        file, then each opted-in table moves straight from its cursor into a
        `records/{eid}.jsonl` entry — no table is ever resident beyond the chunk
        being written.
        """
        from app.services.export_bundle import BundleWriter

        record_db = data_db or self.db
        manifest = await self.export_model(
            org_id,
            record_tables=record_tables,
            data_db=record_db,
            inline_records=False,  # rows go to records/, not here
            include_attachments=include_attachments,
        )
        phys_by_eid = {t["_eid"]: t.get("_physical") for t in manifest["tables"]}

        writer = BundleWriter()
        try:
            writer.write_manifest(manifest)
            for tbl in manifest["tables"]:
                phys = phys_by_eid.get(tbl["_eid"])
                if not tbl.get("has_records") or not phys:
                    continue
                with writer.open_records(tbl["_eid"]) as out:
                    # `stream_results` stops the driver materialising the whole
                    # table; `partitions` hands it back in blocks.
                    result = await record_db.stream(
                        text(f"SELECT * FROM {phys}").execution_options(stream_results=True)
                    )
                    async for block in result.mappings().partitions(1000):
                        out.write(b"".join(
                            json.dumps(
                                {k: _json_safe(v) for k, v in row.items()}, default=str
                            ).encode() + b"\n"
                            for row in block
                        ))
            if include_attachments and manifest["attachments"]:
                await self._write_attachments(org_id, manifest, writer, record_db)
        except BaseException:
            # A half-built archive has no reader. Drop it and its temp file here
            # rather than leaving both to the garbage collector.
            writer.abort()
            raise

        return writer.finish()

    async def _write_attachments(
        self, org_id: str, manifest: dict, writer, record_db: AsyncSession,
    ) -> None:
        """Copy each listed attachment's bytes into the archive.

        A file that cannot be downloaded is dropped from the manifest rather
        than listed without its bytes, which would become a phantom broken link
        in every org imported from this bundle.
        """
        from app.services.storage.factory import get_storage_backend

        # Storage is configured per APP, and this export is per ORG, so the
        # backend is resolved through any app in the org. Every app in an org
        # shares one blob container; the per-app part is only the key prefix.
        app_id = (await self.db.execute(
            select(App.id).where(App.org_id == org_id).limit(1)
        )).scalar_one_or_none()
        backend = await get_storage_backend(self.db, app_id) if app_id else None
        if backend is None:
            raise PikeException(
                code="STORAGE_UNAVAILABLE",
                message=(
                    "This org has no blob storage configured, so the files attached "
                    "to its records cannot be exported. Export without attachments, "
                    "or configure the Azure Blob integration first."
                ),
                status_code=400,
            )

        blob_key_by_id = {
            a.id: a.blob_key
            for a in (await record_db.execute(
                select(Attachment).where(
                    Attachment.id.in_([a["_eid"] for a in manifest["attachments"]])
                )
            )).scalars().all()
        }
        kept = []
        for att in manifest["attachments"]:
            key = blob_key_by_id.get(att["_eid"])
            if not key:
                continue
            try:
                data = await backend.download(key)
            except Exception as exc:  # noqa: BLE001 — one bad blob, not the export
                logger.warning(
                    "export_model_attachment_failed", org_id=org_id,
                    attachment_id=att["_eid"], error=str(exc),
                )
                continue
            writer.write_attachment(att["_eid"], att["filename"], data)
            kept.append(att)

        if len(kept) != len(manifest["attachments"]):
            # The manifest is already in the archive — this only corrects the
            # copy the caller may still inspect. The archive's own manifest
            # lists files it does not contain, and the import reports each as a
            # skipped attachment, which is the honest outcome.
            logger.warning(
                "export_model_attachments_incomplete", org_id=org_id,
                listed=len(manifest["attachments"]), written=len(kept),
            )
            manifest["attachments"] = kept

    # ------------------------------------------------------------------ import
    async def import_tables(
        self, org_id: str, app_id: str, bundle: dict, actor_id: str
    ) -> list[dict]:
        """Land a `pike-tables` bundle as new tables in `app_id`'s org.

        Still on `TableService` / `FieldService` rather than `apply_tables`, on
        purpose. Those services emit the SCHEMA audit events (`TABLE_CREATED`,
        `FIELD_CREATED`) that the direct-INSERT path deliberately skips, because
        an app import creating forty tables at once would bury the audit log.
        For a user picking three tables on the Tables page the opposite is true:
        that is an ordinary schema change and should read as one. Collapsing the
        two paths means picking one answer for both, which is why it has not
        been done.
        """
        if bundle.get("kind") != BUNDLE_KIND:
            raise ValueError("Not a Pike tables bundle.")
        app = (await self.db.execute(select(App).where(App.id == app_id))).scalar_one_or_none()
        if app is None:
            raise ValueError(f"App {app_id} not found.")

        eid_map: dict[str, str] = {}  # old table/field eid -> new id
        created: list[dict] = []

        # Pass 1: create tables + their (non-system) fields, then load records.
        for tbl in bundle.get("tables", []):
            new_table = await self.tables.create_table(
                app_id, org_id,
                TableCreate(
                    name=await _unique_name(tbl["name"], org_id, self.db),
                    display_name=tbl.get("display_name"),
                    description=tbl.get("description"),
                ),
                actor_id,
            )
            eid_map[tbl["_eid"]] = new_table.id

            for fld in tbl.get("fields", []):
                # related_table_id is resolved in pass 2 (target table may not
                # exist yet); never carry a linked_form_id across (the form
                # isn't part of a table bundle).
                create = FieldCreate(**{a: fld.get(a) for a in _FIELD_ATTRS if fld.get(a) is not None})
                new_field = await self.fields.create_field(new_table.id, create, actor_id)
                eid_map[fld["_eid"]] = new_field.id

            await self._load_records(new_table.physical_table_name, tbl.get("records", []))
            created.append({"id": new_table.id, "name": new_table.name, "records": len(tbl.get("records", []))})

        # Pass 2: relink relation fields now that all tables exist.
        for tbl in bundle.get("tables", []):
            for fld in tbl.get("fields", []):
                rel_eid = fld.get("related_table_eid")
                if rel_eid and rel_eid in eid_map and fld["_eid"] in eid_map:
                    await self.db.execute(
                        text("UPDATE fields SET related_table_id = :rt WHERE id = :fid"),
                        {"rt": eid_map[rel_eid], "fid": eid_map[fld["_eid"]]},
                    )

        # Pass 3: rebuild relationships among the imported tables.
        for rel in bundle.get("relationships", []):
            ft, tt = eid_map.get(rel["from_table_eid"]), eid_map.get(rel["to_table_eid"])
            if not (ft and tt):
                continue
            from app.services.designer_service import DesignerService
            await DesignerService(self.db).create_relationship(
                app_id,
                RelationshipCreate(
                    from_table_id=ft,
                    to_table_id=tt,
                    relationship_type=rel["relationship_type"],
                    fk_column_name=rel.get("fk_column_name"),
                    from_field_id=eid_map.get(rel.get("from_field_eid") or ""),
                    to_field_id=eid_map.get(rel.get("to_field_eid") or ""),
                ),
            )

        await self.db.commit()
        logger.info("import_tables_done", app_id=app_id, tables=len(created))
        return created

    # ------------------------------------------------------- import (the model)
    async def import_model(
        self,
        org_id: str,
        bundle: dict,
        actor_id: str | None,
        *,
        app_id: str | None = None,
        engine: AsyncEngine | None = None,
        data_db: AsyncSession | None = None,
        record_mode: str = "merge",
        stamp_version: bool = True,
        version_policy: str = "advance",
    ) -> dict:
        """Converge `org_id`'s data model onto the one in `bundle`.

        `version_policy`:
          * ``advance`` (default) — refuse unless the bundle's version is newer
            than the org's (`assert_advances`).
          * ``auto`` — for app PROMOTION, where several apps share one org
            model: target behind → converge + stamp; target at the same
            version → structure is already there, load only the reference
            rows; target ahead → leave the model alone and report it. The
            outcome is returned as ``action`` (import | records_only |
            skip_ahead).

        Converge, not copy: a table the org already has by name is matched and
        extended; a table it does not have is created; **nothing is ever
        dropped**. Dropping would be the wrong default by a wide margin — the
        thing on the other side of a removed column is somebody's records, and
        an import is not the place to decide they are expendable. What is
        missing from the target is reported, not acted on.

        `app_id` is optional: the model is org-scoped throughout, and an app
        named here is only stamped on the relationship rows this creates (as
        "drawn by"). Attachments need an app's storage, so with no app they
        are skipped and reported.

        Joins the caller's transaction and does not commit. The route owns the
        commit, so a model either lands whole AND at the right version, or not
        at all.
        """
        kind = bundle.get("kind")
        if kind != MODEL_BUNDLE_KIND:
            raise PikeException(
                code="BAD_BUNDLE",
                message=(
                    "This is not a Pike data model bundle"
                    + (f" (it says '{kind}')." if kind else ".")
                ),
                status_code=400,
            )

        models = DataModelService(self.db)
        incoming = (bundle.get("data_model_version") or {}).get("version_number")
        if version_policy == "auto" and incoming is not None:
            current = await models.latest_version_number(org_id)
            if current and current == incoming:
                loaded = await self.load_reference_records(org_id, bundle, record_mode=record_mode)
                return {
                    "action": "records_only", "created": [], "matched": [],
                    "fields_added": 0, "records": loaded, "attachments": 0,
                    "eid_map": {}, "phys_map": {}, "data_model_version": None,
                    "issues": self.issues,
                }
            if current and current > incoming:
                self._issue(
                    "data_model_ahead", f"v{incoming}",
                    f"This org's data model is already at version {current}, newer than "
                    f"the promoted version {incoming}; its structure and reference rows "
                    "were left as they are.",
                )
                return {
                    "action": "skip_ahead", "created": [], "matched": [],
                    "fields_added": 0, "records": {"written": 0, "deleted": 0},
                    "attachments": 0, "eid_map": {}, "phys_map": {},
                    "data_model_version": None, "issues": self.issues,
                }
        else:
            await models.assert_advances(org_id, incoming)

        org = (await self.db.execute(select(Org).where(Org.id == org_id))).scalar_one()
        result = await self.apply_tables(
            org_id=org_id,
            app_id=app_id,
            schema=org.db_schema,
            tables=bundle.get("tables", []),
            relationships=bundle.get("relationships", []),
            mode=MODE_CONVERGE,
            record_mode=record_mode,
            engine=engine,
            record_db=data_db,
            # Carries `_records_loader` / `_attachment_loader` when the bundle
            # came out of a zip; harmless when it did not.
            bundle=bundle,
        )

        # Stamped AFTER everything is written: the version's snapshot is taken
        # from the live model, so a stamp applied first would record the state
        # the import was about to change.
        version = None
        if stamp_version and incoming is not None:
            source_fp = (bundle.get("data_model_version") or {}).get("fingerprint")
            row = await models.publish_at(
                org_id, incoming, actor_id=actor_id,
                release_notes=(bundle.get("data_model_version") or {}).get("release_notes"),
                fingerprint=source_fp,
            )
            version = {"version_number": row.version_number, "fingerprint": row.fingerprint}
            if source_fp and source_fp != row.fingerprint:
                # Same number, different model. Not fatal — converging onto an
                # org that already had extra tables of its own legitimately
                # produces this — but the user has to know the number on this
                # org no longer proves equality with the source.
                self._issue(
                    "fingerprint_mismatch", f"v{incoming}",
                    "This org now reports data model version "
                    f"{incoming}, but its contents do not match the source "
                    "exactly — it holds tables or fields the bundle did not. "
                    "The version number alone no longer proves the two are "
                    "identical.",
                )

        logger.info(
            "import_model_done", org_id=org_id, app_id=app_id,
            created=len(result["created"]), matched=len(result["matched"]),
            fields_added=result["fields_added"], version=incoming,
        )
        return {**result, "action": "import", "data_model_version": version, "issues": self.issues}

    async def load_reference_records(
        self, org_id: str, bundle: dict, *, record_mode: str = "upsert",
    ) -> dict:
        """Load only the rows a model bundle carries (its opted-in reference
        tables) into the org's existing tables, matched by name. For a target
        whose model is already at the bundle's version, so its structure is
        there and only the data needs to move. Never touches structure."""
        rows = (await self.db.execute(
            select(Table.name, Table.physical_table_name).where(
                Table.org_id == org_id, Table.share_subscription_id.is_(None),  # never into a shared copy
            )
        )).all()
        phys_by_name = {name.lower(): phys for name, phys in rows}
        written = 0
        for td in bundle.get("tables", []):
            if not _wants_records(td):
                continue
            phys = phys_by_name.get(str(td.get("name") or "").lower())
            if not phys:
                self._issue(
                    "reference_table_missing", td.get("name") or "?",
                    f"Reference table '{td.get('name')}' doesn't exist in this org; its rows were skipped.",
                )
                continue
            stats = await self._load_records(phys, self._records_of(td, bundle) or [], record_mode=record_mode)
            written += stats["written"]
        return {"written": written, "deleted": 0}

    async def plan_model(self, org_id: str, manifest: dict) -> dict:
        """What `import_model` would do to `org_id`, without doing it.

        Read-only, and matched by the same case-insensitive name rule the
        import uses, so the preview cannot promise something the import then
        declines to do.

        Two of the answers matter more than the counts. `version_blocked` is
        whether `assert_advances` will refuse on arrival — worth knowing before
        an admin confirms, not after. And `columns_extra` names what the TARGET
        has and the bundle does not: converge never drops, so those columns
        survive, and saying so is the difference between a user expecting a
        mirror and a user expecting a merge.
        """
        kind = manifest.get("kind")
        if kind != MODEL_BUNDLE_KIND:
            raise PikeException(
                code="BAD_BUNDLE",
                message=(
                    "This is not a Pike data model bundle"
                    + (f" (it says '{kind}')." if kind else ".")
                ),
                status_code=400,
            )

        models = DataModelService(self.db)
        status = await models.status(org_id)
        incoming = (manifest.get("data_model_version") or {}).get("version_number")
        source_fp = (manifest.get("data_model_version") or {}).get("fingerprint")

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

        create: list[str] = []
        match: list[str] = []
        add_cols: list[dict] = []
        retype_cols: list[dict] = []
        extra_cols: list[dict] = []
        record_tables: list[str] = []

        for td in manifest.get("tables") or []:
            name = td.get("name") or "(unnamed)"
            if _wants_records(td):
                record_tables.append(name)
            existing = by_name.get(name.strip().lower())
            if existing is None:
                create.append(name)
                continue
            match.append(name)
            have = fields_by_table.get(existing.id, {})
            wanted_names = set()
            for fd in td.get("fields") or []:
                key = (fd.get("name") or "").strip().lower()
                wanted_names.add(key)
                ex = have.get(key)
                if ex is None:
                    if fd.get("is_system") or fd.get("is_primary_key"):
                        continue
                    add_cols.append({"table": name, "column": fd.get("name"),
                                     "to": fd.get("field_type")})
                elif (not fd.get("is_system") and not fd.get("is_primary_key")
                      and ex.field_type != fd.get("field_type")):
                    # Reported, never applied — see `_converge_fields`.
                    retype_cols.append({"table": name, "column": fd.get("name"),
                                        "from": ex.field_type, "to": fd.get("field_type")})
            for key, ex in have.items():
                if key in wanted_names or ex.is_system or ex.is_primary_key:
                    continue
                extra_cols.append({"table": name, "column": ex.name, "from": ex.field_type})

        return {
            "kind": kind,
            "version": {
                "bundle": incoming,
                "target": status["version_number"],
                "blocked": bool(
                    incoming and status["version_number"]
                    and status["version_number"] >= incoming
                ),
            },
            "fingerprint": {
                "bundle": source_fp,
                "target": status["current_fingerprint"],
                "target_drifted": status["drifted"],
            },
            "tables": {"create": create, "match": match},
            "columns": {"add": add_cols, "retype_refused": retype_cols},
            "columns_extra": extra_cols,
            "relationships": {"add": len(manifest.get("relationships") or [])},
            "records": {
                "tables": record_tables,
                "estimate": (manifest.get("counts") or {}).get("records", 0),
            },
            # Said plainly because it is the one promise this import makes that
            # an app sync used to break.
            "drops": [],
        }

    # ------------------------------------------------------------ shared writer
    async def apply_tables(
        self,
        *,
        org_id: str,
        app_id: str | None,
        schema: str | None,
        tables: list[dict],
        relationships: list[dict],
        mode: str,
        record_mode: str = "merge",
        engine: AsyncEngine | None = None,
        record_db: AsyncSession | None = None,
        eid_map: dict[str, str] | None = None,
        phys_map: dict[str, str] | None = None,
        bundle: dict | None = None,
    ) -> dict:
        """Write a bundle's tables, fields, relationships and rows into an org.

        The one implementation behind both bundle kinds. There used to be three
        near-identical table reconcilers — app import, app sync, and the Tables
        page — and the differences between them were accidents rather than
        decisions, which is where create-vs-sync divergence kept coming from.

        `mode` is the only real variation: `copy` always makes a new table,
        `converge` matches one the org already has by name. Everything after
        that point is shared.

        Fills `eid_map` (source table/field eid → target id) and `phys_map`
        (source physical name → target physical name). Both are the import's
        currency: every app artifact resolves its table through `eid_map`, and
        stored view / lookup / rule SQL is repointed through `phys_map`.

        `bundle` is the whole file this `tables` list came out of, and is needed
        only for the two things too large to be in it: `_records_loader`, which
        reads a table's rows from the archive on demand, and the attachments its
        record cells point at. Omitted, `tables[i].records` is the only row
        source and no files are copied — which is exactly what the in-memory
        `pike-tables` path wants.
        """
        eid_map = eid_map if eid_map is not None else {}
        phys_map = phys_map if phys_map is not None else {}
        record_db = record_db or self.db

        used_bases = await self._claimed_bases(org_id, schema, record_db)
        org_tables = (await self.db.execute(
            select(Table).where(Table.org_id == org_id)
        )).scalars().all()
        used_names = {t.name for t in org_tables}
        by_name = {(t.name or "").strip().lower(): t for t in org_tables}

        created: list[dict] = []
        matched: list[dict] = []
        fields_added = 0
        phys_by_eid: dict[str, str] = {}

        # ── Pass 1: tables and their fields ──────────────────────────────────
        replica_eids: set[str] = set()
        for td in tables:
            existing = (
                by_name.get((td.get("name") or "").strip().lower())
                if mode == MODE_CONVERGE else None
            )
            if existing is not None and existing.share_subscription_id:
                # A read-only copy of another org's shared table: bind to it so
                # links resolve, but never change its schema or rows.
                eid_map[td["_eid"]] = existing.id
                phys = existing.physical_table_name
                replica_eids.add(td["_eid"])
                matched.append({"id": existing.id, "name": existing.name, "fields_added": 0, "shared_copy": True})
                self._issue(
                    "shared_copy_kept", existing.name,
                    f"'{existing.name}' here is a read-only copy of a table another organization "
                    "shares, so the bundle's version of it was not applied.",
                )
            elif existing is not None:
                eid_map[td["_eid"]] = existing.id
                phys = existing.physical_table_name
                added = await self._converge_fields(existing, td, eid_map, engine)
                fields_added += added
                matched.append({"id": existing.id, "name": existing.name, "fields_added": added})
            else:
                phys = await self._create_table(
                    org_id=org_id, schema=schema, td=td,
                    used_bases=used_bases, used_names=used_names,
                    eid_map=eid_map, engine=engine,
                )
                created.append({"id": eid_map[td["_eid"]], "name": td["name"]})
            phys_by_eid[td["_eid"]] = phys
            if td.get("_physical"):
                phys_map[td["_physical"]] = phys

        # ── Pass 2: relation fields, now that every table exists ─────────────
        for td in tables:
            for fd in td.get("fields", []):
                target_eid = fd.get("_related_table_eid") or fd.get("related_table_eid")
                new_fid = eid_map.get(fd["_eid"])
                new_tid = eid_map.get(target_eid or "")
                if target_eid and new_fid and new_tid:
                    await self.db.execute(
                        text("UPDATE fields SET related_table_id = :rt WHERE id = :fid"),
                        {"rt": new_tid, "fid": new_fid},
                    )
                # A text/uuid link column names its linked table inside
                # link_config — repoint it the same way.
                cfg = fd.get("link_config")
                if new_fid and isinstance(cfg, dict) and cfg.get("table_id") in eid_map:
                    await self.db.execute(
                        text("UPDATE fields SET link_config = CAST(:lc AS json) WHERE id = :fid"),
                        {"lc": json.dumps({**cfg, "table_id": eid_map[cfg["table_id"]]}), "fid": new_fid},
                    )

        # ── Pass 3: relationships ────────────────────────────────────────────
        await self._apply_relationships(
            relationships, app_id=app_id, mode=mode, eid_map=eid_map, engine=engine,
            # The TABLE ids specifically — `eid_map` also holds field ids, and
            # the duplicate check below must not be answered by a coincidence.
            table_ids=[eid_map[e] for e in phys_by_eid],
        )

        # ── Pass 4: attachments, before the rows that reference them ─────────
        # The files have to exist, and their new ids have to be known, before a
        # record cell holding `pikeblob:{id}` can be rewritten to point at them.
        att_map: dict[str, str] = {}
        if bundle is not None and bundle.get("attachments"):
            if app_id:
                att_map = await self._import_attachments(app_id, bundle, eid_map, record_db)
            else:
                self._issue(
                    "attachments_skipped", "attachments",
                    "Files are kept in an app's storage, and this import has no app, "
                    "so the bundle's attachments were not imported.",
                )

        # ── Pass 5: records ──────────────────────────────────────────────────
        # Last, and that order is not cosmetic. The FK / junction helpers above
        # run on their OWN engine connection, so uncommitted inserts held by
        # this session would block that DDL forever — a cross-connection
        # deadlock with no timeout.
        records = {"written": 0, "deleted": 0}
        saw_orphan_refs = False
        for td in tables:
            if not _wants_records(td) or td["_eid"] in replica_eids:
                continue  # schema only for this table, or a shared copy
            rows = self._records_of(td, bundle)
            if att_map:
                rows = _remap_blob_refs(rows, att_map)
            elif not saw_orphan_refs and _has_blob_refs(rows):
                # Cells naming files the bundle did not bring. Left as they are
                # rather than cleared: the ids are the only remaining evidence
                # of what was attached, and a re-import with attachments on is
                # the fix. Reported once, not once per table.
                saw_orphan_refs = True
                self._issue(
                    "attachments_missing", "records",
                    "Some record cells reference files that this bundle does not "
                    "carry. Re-export with attachments included to bring them across.",
                )
            stats = await self._load_records(
                phys_by_eid[td["_eid"]], rows or [], record_mode=record_mode,
            )
            records["written"] += stats["written"]
            records["deleted"] += stats["deleted"]

        return {
            "created": created,
            "matched": matched,
            "fields_added": fields_added,
            "records": records,
            "attachments": len(att_map),
            "eid_map": eid_map,
            "phys_map": phys_map,
        }

    @staticmethod
    def _records_of(td: dict, bundle: dict | None) -> list[dict]:
        """One table's rows, from wherever this bundle keeps them.

        A JSON bundle inlines them under `records`. A zip keeps them in
        `records/{table_eid}.jsonl` and the reader attaches `_records_loader`,
        so a large table is only in memory for the one INSERT pass consuming it.
        """
        inline = td.get("records")
        if inline:
            return inline
        loader = (bundle or {}).get("_records_loader")
        if loader is not None:
            return loader(td["_eid"])
        return []

    async def _import_attachments(
        self, app_id: str, bundle: dict, eid_map: dict, record_db: AsyncSession,
    ) -> dict[str, str]:
        """Copy the bundle's files into the TARGET app's storage and create its
        own `attachments` rows. Returns old attachment id → new id, which is
        what `_remap_blob_refs` rewrites record cells with.

        The target app gets fresh `apps/{app_id}/{uuid}/{filename}` blob keys —
        the source's keys are never reused. That is what keeps the per-app access
        model intact: an imported app can only ever read blobs written under its
        own prefix, through its own configured backend.

        Failures here are reported, not fatal. A model whose files did not come
        across is still a usable model; one that refuses to import at all is not.
        """
        entries = bundle.get("attachments") or []
        if not entries:
            return {}
        loader = bundle.get("_attachment_loader")
        if loader is None:
            # A manifest that lists attachments with no container behind it — a
            # hand-edited bundle, a truncated download, or the JSON form, which
            # has nowhere to put bytes.
            self._issue(
                "attachments_unavailable", "attachments",
                f"The bundle lists {len(entries)} file(s) but carries no file data. "
                "File cells in the imported tables will not resolve.",
            )
            return {}

        from app.services.storage.factory import get_storage_backend

        backend = await get_storage_backend(self.db, app_id)
        if backend is None:
            self._issue(
                "attachments_unavailable", "attachments",
                f"{len(entries)} file(s) could not be imported because this app has "
                "no blob storage configured. Configure the Azure Blob integration "
                "and re-import to bring the files across.",
            )
            return {}

        import uuid as _uuid

        att_map: dict[str, str] = {}
        for att in entries:
            old_id = att.get("_eid")
            filename = att.get("filename") or "file"
            data = loader(old_id, filename)
            if data is None:
                self._issue(
                    "attachment_skipped", filename,
                    "The bundle does not contain this file's data.",
                )
                continue
            new_id = str(_uuid.uuid4())
            blob_key = f"apps/{app_id}/{_uuid.uuid4()}/{filename}"
            try:
                await backend.upload(
                    blob_key, data, att.get("content_type") or "application/octet-stream"
                )
            except Exception as exc:  # noqa: BLE001 — one file, not the import
                self._issue("attachment_skipped", filename, str(exc))
                continue
            record_db.add(Attachment(
                id=new_id,
                app_id=app_id,
                # Record ids are preserved by the import, so the row- and
                # table-level file access checks keep working: remap the table
                # to this org's, carry the record id verbatim.
                table_id=eid_map.get(att.get("_table_eid") or ""),
                record_id=att.get("_record_id"),
                blob_key=blob_key,
                filename=filename,
                content_type=att.get("content_type") or "application/octet-stream",
                size=att.get("size") or len(data),
                is_svg=bool(att.get("is_svg")),
            ))
            att_map[old_id] = new_id
        await record_db.flush()
        return att_map

    async def _claimed_bases(
        self, org_id: str, schema: str | None, record_db: AsyncSession,
    ) -> set[str]:
        """Every unqualified physical table name already taken in the org schema.

        Two sources, unioned. The `tables` rows are the obvious one. The live
        `information_schema` is the one that matters after a failure: the
        `*_safe` DDL helpers commit on their own connections, so a rolled-back
        import leaves real tables behind with no metadata row. Trusting the
        metadata alone, the next import issues `CREATE TABLE IF NOT EXISTS`
        against that orphan, gets a silent no-op, and writes its records into
        the leftover — which is how one app ends up reading another's data.
        """
        rows = (await self.db.execute(
            select(Table.physical_table_name).where(Table.org_id == org_id)
        )).all()
        claimed = {
            row[0].split(".", 1)[1] if "." in row[0] else row[0]
            for row in rows if row[0]
        }
        if schema:
            try:
                live = (await record_db.execute(
                    text("SELECT table_name FROM information_schema.tables "
                         "WHERE table_schema = :s"),
                    {"s": schema},
                )).all()
                claimed |= {r[0] for r in live if r[0]}
            except Exception as exc:  # noqa: BLE001 — dedup still works without it
                logger.warning("claimed_bases_probe_failed", schema=schema, error=str(exc))
        return claimed

    async def _create_table(
        self, *, org_id: str, schema: str | None, td: dict,
        used_bases: set[str], used_names: set[str],
        eid_map: dict[str, str], engine: AsyncEngine | None,
    ) -> str:
        """Create one bundle table — metadata row, physical table, system fields
        and user fields/columns. Returns the new physical table name."""
        import uuid as _uuid

        from app.services.table_service import _SYSTEM_FIELD_DEFS

        new_tbl_id = eid_map.get(td["_eid"]) or str(_uuid.uuid4())
        eid_map[td["_eid"]] = new_tbl_id

        base = unique_table_name(slugify(td["name"], fallback="table"), used_bases)
        used_bases.add(base)
        name = unique_display_table_name(td["name"], used_names)
        used_names.add(name)
        phys = f"{schema}.{base}" if schema else base

        self.db.add(Table(
            id=new_tbl_id, org_id=org_id, name=name,
            display_name=td.get("display_name"), description=td.get("description"),
            display_field=td.get("display_field"),
            physical_table_name=phys,
        ))
        await self.db.flush()

        if engine:
            await ProvisioningService.create_physical_table_safe(engine, phys, db=self.db)
            self._created_physical.append(("table", phys))
        else:
            await ProvisioningService(self.db).create_physical_table(phys)

        # System field metadata (id + audit columns), mirroring what
        # `TableService.create_table` seeds. Without these rows the imported
        # table has physical columns that never appear in a column picker.
        sysfield_id_by_name: dict[str, str] = {}
        for sf in _SYSTEM_FIELD_DEFS:
            sid = str(_uuid.uuid4())
            sysfield_id_by_name[sf["name"]] = sid
            self.db.add(Field(id=sid, table_id=new_tbl_id, is_system=True, is_indexed=False, **sf))
        await self.db.flush()

        for fd in td.get("fields", []):
            if fd.get("is_system") or fd.get("is_primary_key"):
                # Point the source eid at the system field just created, matched
                # by name. A relationship onto a parent's `id` has to resolve to
                # a field that exists here, not the source's stale id — which
                # would fail `from_field_id`'s FK outright.
                eid_map[fd["_eid"]] = sysfield_id_by_name.get(fd["name"], fd["_eid"])
                continue
            await self._create_field(new_tbl_id, phys, td["name"], fd, eid_map, engine)

        return phys

    async def _create_field(
        self, table_id: str, phys: str, table_name: str, fd: dict,
        eid_map: dict[str, str], engine: AsyncEngine | None,
    ) -> None:
        """Add one user field: the `fields` row, then its physical column."""
        import uuid as _uuid

        new_fid = eid_map.get(fd["_eid"]) or str(_uuid.uuid4())
        eid_map[fd["_eid"]] = new_fid
        self.db.add(Field(
            id=new_fid, table_id=table_id, name=fd["name"], label=fd.get("label"),
            field_type=fd["field_type"],
            is_required=fd.get("is_required", False),
            is_unique=fd.get("is_unique", False),
            is_indexed=fd.get("is_indexed", False),
            is_readonly=fd.get("is_readonly", False),
            is_system=False, is_primary_key=False,
            # For a lookup field this holds the SOURCE lookup_id; an app import
            # remaps it in a later pass, once lookups exist.
            formula=fd.get("formula"),
            related_table_id=None,  # resolved once every table exists
            linked_form_id=fd.get("linked_form_id"),
            display_order=fd.get("display_order", 0),
            default_value=fd.get("default_value"),
            # auto_populate rules reference field NAMES, so they transfer as-is.
            auto_populate=fd.get("auto_populate"),
            link_config=fd.get("link_config"),
            result_format=fd.get("result_format"),
            sequence_config=fd.get("sequence_config"),
        ))
        await self.db.flush()

        # Relation fields have no column of their own — the link lives in the
        # relationship's FK column or junction table.
        if fd["field_type"] == "relation":
            return

        if engine:
            ok = await ProvisioningService.add_column_safe(
                engine, phys, fd["name"], fd["field_type"],
                fd.get("is_unique", False), fd.get("is_indexed", False), db=self.db,
            )
            if ok:
                self._created_physical.append(("column", f"{phys}:{fd['name'].lower()}"))
            else:
                # The `fields` row exists but the column does not, so every
                # value for it would be dropped on the record pass without a
                # word. Say so.
                self._issue(
                    "column_not_created", f"{table_name}.{fd['name']}",
                    f"The {fd['field_type']} column could not be created; "
                    "any data for it was not imported.",
                    severity="error",
                )
            return

        try:
            await ProvisioningService(self.db).add_column(
                phys, fd["name"], fd["field_type"],
                fd.get("is_unique", False), fd.get("is_indexed", False),
            )
        except Exception as exc:  # noqa: BLE001 — one column must not sink the import
            logger.warning("import_ddl_failed_fallback", error=str(exc))
            self._issue(
                "column_not_created", f"{table_name}.{fd['name']}", str(exc), severity="error",
            )

    async def _converge_fields(
        self, existing: Table, td: dict, eid_map: dict[str, str],
        engine: AsyncEngine | None,
    ) -> int:
        """Bring a table the org already has up to the bundle's shape.

        Adds what is missing, maps every incoming field eid onto a real target
        field, and changes nothing that is already there. Returns how many
        fields were added.

        A field whose TYPE differs is reported, not altered. Retyping a live
        column is a data migration — it can truncate, fail halfway, or quietly
        coerce — and nothing in an import knows enough about the existing rows
        to make that call on the user's behalf.
        """
        rows = (await self.db.execute(
            select(Field).where(Field.table_id == existing.id)
        )).scalars().all()
        by_name = {(f.name or "").strip().lower(): f for f in rows}

        added = 0
        for fd in td.get("fields", []):
            match = by_name.get((fd.get("name") or "").strip().lower())
            if match is not None:
                eid_map[fd["_eid"]] = match.id
                if (not fd.get("is_system") and not fd.get("is_primary_key")
                        and match.field_type != fd.get("field_type")):
                    self._issue(
                        "field_type_mismatch", f"{existing.name}.{fd['name']}",
                        f"The bundle has this field as {fd.get('field_type')} but this "
                        f"org has it as {match.field_type}. It was left as it is — "
                        "changing the type of a column that already holds data is a "
                        "migration, not an import.",
                    )
                continue
            if fd.get("is_system") or fd.get("is_primary_key"):
                # The target provisioned its own system fields when the table
                # was made. One the bundle names and this org lacks is a
                # platform-version difference, not the user's business.
                continue
            await self._create_field(
                existing.id, existing.physical_table_name, existing.name, fd, eid_map, engine,
            )
            added += 1
        return added

    async def _apply_relationships(
        self, relationships: list[dict], *, app_id: str | None, mode: str,
        eid_map: dict[str, str], engine: AsyncEngine | None,
        table_ids: list[str],
    ) -> None:
        """Rebuild relationships, provisioning the FK column or junction table
        each one needs.

        In `converge` mode an equivalent relationship already present between
        the same two tables is left alone — re-importing a model must not stack
        a second FK column beside the one it made last time. Equivalence is
        (ends, type, FK column), which is what the physical shape depends on.
        """
        import uuid as _uuid

        existing_keys: set[tuple] = set()
        if mode == MODE_CONVERGE:
            if table_ids:
                rows = (await self.db.execute(
                    select(TableRelationship).where(
                        TableRelationship.from_table_id.in_(table_ids)
                    )
                )).scalars().all()
                existing_keys = {
                    (r.from_table_id, r.to_table_id, r.relationship_type, r.fk_column_name)
                    for r in rows
                }

        for rd in relationships:
            from_tbl = eid_map.get(rd.get("_from_table_eid") or rd.get("from_table_eid") or "")
            to_tbl = eid_map.get(rd.get("_to_table_eid") or rd.get("to_table_eid") or "")
            if not (from_tbl and to_tbl):
                # An end this bundle did not carry. Nothing to point at.
                continue
            rel_type = rd["relationship_type"]
            fk_col = rd.get("fk_column_name")
            if (from_tbl, to_tbl, rel_type, fk_col) in existing_keys:
                continue
            existing_keys.add((from_tbl, to_tbl, rel_type, fk_col))

            new_rel_id = str(_uuid.uuid4())
            from_phys = (await self.db.execute(
                select(Table.physical_table_name).where(Table.id == from_tbl)
            )).scalar()
            to_phys = (await self.db.execute(
                select(Table.physical_table_name).where(Table.id == to_tbl)
            )).scalar()

            rel = TableRelationship(
                id=new_rel_id, app_id=app_id,
                from_table_id=from_tbl, to_table_id=to_tbl,
                from_field_id=eid_map.get(
                    rd.get("_from_field_eid") or rd.get("from_field_eid") or ""
                ),
                to_field_id=eid_map.get(
                    rd.get("_to_field_eid") or rd.get("to_field_eid") or ""
                ),
                relationship_type=rel_type,
                fk_column_name=fk_col,
                junction_table_name=None,
                canvas_x=rd.get("canvas_x", 0),
                canvas_y=rd.get("canvas_y", 0),
            )

            junction = rd.get("junction_table_name")
            if rel_type == "many_to_many" and junction and from_phys and to_phys:
                # A fresh junction name in the schema that owns the endpoints —
                # unqualified, it would land in shared `public`.
                new_junction = junction_table_name(new_rel_id, schema_of(from_phys))
                rel.junction_table_name = new_junction
                if engine:
                    if await ProvisioningService.create_junction_table_safe(
                        engine, new_junction, from_phys, to_phys
                    ):
                        self._created_physical.append(("junction", new_junction))
                    else:
                        self._issue(
                            "relationship_not_created", new_junction,
                            "The junction table for this many-to-many relationship "
                            "could not be created; linked rows were not imported.",
                            severity="error",
                        )
                else:
                    try:
                        await ProvisioningService(self.db).create_junction_table(
                            new_junction, from_phys, to_phys
                        )
                    except Exception as exc:  # noqa: BLE001
                        self._issue("relationship_not_created", new_junction, str(exc), "error")
            elif fk_col and from_phys and to_phys:
                if engine:
                    if await ProvisioningService.add_fk_column_safe(
                        engine, from_phys, fk_col, to_phys, db=self.db
                    ):
                        self._created_physical.append(("column", f"{from_phys}:{fk_col.lower()}"))
                    else:
                        self._issue(
                            "relationship_not_created", f"{from_phys}.{fk_col}",
                            "The foreign-key column for this relationship could not be "
                            "created; links stored in it were not imported.",
                            severity="error",
                        )
                else:
                    try:
                        await ProvisioningService(self.db).add_fk_column(
                            from_phys, fk_col, to_phys
                        )
                    except Exception as exc:  # noqa: BLE001
                        self._issue(
                            "relationship_not_created", f"{from_phys}.{fk_col}", str(exc), "error",
                        )

            self.db.add(rel)
            await self.db.flush()

    async def _load_records(
        self, phys: str, records: list[dict], *, record_mode: str = "merge",
    ) -> dict:
        """Insert records preserving their original ids. Values arrive from the
        bundle as JSON (ISO strings / numbers), so each is coerced back to a
        native type using the *physical* column's Postgres type — that covers
        platform audit columns (created_on/created_at/…) as well as user fields,
        regardless of metadata. Actor columns are always dropped (the source
        user may not exist in the target app).

        `record_mode` decides what happens to rows the target already has:

        * **merge** (default) — `ON CONFLICT (id) DO NOTHING`. Additive: an
          existing row keeps the target's version, and a row the source deleted
          stays. Re-importing the same bundle is a no-op.
        * **replace** — `ON CONFLICT (id) DO UPDATE` over every carried column,
          then delete every row whose id is not in the bundle, so the table
          ends up mirroring it. An EMPTY `records` list therefore empties the
          table; that is the point, and why the empty case is not short-circuited.

        Returns `{"written": n, "deleted": n}`.
        """
        if not records and record_mode != "replace":
            return {"written": 0, "deleted": 0}
        # Authoritative column types straight from the new physical table.
        cols_res = await self.db.execute(
            text("SELECT column_name, data_type FROM information_schema.columns "
                 "WHERE table_schema = split_part(:p,'.',1) AND table_name = split_part(:p,'.',2)"),
            {"p": phys},
        )
        col_type = {r[0]: _pg_to_field_type(r[1]) for r in cols_res.fetchall()}
        if not col_type:
            # No such physical table — a failed CREATE upstream. Say so rather
            # than silently discarding every row for it.
            logger.warning("load_records_no_columns", table=phys, records=len(records))
            return {"written": 0, "deleted": 0}

        # Group by the exact column set so each group is one executemany. Rows
        # in a bundle are near-identical in shape, so this is usually 1 group.
        by_shape: dict[tuple[str, ...], list[dict]] = {}
        ids: list[str] = []
        for rec in records:
            data = {}
            for k, v in rec.items():
                if k in _SYSTEM_COLS or k not in col_type:
                    continue
                if isinstance(v, str) and col_type[k] in _TYPED:
                    v = _coerce(v, col_type[k])
                data[k] = v
            if "id" not in data:
                continue
            ids.append(data["id"])
            by_shape.setdefault(tuple(sorted(data)), []).append(data)

        written = 0
        for keys, rows in by_shape.items():
            col_list = ", ".join(f'"{c}"' for c in keys)
            placeholders = ", ".join(f":{c}" for c in keys)
            # upsert: like replace for the rows carried, but never deletes —
            # promoted REFERENCE data, where a changed row must reach the
            # target and a row only the target has must survive.
            if record_mode in ("replace", "upsert"):
                assign = ", ".join(f'"{c}" = EXCLUDED."{c}"' for c in keys if c != "id")
                conflict = (
                    f"DO UPDATE SET {assign}" if assign else "DO NOTHING"
                )
            else:
                conflict = "DO NOTHING"
            stmt = text(
                f"INSERT INTO {phys} ({col_list}) VALUES ({placeholders}) "
                f"ON CONFLICT (id) {conflict}"
            )
            # executemany: one round trip per chunk instead of per row. Chunked
            # so a large table never builds one unbounded parameter batch.
            for start in range(0, len(rows), _INSERT_CHUNK):
                chunk = rows[start:start + _INSERT_CHUNK]
                await self.db.execute(stmt, chunk)
                written += len(chunk)

        deleted = 0
        if record_mode == "replace":
            if ids:
                # `id <> ALL(:ids)` keeps the id list as ONE array parameter —
                # an expanding IN would emit a placeholder per row.
                res = await self.db.execute(
                    text(f"DELETE FROM {phys} WHERE id <> ALL(:ids)").bindparams(
                        bindparam("ids", type_=ARRAY(String))
                    ),
                    {"ids": ids},
                )
            else:
                res = await self.db.execute(text(f"DELETE FROM {phys}"))
            deleted = res.rowcount or 0

        return {"written": written, "deleted": deleted}


def _field_out(f: Field) -> dict:
    """One field, shaped as a 1.x app bundle shaped it.

    Matching that shape exactly is what keeps the compatibility shim a lift
    rather than a translation — see `export_model`. System and primary-key
    fields ARE carried, unlike in `export_tables`: the importer matches them to
    the ones it provisions itself, and a relationship pointing at a parent's `id`
    needs that eid to resolve to something.
    """
    return {
        "_eid": f.id,
        "name": f.name,
        "label": f.label,
        "field_type": f.field_type,
        "is_required": f.is_required,
        "is_unique": f.is_unique,
        "is_indexed": f.is_indexed,
        "is_readonly": f.is_readonly,
        "is_system": f.is_system,
        "is_primary_key": f.is_primary_key,
        # For a formula field this is the expression; for a lookup field it is
        # the SOURCE lookup_id, which an app import remaps once lookups exist.
        "formula": f.formula,
        "_related_table_eid": f.related_table_id,
        "linked_form_id": f.linked_form_id,
        "display_order": f.display_order,
        "default_value": f.default_value,
        "auto_populate": f.auto_populate,
        # Link target ids (table_id / lookup_id) are SOURCE ids: table ids are
        # rewritten in pass 2 below, lookup ids by the app import once the
        # lookups exist.
        "link_config": f.link_config,
        "result_format": f.result_format,
        "sequence_config": f.sequence_config,
    }


def _relationship_out(r: TableRelationship) -> dict:
    return {
        "_eid": r.id,
        "_from_table_eid": r.from_table_id,
        "_to_table_eid": r.to_table_id,
        "_from_field_eid": r.from_field_id,
        "_to_field_eid": r.to_field_id,
        "relationship_type": r.relationship_type,
        "fk_column_name": r.fk_column_name,
        "junction_table_name": r.junction_table_name,
        "canvas_x": r.canvas_x,
        "canvas_y": r.canvas_y,
    }


def _json_safe(v):
    """Make a DB value JSON-serializable for the bundle."""
    import datetime
    import decimal
    import uuid
    if isinstance(v, (datetime.datetime, datetime.date)):
        return v.isoformat()
    if isinstance(v, decimal.Decimal):
        return str(v)
    if isinstance(v, uuid.UUID):
        return str(v)
    return v


async def _unique_name(name: str, org_id: str, db) -> str:
    """create_table handles physical-name collisions; this just avoids an
    imported table claiming a logical name already in use.

    Scoped to the ORG, not the destination app, because that is the scope of the
    rule it exists to stay ahead of: `TableService.create_table` refuses a name
    any table in the org already holds, since tables are visible org-wide and
    pickers, workflow `query_table()` and Builder AI all resolve them by name.
    Asking only about the destination app made importing a bundle into a SIBLING
    app a guaranteed 500 — the source table's name is taken, the per-app query
    never saw it, and the name came back unsuffixed for `create_table` to reject.
    """
    existing = {r[0] for r in (await db.execute(
        select(Table.name).where(Table.org_id == org_id)
    )).all()}
    if name not in existing:
        return name
    i = 2
    while f"{name} ({i})" in existing:
        i += 1
    return f"{name} ({i})"
