"""The org's data model as a versioned, comparable asset.

Tables stopped belonging to apps, which left the data model an org asset with
no way to say what state it is in. `AppVersion` answers that for an app; this
answers it for the schema underneath — so "does staging hold the same model as
production" stops being a question you answer by eye.

Two things carry the answer, and they are not redundant:

* **`version_number`** — the human-facing release. An import lands the target on
  the SOURCE bundle's number rather than its own next one, so "v7" names one
  model in every org and every environment. Same reasoning as
  `PublishingService.publish_at`.
* **`fingerprint`** — a SHA-256 over the NORMALISED model. The number says what
  was published; the fingerprint says what is actually there. Comparing the two
  catches the case the number cannot see: someone adding a column by hand after
  v7 went out, leaving an org that still calls itself v7 while holding something
  else.

What the fingerprint covers is a deliberate, narrow choice — see `_normalise`.
"""

from __future__ import annotations

import hashlib
import json

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import PikeException
from app.core.logger import get_logger
from app.models.data_model_version import DataModelVersion
from app.models.field import Field
from app.models.relationship import TableRelationship
from app.models.table import Table

logger = get_logger(__name__)


def _normalise(tables: list[Table], fields: list[Field], rels: list[TableRelationship]) -> dict:
    """The model reduced to what "the same schema" actually means.

    Everything here is keyed by NAME, never by id or physical table name: both
    are regenerated on every import, so including either would make two orgs
    built from the same bundle fingerprint differently — which is the one thing
    this must not do.

    Included, because changing any of them changes what the model can store or
    how it behaves: table names, each non-system field's name, type, required /
    unique flags, formula and related-table name, and each relationship's ends,
    type and FK column.

    Excluded, because they vary legitimately between two installs of the same
    model, or carry no structural meaning: ids, physical names, canvas
    coordinates, timestamps, display order, and free text (`label`,
    `description`). A renamed label is a UI edit; an added column is not.

    System fields are excluded because the platform creates them, so they are
    identical everywhere by construction and only add noise.
    """
    name_by_table_id = {t.id: (t.name or "").strip().lower() for t in tables}

    fields_by_table: dict[str, list[Field]] = {}
    for f in fields:
        if f.is_system:
            continue
        fields_by_table.setdefault(f.table_id, []).append(f)

    tables_out = []
    for t in tables:
        tables_out.append({
            "name": name_by_table_id[t.id],
            "fields": sorted(
                (
                    {
                        "name": (f.name or "").strip().lower(),
                        "type": f.field_type,
                        "required": bool(f.is_required),
                        "unique": bool(f.is_unique),
                        "formula": f.formula or None,
                        # By name, for the same reason the table is: the id
                        # differs per install, the relationship does not.
                        "related": name_by_table_id.get(f.related_table_id or ""),
                    }
                    for f in fields_by_table.get(t.id, [])
                ),
                key=lambda d: d["name"],
            ),
        })

    rels_out = sorted(
        (
            {
                "from": name_by_table_id.get(r.from_table_id or ""),
                "to": name_by_table_id.get(r.to_table_id or ""),
                "type": r.relationship_type,
                "fk": r.fk_column_name or None,
            }
            for r in rels
        ),
        key=lambda d: (d["from"] or "", d["to"] or "", d["type"] or "", d["fk"] or ""),
    )

    return {
        "tables": sorted(tables_out, key=lambda d: d["name"]),
        "relationships": rels_out,
    }


def fingerprint_of(normalised: dict) -> str:
    """SHA-256 of the canonical JSON encoding of `_normalise`'s output.

    `sort_keys` and the tight separators are what make this reproducible across
    Python versions and machines — without them the same model could hash two
    ways and the comparison would be worthless.
    """
    canonical = json.dumps(normalised, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class DataModelService:
    def __init__(self, db: AsyncSession):
        self.db = db

    # ── Reading the live model ──────────────────────────────────────────────

    async def snapshot(self, org_id: str) -> dict:
        """The org's current model, normalised. Also what a version stores, so
        a later diff of two versions compares like with like."""
        tables = (await self.db.execute(
            # Replicas of other orgs' shared tables aren't this org's model.
            select(Table).where(Table.org_id == org_id, Table.share_subscription_id.is_(None))
        )).scalars().all()
        table_ids = [t.id for t in tables]

        fields: list[Field] = []
        rels: list[TableRelationship] = []
        if table_ids:
            fields = (await self.db.execute(
                select(Field).where(Field.table_id.in_(table_ids))
            )).scalars().all()
            # Scoped by TABLE, not by app. `TableRelationship.app_id` still
            # exists, but a relationship between two org tables belongs to the
            # model, not to whichever app happened to draw it — and scoping by
            # app is why an app export could ship a table without the
            # relationship that gives it meaning.
            rels = (await self.db.execute(
                select(TableRelationship).where(
                    TableRelationship.from_table_id.in_(table_ids)
                )
            )).scalars().all()

        return _normalise(tables, fields, rels)

    async def fingerprint(self, org_id: str) -> str:
        return fingerprint_of(await self.snapshot(org_id))

    # ── Versions ────────────────────────────────────────────────────────────

    async def latest(self, org_id: str) -> DataModelVersion | None:
        """The highest-numbered version, which is the one that defines "where
        this org is". Read by number rather than by a current-version pointer
        so retiring or re-pointing a version cannot make the max ambiguous."""
        return (await self.db.execute(
            select(DataModelVersion)
            .where(DataModelVersion.org_id == org_id)
            .order_by(DataModelVersion.version_number.desc())
            .limit(1)
        )).scalar_one_or_none()

    async def latest_version_number(self, org_id: str) -> int:
        return (await self.db.execute(
            select(func.max(DataModelVersion.version_number))
            .where(DataModelVersion.org_id == org_id)
        )).scalar_one_or_none() or 0

    async def status(self, org_id: str) -> dict:
        """Where this org's model stands: the published version, the
        fingerprint it was published with, the fingerprint it has NOW, and
        whether those two have parted company.

        `drifted` is the reason both columns exist. An org can sit at v7 and no
        longer be v7 — one hand-added column does it — and every comparison
        against another install is then a lie. A never-published org is not
        drifted; it is simply unversioned.
        """
        current = await self.fingerprint(org_id)
        version = await self.latest(org_id)
        return {
            "version_number": version.version_number if version else None,
            "published_fingerprint": version.fingerprint if version else None,
            "published_at": version.created_at.isoformat() if version else None,
            "release_notes": version.release_notes if version else None,
            "current_fingerprint": current,
            "drifted": bool(version and version.fingerprint != current),
        }

    async def publish(
        self, org_id: str, actor_id: str | None = None, release_notes: str | None = None,
    ) -> DataModelVersion:
        """Mint the next version from the model as it stands right now."""
        from app.services.platform_settings import assert_manual_publishing_allowed
        await assert_manual_publishing_allowed(self.db, "publish a data model version")
        return await self._write_version(
            org_id,
            await self.latest_version_number(org_id) + 1,
            actor_id,
            release_notes,
        )

    async def publish_at(
        self,
        org_id: str,
        version_number: int,
        actor_id: str | None = None,
        release_notes: str | None = None,
        fingerprint: str | None = None,
    ) -> DataModelVersion:
        """Publish as exactly `version_number` rather than the next one up.

        Import needs this: a bundle carries the number its source was published
        at, and the target has to land on that same number or the whole scheme
        collapses into per-install counters.

        `fingerprint` is the SOURCE's. It is stored alongside the one computed
        here so a target that did not reproduce the source exactly is visible
        immediately — the import is not silently relabelled as a faithful v7.
        """
        row = await self._write_version(org_id, version_number, actor_id, release_notes)
        if fingerprint and fingerprint != row.fingerprint:
            logger.warning(
                "data_model: imported version does not match the source fingerprint",
                org_id=org_id, version_number=version_number,
                source=fingerprint, local=row.fingerprint,
            )
        return row

    async def _write_version(
        self, org_id: str, version_number: int,
        actor_id: str | None, release_notes: str | None,
    ) -> DataModelVersion:
        clash = (await self.db.execute(
            select(DataModelVersion).where(
                DataModelVersion.org_id == org_id,
                DataModelVersion.version_number == version_number,
            )
        )).scalar_one_or_none()
        if clash:
            raise PikeException(
                code="DATA_MODEL_VERSION_CONFLICT",
                message=f"This org already has a data model version {version_number}.",
                status_code=409,
            )

        snap = await self.snapshot(org_id)
        row = DataModelVersion(
            org_id=org_id,
            version_number=version_number,
            fingerprint=fingerprint_of(snap),
            snapshot=snap,
            release_notes=release_notes,
            published_by=actor_id,
        )
        self.db.add(row)
        await self.db.flush()
        logger.info(
            "data_model: published", org_id=org_id,
            version_number=version_number, fingerprint=row.fingerprint,
            tables=len(snap["tables"]),
        )
        return row

    async def assert_advances(self, org_id: str, incoming: int | None) -> None:
        """Refuse an import that would not move this org FORWARD to `incoming`.

        A version number is worth something only while the same number means the
        same model everywhere, and that holds only if a given version lands on a
        target once. Re-running v7 over an org already at v7 — or at v9 — leaves
        two installs calling different schemas "v7", which is precisely the
        confusion versions exist to prevent. So `target >= incoming` is refused
        rather than merged.

        Silent when the bundle carries no version: nothing to enforce.
        """
        if incoming is None:
            return
        current = await self.latest_version_number(org_id)
        if current and current >= incoming:
            raise PikeException(
                code="DATA_MODEL_VERSION_CONFLICT",
                message=(
                    f"This bundle is data model version {incoming}, but this org "
                    f"is already at version {current}. Import a newer export, or "
                    "publish a new version at the source."
                ),
                status_code=409,
            )
