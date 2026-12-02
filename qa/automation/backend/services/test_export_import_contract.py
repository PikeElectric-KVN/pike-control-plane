"""TC-app-018..030 — Export/import contract: what travels, and what an import
does to the target.

The companion file `test_export_import.py` guards id remapping, and
`test_data_model_transfer.py` guards the model bundle itself. This one guards
the SEAM between the two now that they are separate assets: an app bundle names
the tables it needs and binds to them, a data model bundle carries them, and an
app that cannot bind is refused rather than quietly given tables of its own.

It also still guards everything an import used to lose in silence — the SQL
inside views/lookups/rules, published surfaces, built-in role permissions, the
Roles lookup, workflow triggers — plus the failure modes that must not be
silent, and the 1.x files that must keep importing.

Every case here failed before the export/import rework; each maps to a row of
`docs/export-import.md`.

Service tests run on the rollback-only db_session, but physical DDL commits on
its own connection and survives the rollback — so the autouse fixture below
drops whatever `org_*` / `app_*` schemas a test provisioned, mirroring the one
in `test_export_import.py`.
"""
from __future__ import annotations

import json
import uuid
import zipfile

import pytest
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import settings
from app.db.routing import engine_for_org
from app.models.attachment import Attachment
from app.models.field import Field
from app.models.lookup import Lookup
from app.models.org import Org
from app.models.report import Dashboard, Section
from app.models.role import PermissionGrant, Role
from app.models.rule import Rule
from app.models.saved_view import TableSavedView
from app.models.table import Table
from app.models.user import User
from app.models.view import View
from app.models.workflow import Workflow, WorkflowTrigger
from app.schemas.app import AppCreate
from app.schemas.field import FieldCreate
from app.schemas.table import TableCreate
from app.services.app_service import AppService
from app.services.export_bundle import MANIFEST_NAME, open_bundle
from app.services.export_import_service import (
    CURRENT_BUNDLE_VERSION,
    ExportImportService,
)
from app.services.field_service import FieldService
from app.services.provisioning_service import ProvisioningService
from app.services.table_service import TableService
from app.services.table_transfer_service import TableTransferService


@pytest_asyncio.fixture(autouse=True)
async def _drop_leaked_tenant_schemas(db_session):
    """Physical DDL commits outside the test transaction, so the rollback does
    not undo it. Drop whatever the test provisioned.

    Takes `db_session` so it can release that session's locks itself. These
    tests have to commit (the `*_safe` DDL helpers open their own connections
    and would otherwise wait on this one), so by teardown the session is still
    holding ACCESS SHARE locks on tables inside the schema about to be dropped
    — and `db_session`'s own rollback runs *after* this fixture, not before.
    Without the rollback here, `DROP SCHEMA … CASCADE` waits forever.
    """
    from app.db.routing import close_data_sessions, rollback_data_sessions

    yield
    await rollback_data_sessions(db_session)
    await db_session.rollback()
    await close_data_sessions(db_session)

    engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
    try:
        async with engine.begin() as conn:
            # Fail loudly instead of hanging if something still holds a lock.
            await conn.execute(text("SET LOCAL lock_timeout = '20s'"))
            rows = await conn.execute(text(
                "SELECT schema_name FROM information_schema.schemata "
                "WHERE schema_name ~ '^(app|org)_'"
            ))
            for (name,) in rows.fetchall():
                await conn.execute(text(f'DROP SCHEMA IF EXISTS "{name}" CASCADE'))
    finally:
        await engine.dispose()


# ── fixtures ──────────────────────────────────────────────────────────────────


class _MemoryStorage:
    """A storage backend that keeps blobs in a dict, so the attachment paths can
    be exercised without an Azure account."""

    def __init__(self):
        self.blobs: dict[str, bytes] = {}

    async def upload(self, blob_key, data, content_type):
        self.blobs[blob_key] = data
        return type("R", (), {"blob_key": blob_key, "size": len(data),
                              "content_type": content_type})()

    async def download(self, blob_key):
        return self.blobs[blob_key]

    async def open_stream(self, blob_key):  # pragma: no cover - unused here
        yield self.blobs[blob_key]

    async def delete(self, blob_key):  # pragma: no cover - unused here
        self.blobs.pop(blob_key, None)

    def signed_url(self, blob_key, **kw):  # pragma: no cover - unused here
        return None


async def _org_user(db: AsyncSession) -> tuple[str, str]:
    uid = uuid.uuid4().hex[:8]
    org = Org(id=str(uuid.uuid4()), name=f"Org {uid}", slug=f"org-{uid}")
    user = User(id=str(uuid.uuid4()), email=f"u-{uid}@example.com",
                hashed_password="x", full_name="U")
    db.add(org)
    db.add(user)
    await db.flush()
    return org.id, user.id


async def _source_app(db: AsyncSession, *, rows: int = 3):
    """An app with one real, provisioned table holding `rows` records.

    Returns `(app, org_id, user_id, table, engine)`. Records are written with
    plain SQL rather than through RecordService so the test does not depend on
    validation rules it isn't exercising.

    The app is given two artifacts over the table, which is what makes it
    reference it: since 2.0 a bundle names only the tables and fields its
    artifacts mention, and an app that mentions none would export an empty
    manifest — correctly, but it would not exercise anything here.

    Both are needed, and for different halves of the manifest. The VIEW's SQL
    names the table's PHYSICAL name, which is what puts the table in the
    manifest and what `phys_map` later repoints. The saved view names the
    field by ID, which is what puts `title` in it — raw SQL mentions the
    column name, and a column name is not an id, so a view alone leaves the
    field list empty.
    """
    org_id, user_id = await _org_user(db)
    app = await AppService(db).create_app(
        org_id, AppCreate(name=f"App {uuid.uuid4().hex[:6]}"), creator_user_id=user_id)
    engine = await engine_for_org(db, org_id)
    table = await TableService(db).create_table(
        app.id, org_id, TableCreate(name="Widgets"), actor_id=user_id)
    title = await FieldService(db).create_field(
        table.id, FieldCreate(name="title", field_type="text"), actor_id=user_id)
    db.add(View(id=str(uuid.uuid4()), app_id=app.id, name="All Widgets",
                sql_query=f"SELECT id, title FROM {table.physical_table_name}"))
    db.add(TableSavedView(
        id=str(uuid.uuid4()), table_id=table.id, app_id=app.id, name="By title",
        config={"col_order": [title.id]}, is_default=False, created_by=user_id))
    for i in range(rows):
        await db.execute(
            text(f'INSERT INTO {table.physical_table_name} (id, title) VALUES (:id, :t)'),
            {"id": f"rec-{i}", "t": f"row {i}"},
        )
    # Commit before anything runs `*_safe` DDL. Those helpers open their OWN
    # connection, and `CREATE SCHEMA IF NOT EXISTS` from a second connection
    # blocks indefinitely on an uncommitted CREATE SCHEMA in this one — the
    # org schema here was created through the control session by `create_app`.
    # In production the two always happen in separate, committed requests.
    await db.commit()
    return app, org_id, user_id, table, engine


async def _target_org(db: AsyncSession):
    """A second org, ready to be imported into.

    Returns `(org_id, user_id, engine, app)`. The app exists because
    `import_model` needs one to stamp on any relationship row it creates —
    `table_relationships.app_id` is still NOT NULL — and because an org with no
    app is not a state the product can get into.

    Its schema is created and COMMITTED here. The `*_safe` DDL helpers an
    import uses open their own connections, and `CREATE SCHEMA IF NOT EXISTS`
    from one of those blocks forever on an uncommitted CREATE SCHEMA in this
    session — the same reason `_source_app` commits before it returns.
    """
    org_id, user_id = await _org_user(db)
    # Provision through an app create, the way production does, then commit —
    # the same sequence `_source_app` uses, for the same reason.
    app = await AppService(db).create_app(
        org_id, AppCreate(name=f"Target {uuid.uuid4().hex[:6]}"), creator_user_id=user_id)
    engine = await engine_for_org(db, org_id)
    await db.commit()
    return org_id, user_id, engine, app


async def _org_table(db: AsyncSession, org_id: str, name: str = "Widgets") -> Table:
    """The org's table of that name.

    Tables have no owning app any more, so (org, name) is the only handle a
    test has — and it is a sufficient one, since names are unique per org.
    """
    return (await db.execute(
        select(Table).where(Table.org_id == org_id, Table.name == name)
    )).scalar_one()


async def _titles(db: AsyncSession, org_id: str, name: str = "Widgets") -> dict[str, str]:
    tbl = await _org_table(db, org_id, name)
    res = await db.execute(text(f"SELECT id, title FROM {tbl.physical_table_name}"))
    return {r[0]: r[1] for r in res.fetchall()}


async def _model_bundle(db: AsyncSession, org_id: str, *, with_records: bool = True) -> dict:
    """The org's whole data model, rows included unless asked otherwise."""
    ids: set[str] = set()
    if with_records:
        ids = set((await db.execute(
            select(Table.id).where(Table.org_id == org_id))).scalars().all())
    return await TableTransferService(db).export_model(
        org_id, record_tables=ids, data_db=db)


async def _land_model(db: AsyncSession, src_org: str, dst, *, with_records: bool = True):
    """Move `src_org`'s model into the org `dst` describes.

    `dst` is a `_target_org` tuple. Returns the import result.
    """
    dst_org, dst_user, dst_engine, dst_app = dst
    bundle = await _model_bundle(db, src_org, with_records=with_records)
    return await TableTransferService(db).import_model(
        dst_org, bundle, dst_user, app_id=dst_app.id,
        engine=dst_engine, data_db=db)


async def _migrate(db: AsyncSession, app, src_org: str, *, with_records: bool = True):
    """The two-step migration 2.0 makes mandatory: model first, then the app.

    Returns `(bundle, clone, dst)` where `dst` is the `_target_org` tuple. This
    is the shape every cross-install test wants, and writing it out once is the
    point — the ordering is the contract.
    """
    dst = await _target_org(db)
    await _land_model(db, src_org, dst, with_records=with_records)
    bundle = await ExportImportService(db).export_app(app.id, data_db=db)
    clone = await ExportImportService(db).import_app(
        dst[0], bundle, dst[1], engine=dst[2], data_db=db)
    return bundle, clone, dst


async def _roundtrip(db: AsyncSession, app, org_id, user_id, engine, **export_kw):
    """Export an app and import it back into the SAME org as a new app.

    No model move: the tables are already here, so the clone binds to them.
    That is the behaviour change 2.0 is about — this used to make a second
    copy of every table.
    """
    bundle = await ExportImportService(db).export_app(app.id, data_db=db, **export_kw)
    clone = await ExportImportService(db).import_app(
        org_id, bundle, user_id, engine=engine, data_db=db)
    return bundle, clone


def _manifest_tables(bundle: dict) -> set[str]:
    return {t["name"] for t in bundle["data_model"]["tables"]}


# ── the app/model split ───────────────────────────────────────────────────────


class TestTheAppBundleCarriesNoSchema:
    """The change this version is for. An app bundle used to pack every table
    in the org, with its fields, relationships and rows. Two apps in one org
    shipped two bundles each claiming the same tables, and importing both did
    the schema work twice with two chances to diverge.
    """

    async def test_the_bundle_has_no_tables_section_at_all(self, db_session):
        app, _org, _user, _tbl, _engine = await _source_app(db_session)
        bundle = await ExportImportService(db_session).export_app(
            app.id, data_db=db_session)
        assert bundle["pike_export_version"] == CURRENT_BUNDLE_VERSION == "2.0"
        assert "tables" not in bundle
        assert "relationships" not in bundle

    async def test_it_names_the_tables_its_artifacts_reference(self, db_session):
        """A reference manifest, not a schema. `_physical` rides along because
        the stored SQL of views, lookups and rules names it literally and has
        to be repointed at the target's own tables."""
        app, org_id, _user, table, _engine = await _source_app(db_session)
        bundle = await ExportImportService(db_session).export_app(
            app.id, data_db=db_session)
        assert _manifest_tables(bundle) == {"Widgets"}
        entry = bundle["data_model"]["tables"][0]
        assert entry["_eid"] == table.id
        assert entry["_physical"] == table.physical_table_name
        assert "title" in {f["name"] for f in entry["fields"]}

    async def test_a_table_no_artifact_mentions_stays_out(self, db_session):
        """The reason the manifest is built by scanning the finished bundle
        rather than by listing the org: an app that never touches a sibling's
        table must not make that table a precondition of importing it."""
        app, org_id, user_id, _table, _engine = await _source_app(db_session)
        sibling = await AppService(db_session).create_app(
            org_id, AppCreate(name=f"Sibling {uuid.uuid4().hex[:6]}"),
            creator_user_id=user_id)
        await TableService(db_session).create_table(
            sibling.id, org_id, TableCreate(name="Theirs"), actor_id=user_id)
        await db_session.commit()

        bundle = await ExportImportService(db_session).export_app(
            app.id, data_db=db_session)
        assert _manifest_tables(bundle) == {"Widgets"}

    async def test_importing_into_its_own_org_binds_rather_than_copying(self, db_session):
        """What used to produce a second, independent "Widgets 2" with its own
        rows, which nothing afterwards could tell apart from the original."""
        app, org_id, user_id, table, engine = await _source_app(db_session, rows=2)
        _bundle, clone = await _roundtrip(db_session, app, org_id, user_id, engine)

        names = (await db_session.execute(
            select(Table.name).where(Table.org_id == org_id))).scalars().all()
        assert names == ["Widgets"], f"the import created tables of its own: {names}"

        clone_view = (await db_session.execute(
            select(View).where(View.app_id == clone.id))).scalar_one()
        assert table.physical_table_name in clone_view.sql_query

    async def test_an_org_without_the_tables_is_refused_by_name(self, db_session):
        """The hard gate. Refusing names every missing table at once: stopping
        at the first makes a user missing four tables import four times to
        find that out."""
        from app.core.errors import PikeException

        app, _org, _user, _tbl, _engine = await _source_app(db_session)
        bundle = await ExportImportService(db_session).export_app(
            app.id, data_db=db_session)
        dst_org, dst_user, dst_engine, _dst_app = await _target_org(db_session)

        with pytest.raises(PikeException) as exc:
            await ExportImportService(db_session).import_app(
                dst_org, bundle, dst_user, engine=dst_engine, data_db=db_session)
        assert exc.value.code == "DATA_MODEL_MISMATCH"
        assert "Widgets" in exc.value.message
        assert "data model" in exc.value.message.lower()

    async def test_a_missing_field_is_refused_too(self, db_session):
        """A table of the right name with the wrong columns is not the table
        the app was built against, and binding to it would leave every grid
        and form pointing at a column that is not there."""
        from app.core.errors import PikeException

        app, src_org, _user, _tbl, _engine = await _source_app(db_session)
        bundle = await ExportImportService(db_session).export_app(
            app.id, data_db=db_session)
        dst_org, dst_user, dst_engine, dst_app = await _target_org(db_session)
        # Same name, no `title`.
        await TableService(db_session).create_table(
            dst_app.id, dst_org, TableCreate(name="Widgets"), actor_id=dst_user)
        await db_session.commit()

        with pytest.raises(PikeException) as exc:
            await ExportImportService(db_session).import_app(
                dst_org, bundle, dst_user, engine=dst_engine, data_db=db_session)
        assert exc.value.code == "DATA_MODEL_MISMATCH"
        assert "Widgets.title" in exc.value.message

    async def test_the_two_step_migration_lands_the_app(self, db_session):
        """Model first, then the app — and the app creates nothing."""
        app, src_org, _user, table, _engine = await _source_app(db_session)
        _bundle, clone, dst = await _migrate(db_session, app, src_org)
        dst_org = dst[0]

        assert clone.org_id == dst_org
        landed = await _org_table(db_session, dst_org, "Widgets")
        assert landed.id != table.id
        assert await _titles(db_session, dst_org) == {
            "rec-0": "row 0", "rec-1": "row 1", "rec-2": "row 2",
        }

    async def test_deleting_an_app_leaves_its_tables_and_rows_alone(self, db_session):
        """`delete_app` used to physically drop every table the app created,
        which destroyed data a sibling app was still reading. Removing an app
        must never be a data deletion — a table goes only when a caller deletes
        the table."""
        app, org_id, user_id, table, _engine = await _source_app(db_session, rows=3)
        physical = table.physical_table_name

        await AppService(db_session).delete_app(app.id, actor_id=user_id)
        await db_session.commit()

        survivor = await _org_table(db_session, org_id, "Widgets")
        assert survivor.id == table.id
        rows = (await db_session.execute(text(f"SELECT id FROM {physical}"))).fetchall()
        assert len(rows) == 3, "the app's deletion took its tables' rows with it"


# ── records ───────────────────────────────────────────────────────────────────


class TestRecords:
    """Rows travel with the model now. These pin that they travel at all, and
    that the app bundle is not quietly still carrying them."""

    async def test_an_app_bundle_carries_no_rows(self, db_session):
        app, _org, _user, _tbl, _engine = await _source_app(db_session, rows=5)
        bundle = await ExportImportService(db_session).export_app(
            app.id, data_db=db_session)
        # Not "zero records" — no record count at all. A zero would read as a
        # claim about the tables' contents; there is simply nothing here to
        # count.
        assert "records" not in bundle["counts"]
        assert "records" not in json.dumps(bundle["data_model"])

    async def test_records_survive_the_model_half_of_the_trip(self, db_session):
        app, src_org, _user, _tbl, _engine = await _source_app(db_session)
        _bundle, _clone, dst = await _migrate(db_session, app, src_org)
        assert await _titles(db_session, dst[0]) == {
            "rec-0": "row 0", "rec-1": "row 1", "rec-2": "row 2",
        }

    async def test_records_can_be_left_out(self, db_session):
        """Opt-in per table: promoting a schema to production wants no rows,
        cloning an org for testing wants all of them, and one switch for both
        gets one of them wrong."""
        app, src_org, _user, _tbl, _engine = await _source_app(db_session)
        _bundle, _clone, dst = await _migrate(db_session, app, src_org, with_records=False)
        assert await _titles(db_session, dst[0]) == {}

    async def test_record_count_is_reported_without_carrying_the_rows(self, db_session):
        """The export modal's preview: counts without the payload."""
        _app, org_id, _user, _tbl, _engine = await _source_app(db_session, rows=5)
        manifest = await _model_bundle(db_session, org_id, with_records=False)
        assert manifest["counts"]["records"] == 0      # none travel
        assert manifest["tables"][0]["record_count"] == 5  # but five exist
        assert manifest["tables"][0]["has_records"] is False


class TestRecordModes:
    """`replace` is a promise about rows, and rows left the app bundle."""

    async def test_sync_refuses_replace_for_a_2_0_bundle(self, db_session):
        """Not a silent no-op: the only mechanically possible reading of
        "mirror a bundle with no rows" is "empty every table", which is the
        opposite of what anyone asking for it wants."""
        app, org_id, user_id, _tbl, engine = await _source_app(db_session)
        bundle = await ExportImportService(db_session).export_app(
            app.id, data_db=db_session)
        clone = await ExportImportService(db_session).import_app(
            org_id, bundle, user_id, engine=engine, data_db=db_session)
        clone_id = clone.id

        with pytest.raises(ValueError, match="no longer carries records"):
            await ExportImportService(db_session).sync_app(
                clone_id, bundle, user_id, engine=engine,
                data_db=db_session, record_mode="replace")
        # Refused, not half-applied.
        assert len(await _titles(db_session, org_id)) == 3

    async def test_unknown_record_mode_is_rejected(self, db_session):
        app, org_id, user_id, _tbl, engine = await _source_app(db_session)
        bundle = await ExportImportService(db_session).export_app(
            app.id, data_db=db_session)
        clone = await ExportImportService(db_session).import_app(
            org_id, bundle, user_id, engine=engine, data_db=db_session)
        with pytest.raises(ValueError, match="record_mode"):
            await ExportImportService(db_session).sync_app(
                clone.id, bundle, user_id, engine=engine,
                data_db=db_session, record_mode="obliterate")


# ── raw SQL re-pointing ───────────────────────────────────────────────────────


class TestSqlRepointing:
    """A bound app still has to have its stored SQL repointed: the target's
    physical table names are its own, deduped in its own schema, and never the
    source's. `phys_map` is what the manifest's `_physical` exists for."""

    async def test_view_sql_names_the_target_table(self, db_session):
        """A view's `sql_query` used to be copied verbatim, so the clone's view
        read the SOURCE install's rows."""
        app, src_org, _user, table, _engine = await _source_app(db_session)
        source_phys = table.physical_table_name
        _bundle, clone, dst = await _migrate(db_session, app, src_org)

        view = (await db_session.execute(
            select(View).where(View.app_id == clone.id))).scalar_one()
        landed = await _org_table(db_session, dst[0], "Widgets")
        assert landed.physical_table_name != source_phys
        # Compared whole, not by substring — a deduped target name can contain
        # the source name as a prefix.
        assert view.sql_query == f"SELECT id, title FROM {landed.physical_table_name}"
        rows = (await db_session.execute(text(view.sql_query))).fetchall()
        assert len(rows) == 3

    async def test_rule_sql_is_repointed_too(self, db_session):
        app, src_org, _user, table, _engine = await _source_app(db_session)
        source_phys = table.physical_table_name
        db_session.add(Rule(
            id=str(uuid.uuid4()), app_id=app.id, name="Has Widgets",
            kind="validation", severity="error",
            predicate_sql=f"SELECT count(*) > 0 FROM {source_phys}",
        ))
        await db_session.commit()

        _bundle, clone, dst = await _migrate(db_session, app, src_org)
        rule = (await db_session.execute(
            select(Rule).where(Rule.app_id == clone.id))).scalar_one()
        landed = await _org_table(db_session, dst[0], "Widgets")
        assert landed.physical_table_name != source_phys
        assert rule.predicate_sql == (
            f"SELECT count(*) > 0 FROM {landed.physical_table_name}")

    async def test_sql_naming_a_table_outside_the_bundle_is_reported(self, db_session):
        """Unresolvable is not the same as fine. The import must say so rather
        than leave a query silently pointing at another org's schema."""
        app, org_id, user_id, _tbl, engine = await _source_app(db_session)
        db_session.add(View(id=str(uuid.uuid4()), app_id=app.id, name="Foreign",
                            sql_query="SELECT * FROM org_somewhere_else.customers"))
        await db_session.flush()

        bundle = await ExportImportService(db_session).export_app(
            app.id, data_db=db_session)
        importer = ExportImportService(db_session)
        await importer.import_app(org_id, bundle, user_id, engine=engine, data_db=db_session)
        assert any(i["kind"] == "view_sql_unresolved" and i["entity"] == "Foreign"
                   for i in importer.issues), importer.issues


# ── published surfaces ────────────────────────────────────────────────────────


class TestPublishedSurfaces:
    async def test_published_page_and_section_survive(self, db_session):
        """An imported copy of a LIVE app used to have an empty portal: the
        `published_*` columns were never exported at all."""
        app, org_id, user_id, _tbl, engine = await _source_app(db_session)
        layout = {"tabs": [{"id": "t1", "widgets": []}]}
        db_session.add(Dashboard(
            id=str(uuid.uuid4()), app_id=app.id, name="Portal",
            layout=layout, published_layout=layout, display_order=0))
        db_session.add(Section(
            id=str(uuid.uuid4()), app_id=app.id, name="Banner",
            content={"html": "<h1>Live</h1>", "css": "", "js": ""},
            published_content={"html": "<h1>Live</h1>", "css": "", "js": ""},
            display_order=0))
        await db_session.flush()

        _bundle, clone = await _roundtrip(db_session, app, org_id, user_id, engine)
        page = (await db_session.execute(
            select(Dashboard).where(Dashboard.app_id == clone.id))).scalar_one()
        section = (await db_session.execute(
            select(Section).where(Section.app_id == clone.id))).scalar_one()
        assert page.published_layout == layout
        assert section.published_content["html"] == "<h1>Live</h1>"


# ── roles ─────────────────────────────────────────────────────────────────────


class TestRoles:
    async def test_builtin_role_customisations_are_applied(self, db_session):
        """`if is_builtin: continue` used to drop every grant, field permission
        and row filter the source had set on Admin/Editor/Viewer."""
        app, src_org, user_id, table, _engine = await _source_app(db_session)
        viewer = (await db_session.execute(
            select(Role).where(Role.app_id == app.id, Role.name == "Viewer")
        )).scalar_one()
        db_session.add(PermissionGrant(
            id=str(uuid.uuid4()), role_id=viewer.id, resource_type="table",
            resource_id=table.id, action="export", allowed=True))
        await db_session.commit()

        _bundle, clone, dst = await _migrate(db_session, app, src_org)
        clone_viewer = (await db_session.execute(
            select(Role).where(Role.app_id == clone.id, Role.name == "Viewer")
        )).scalar_one()
        assert clone_viewer.is_builtin
        grants = (await db_session.execute(
            select(PermissionGrant).where(PermissionGrant.role_id == clone_viewer.id)
        )).scalars().all()
        assert len(grants) == 1
        assert grants[0].action == "export"
        assert grants[0].allowed is True
        # Re-pointed at the TARGET's table, not the source's.
        assert grants[0].resource_id == (await _org_table(db_session, dst[0])).id

    async def test_roles_lookup_is_rebuilt(self, db_session):
        """`create_app` builds the system Roles lookup; the import path never
        did, so every form field bound to it came across empty."""
        app, org_id, user_id, _tbl, engine = await _source_app(db_session)
        _bundle, clone = await _roundtrip(db_session, app, org_id, user_id, engine)
        lookup = (await db_session.execute(
            select(Lookup).where(Lookup.app_id == clone.id, Lookup.name == "Roles")
        )).scalar_one_or_none()
        assert lookup is not None
        labels = {o.get("label") for o in (lookup.options or [])}
        # The three built-ins `app_service` seeds — see BUILTIN_ROLES.
        assert {"Admin", "Contributor", "Viewer"} <= labels


# ── failure reporting ─────────────────────────────────────────────────────────


class TestFailuresAreNotSilent:
    async def test_a_column_that_cannot_be_created_is_reported(self, db_session, monkeypatch):
        """The `Field` row is created either way, so without an issue the model
        looks complete and every value for that field is dropped in silence.

        On the model importer now — it is the only thing that creates columns.
        """
        _app, src_org, _user, _tbl, _engine = await _source_app(db_session)
        bundle = await _model_bundle(db_session, src_org)
        dst_org, dst_user, dst_engine, dst_app = await _target_org(db_session)

        async def _fail(*a, **kw):
            return False

        monkeypatch.setattr(ProvisioningService, "add_column_safe", staticmethod(_fail))
        importer = TableTransferService(db_session)
        await importer.import_model(
            dst_org, bundle, dst_user, app_id=dst_app.id,
            engine=dst_engine, data_db=db_session)
        errors = [i for i in importer.issues if i["kind"] == "column_not_created"]
        assert errors, importer.issues
        assert all(i["severity"] == "error" for i in errors)

    async def test_a_failed_model_import_leaves_no_orphan_table(self, db_session, monkeypatch):
        """Physical DDL commits on its own connection, so an ORM rollback does
        not undo it. An orphan left in the shared org schema silently absorbs
        the NEXT import's records via `CREATE TABLE IF NOT EXISTS`."""
        _app, src_org, _user, _tbl, _engine = await _source_app(db_session)
        bundle = await _model_bundle(db_session, src_org)
        dst_org, dst_user, dst_engine, dst_app = await _target_org(db_session)
        org = (await db_session.execute(
            select(Org).where(Org.id == dst_org))).scalar_one()
        # Read through now: the failure path rolls the session back, and a
        # later `org.db_schema` would try to reload the row from sync context.
        schema = org.db_schema
        before = await _tables_in_schema(dst_engine, schema)

        # Blow up after the tables are provisioned but before the import ends.
        async def _boom(self, *a, **kw):
            raise RuntimeError("simulated mid-import failure")

        monkeypatch.setattr(TableTransferService, "_apply_relationships", _boom)
        svc = TableTransferService(db_session)
        with pytest.raises(RuntimeError, match="simulated"):
            await svc.import_model(
                dst_org, bundle, dst_user, app_id=dst_app.id,
                engine=dst_engine, data_db=db_session)
        await db_session.rollback()
        # What the route does on its failure path. The ORM rollback above is
        # only half of it.
        await svc.rollback_physical(dst_engine)

        assert await _tables_in_schema(dst_engine, schema) == before

    async def test_a_failed_app_import_leaves_no_orphan_table(self, db_session, monkeypatch):
        """Same guarantee from the app side. It has less to undo now — an app
        import creates no tables — but the compensation still has to run,
        because the 1.x shim lands a whole model through this path."""
        app, src_org, _user, _tbl, _engine = await _source_app(db_session)
        dst = await _target_org(db_session)
        await _land_model(db_session, src_org, dst)
        await db_session.commit()
        bundle = await ExportImportService(db_session).export_app(
            app.id, data_db=db_session)
        org = (await db_session.execute(
            select(Org).where(Org.id == dst[0]))).scalar_one()
        schema = org.db_schema
        before = await _tables_in_schema(dst[2], schema)

        async def _boom(self, *a, **kw):
            raise RuntimeError("simulated mid-import failure")

        monkeypatch.setattr(ExportImportService, "_import_attachments", _boom)
        with pytest.raises(RuntimeError, match="simulated"):
            await ExportImportService(db_session).import_app(
                dst[0], bundle, dst[1], engine=dst[2], data_db=db_session)

        assert await _tables_in_schema(dst[2], schema) == before


async def _tables_in_schema(engine, schema: str) -> set[str]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT table_name FROM information_schema.tables "
                 "WHERE table_schema = :s"), {"s": schema})
        return {r[0] for r in rows.fetchall()}


# ── the bundle container ──────────────────────────────────────────────────────


class TestBundleContainer:
    async def test_zip_layout_is_readable_from_the_head(self, db_session):
        """The import screen reads `manifest.json` by slicing the head of the
        file, with no zip library. That only works while the manifest is the
        FIRST entry and stored uncompressed."""
        app, _org, _user, _tbl, _engine = await _source_app(db_session)
        fh = await ExportImportService(db_session).export_zip(app.id, data_db=db_session)
        try:
            with zipfile.ZipFile(fh) as zf:
                names = zf.namelist()
                assert names[0] == MANIFEST_NAME
                assert zf.getinfo(MANIFEST_NAME).compress_type == zipfile.ZIP_STORED
                # No rows: they are the data model's now.
                assert not any(n.startswith("records/") for n in names)
        finally:
            fh.close()

    async def test_the_model_zip_carries_the_rows_instead(self, db_session):
        _app, org_id, _user, _tbl, _engine = await _source_app(db_session)
        ids = set((await db_session.execute(
            select(Table.id).where(Table.org_id == org_id))).scalars().all())
        fh = await TableTransferService(db_session).export_model_zip(
            org_id, record_tables=ids, data_db=db_session)
        try:
            with zipfile.ZipFile(fh) as zf:
                assert zf.namelist()[0] == MANIFEST_NAME
                assert any(n.startswith("records/") for n in zf.namelist())
                manifest = json.loads(zf.read(MANIFEST_NAME))
        finally:
            fh.close()
        assert manifest["kind"] == "pike-data-model"
        assert manifest["counts"]["records"] == 3

    async def test_zip_round_trips_through_open_bundle(self, db_session):
        app, org_id, user_id, _tbl, engine = await _source_app(db_session)
        fh = await ExportImportService(db_session).export_zip(app.id, data_db=db_session)
        try:
            fh.seek(0)
            with open_bundle(fh.read()) as opened:
                assert opened.version == CURRENT_BUNDLE_VERSION
                clone = await ExportImportService(db_session).import_app(
                    org_id, opened.as_import_bundle(), user_id,
                    engine=engine, data_db=db_session)
        finally:
            fh.close()
        assert clone.org_id == org_id
        # Bound, not recreated — the org still has exactly its one table.
        names = (await db_session.execute(
            select(Table.name).where(Table.org_id == org_id))).scalars().all()
        assert names == ["Widgets"]

    async def test_garbage_is_rejected_with_a_clear_error(self, db_session):
        with pytest.raises(ValueError):
            open_bundle(b"this is not a bundle")


# ── 1.x compatibility ─────────────────────────────────────────────────────────


def _as_legacy(bundle: dict, tables: list[dict], relationships: list[dict]) -> dict:
    """Rebuild a 1.0-shaped bundle out of a 2.0 app bundle and a model bundle.

    Files exported before this change cannot be regenerated, so the shim is
    tested against a reconstruction of what they looked like: schema and rows
    inline under `tables`, no `data_model` section, version 1.0.
    """
    out = dict(bundle)
    out.pop("data_model", None)
    views_by_table: dict[str, list[dict]] = {}
    for sv in out.pop("saved_views", []) or []:
        views_by_table.setdefault(sv.get("_table_eid") or "", []).append(sv)
    out["tables"] = [
        {**td, "saved_views": views_by_table.get(td["_eid"], [])}
        for td in tables
    ]
    out["relationships"] = relationships
    out["pike_export_version"] = "1.0"
    out.pop("export_options", None)
    out.pop("counts", None)
    out.pop("attachments", None)
    return out


class TestLegacyBundles:
    """A 1.0/1.1 file still carries its own schema and rows. It is split on
    read: the model half goes to the model importer in converge mode, and what
    is left continues down the 2.0 path. One table-creation implementation,
    old files still import.
    """

    async def test_a_v1_0_bundle_lands_its_schema_and_rows(self, db_session):
        app, src_org, _user, _tbl, _engine = await _source_app(db_session)
        app_bundle = await ExportImportService(db_session).export_app(
            app.id, data_db=db_session)
        model = await _model_bundle(db_session, src_org)
        legacy = _as_legacy(app_bundle, model["tables"], model["relationships"])

        dst_org, dst_user, dst_engine, _dst_app = await _target_org(db_session)
        with open_bundle(json.dumps(legacy, default=str).encode()) as opened:
            assert opened.version == "1.0"
            clone = await ExportImportService(db_session).import_app(
                dst_org, opened.as_import_bundle(), dst_user,
                engine=dst_engine, data_db=db_session)

        assert clone.org_id == dst_org
        assert await _titles(db_session, dst_org) == {
            "rec-0": "row 0", "rec-1": "row 1", "rec-2": "row 2",
        }

    async def test_the_absorbed_model_is_left_unversioned(self, db_session):
        """A 1.x file predates data model versions, so there is no number on
        it. Inventing one would put a version on the target that means nothing
        in any other install."""
        from app.services.data_model_service import DataModelService

        app, src_org, _user, _tbl, _engine = await _source_app(db_session)
        app_bundle = await ExportImportService(db_session).export_app(
            app.id, data_db=db_session)
        model = await _model_bundle(db_session, src_org)
        legacy = _as_legacy(app_bundle, model["tables"], model["relationships"])

        dst_org, dst_user, dst_engine, _dst_app = await _target_org(db_session)
        with open_bundle(json.dumps(legacy, default=str).encode()) as opened:
            await ExportImportService(db_session).import_app(
                dst_org, opened.as_import_bundle(), dst_user,
                engine=dst_engine, data_db=db_session)

        status = await DataModelService(db_session).status(dst_org)
        assert status["version_number"] is None

    async def test_a_legacy_sync_can_still_replace_rows(self, db_session):
        """`replace` is refused for a 2.0 bundle because it has no rows to
        mirror. A 1.x one does, so the old promise still holds for old files."""
        app, src_org, _user, _tbl, _engine = await _source_app(db_session)
        app_bundle = await ExportImportService(db_session).export_app(
            app.id, data_db=db_session)
        model = await _model_bundle(db_session, src_org)
        legacy = _as_legacy(app_bundle, model["tables"], model["relationships"])

        dst_org, dst_user, dst_engine, _dst_app = await _target_org(db_session)
        with open_bundle(json.dumps(legacy, default=str).encode()) as opened:
            clone = await ExportImportService(db_session).import_app(
                dst_org, opened.as_import_bundle(), dst_user,
                engine=dst_engine, data_db=db_session)
        clone_id = clone.id

        landed = await _org_table(db_session, dst_org, "Widgets")
        await db_session.execute(
            text(f"UPDATE {landed.physical_table_name} SET title = :t WHERE id = :id"),
            {"t": "edited locally", "id": "rec-0"})
        await db_session.execute(
            text(f"INSERT INTO {landed.physical_table_name} (id, title) "
                 "VALUES (:id, :t)"), {"id": "rec-local", "t": "only in target"})
        await db_session.commit()

        with open_bundle(json.dumps(legacy, default=str).encode()) as opened:
            await ExportImportService(db_session).sync_app(
                clone_id, opened.as_import_bundle(), dst_user,
                engine=dst_engine, data_db=db_session, record_mode="replace")

        titles = await _titles(db_session, dst_org)
        assert titles["rec-0"] == "row 0"       # overwritten from the bundle
        assert "rec-local" not in titles        # deleted
        assert set(titles) == {"rec-0", "rec-1", "rec-2"}


# ── attachments ───────────────────────────────────────────────────────────────


class TestAttachments:
    """A file in a record's cell belongs to the record, so it travels with the
    data model. Files uploaded to an app and never linked into a cell cannot be
    attributed to a table, and stay with the app bundle."""

    async def test_files_round_trip_and_cells_are_repointed(self, db_session, monkeypatch):
        """A file cell holds `pikeblob:{attachment_id}`. Import mints new ids
        and new blob keys, so the cells must be rewritten or every file in the
        imported org is a dead link."""
        app, src_org, user_id, table, _engine = await _source_app(db_session, rows=0)
        await FieldService(db_session).create_field(
            table.id, FieldCreate(name="doc", field_type="file"), actor_id=user_id)

        storage = _MemoryStorage()
        blob_key = f"apps/{app.id}/{uuid.uuid4()}/report.pdf"
        await storage.upload(blob_key, b"%PDF-1.4 hello", "application/pdf")
        att_id = str(uuid.uuid4())
        db_session.add(Attachment(
            id=att_id, app_id=app.id, table_id=table.id, record_id="rec-0",
            blob_key=blob_key, filename="report.pdf",
            content_type="application/pdf", size=14, is_svg=False))
        await db_session.execute(
            text(f"INSERT INTO {table.physical_table_name} (id, title, doc) "
                 "VALUES (:id, :t, :d)"),
            {"id": "rec-0", "t": "with a file", "d": f"pikeblob:{att_id}"})
        await db_session.commit()

        async def _backend(_db, _app_id):
            return storage

        monkeypatch.setattr(
            "app.services.storage.factory.get_storage_backend", _backend)

        ids = set((await db_session.execute(
            select(Table.id).where(Table.org_id == src_org))).scalars().all())
        fh = await TableTransferService(db_session).export_model_zip(
            src_org, record_tables=ids, data_db=db_session, include_attachments=True)
        dst_org, dst_user, dst_engine, dst_app = await _target_org(db_session)
        try:
            fh.seek(0)
            with open_bundle(fh.read()) as opened:
                assert opened.manifest["counts"]["attachments"] == 1
                assert opened.attachment_bytes(att_id, "report.pdf") == b"%PDF-1.4 hello"
                await TableTransferService(db_session).import_model(
                    dst_org, opened.as_import_bundle(), dst_user,
                    app_id=dst_app.id, engine=dst_engine, data_db=db_session)
        finally:
            fh.close()

        new_att = (await db_session.execute(
            select(Attachment).where(Attachment.app_id == dst_app.id))).scalar_one()
        assert new_att.id != att_id                       # fresh id
        assert new_att.blob_key != blob_key               # fresh key, never reused
        assert new_att.blob_key.startswith(f"apps/{dst_app.id}/")
        assert storage.blobs[new_att.blob_key] == b"%PDF-1.4 hello"

        landed = await _org_table(db_session, dst_org, "Widgets")
        cell = (await db_session.execute(
            text(f"SELECT doc FROM {landed.physical_table_name} WHERE id = 'rec-0'")
        )).scalar_one()
        assert cell == f"pikeblob:{new_att.id}"

    async def test_records_without_their_files_are_flagged_not_blanked(
        self, db_session, monkeypatch
    ):
        """Exporting records with attachments OFF leaves file cells pointing at
        ids the target does not have. Clearing them would destroy the only
        record that a file was ever there — warn instead."""
        _app, src_org, user_id, table, _engine = await _source_app(db_session, rows=0)
        await FieldService(db_session).create_field(
            table.id, FieldCreate(name="doc", field_type="file"), actor_id=user_id)
        att_id = str(uuid.uuid4())
        await db_session.execute(
            text(f"INSERT INTO {table.physical_table_name} (id, title, doc) "
                 "VALUES (:id, :t, :d)"),
            {"id": "rec-0", "t": "with a file", "d": f"pikeblob:{att_id}"})
        await db_session.commit()

        bundle = await _model_bundle(db_session, src_org)   # attachments off
        dst_org, dst_user, dst_engine, dst_app = await _target_org(db_session)
        importer = TableTransferService(db_session)
        await importer.import_model(
            dst_org, bundle, dst_user, app_id=dst_app.id,
            engine=dst_engine, data_db=db_session)

        assert any(i["kind"] == "attachments_missing" for i in importer.issues), \
            importer.issues
        landed = await _org_table(db_session, dst_org, "Widgets")
        cell = (await db_session.execute(
            text(f"SELECT doc FROM {landed.physical_table_name} WHERE id = 'rec-0'")
        )).scalar_one()
        assert cell == f"pikeblob:{att_id}"   # preserved, not nulled

    async def test_export_with_attachments_and_no_storage_fails_loudly(
        self, db_session, monkeypatch
    ):
        """Better a 400 than a bundle that claims to carry files and does not."""
        app, src_org, _user, table, _engine = await _source_app(db_session, rows=0)
        db_session.add(Attachment(
            id=str(uuid.uuid4()), app_id=app.id, table_id=table.id, record_id="rec-0",
            blob_key="apps/x/y/report.pdf", filename="report.pdf",
            content_type="application/pdf", size=14, is_svg=False))
        await db_session.commit()

        async def _none(_db, _app_id):
            return None

        monkeypatch.setattr(
            "app.services.storage.factory.get_storage_backend", _none)
        from app.core.errors import PikeException

        with pytest.raises(PikeException) as exc:
            await TableTransferService(db_session).export_model_zip(
                src_org, data_db=db_session, include_attachments=True)
        assert exc.value.code == "STORAGE_UNAVAILABLE"


# ── the plan endpoints ────────────────────────────────────────────────────────


class TestImportPlan:
    """The preview and the import must read the bundle the same way — the whole
    point of showing one is that it is what will run."""

    async def test_the_plan_names_what_the_org_is_missing(self, db_session):
        app, _src_org, _user, _tbl, _engine = await _source_app(db_session)
        bundle = await ExportImportService(db_session).export_app(
            app.id, data_db=db_session)
        dst_org, _dst_user, _dst_engine, _dst_app = await _target_org(db_session)

        plan = await ExportImportService(db_session).import_plan(dst_org, bundle)
        assert plan["mode"] == "create"
        assert plan["data_model"]["blocked"] is True
        assert plan["data_model"]["missing_tables"] == ["Widgets"]
        assert plan["data_model"]["required"] == ["Widgets"]

    async def test_the_plan_clears_once_the_model_is_there(self, db_session):
        app, src_org, _user, _tbl, _engine = await _source_app(db_session)
        dst = await _target_org(db_session)
        await _land_model(db_session, src_org, dst)
        bundle = await ExportImportService(db_session).export_app(
            app.id, data_db=db_session)

        plan = await ExportImportService(db_session).import_plan(dst[0], bundle)
        assert plan["data_model"]["blocked"] is False
        assert plan["data_model"]["missing_tables"] == []
        assert plan["data_model"]["missing_fields"] == []
        # And the import it predicts actually runs.
        await ExportImportService(db_session).import_app(
            dst[0], bundle, dst[1], engine=dst[2], data_db=db_session)

    async def test_the_plan_says_the_data_model_is_left_alone(self, db_session):
        """A sync used to reconcile the schema and could drop a column. The
        preview has to say that it no longer does, or an admin reads the old
        warning into the new behaviour."""
        app, org_id, user_id, _tbl, engine = await _source_app(db_session)
        bundle = await ExportImportService(db_session).export_app(
            app.id, data_db=db_session)
        clone = await ExportImportService(db_session).import_app(
            org_id, bundle, user_id, engine=engine, data_db=db_session)
        await db_session.commit()

        plan = await ExportImportService(db_session).import_plan(
            org_id, bundle, clone.id, record_mode="merge")
        assert plan["mode"] == "update"
        assert "tables" not in plan
        assert "columns" not in plan
        assert any("data model" in p for p in plan["preserved"])
        assert plan["records"]["blocked"] is False

    async def test_the_plan_blocks_replace_on_a_2_0_bundle(self, db_session):
        app, org_id, user_id, _tbl, engine = await _source_app(db_session)
        bundle = await ExportImportService(db_session).export_app(
            app.id, data_db=db_session)
        clone = await ExportImportService(db_session).import_app(
            org_id, bundle, user_id, engine=engine, data_db=db_session)
        await db_session.commit()

        plan = await ExportImportService(db_session).import_plan(
            org_id, bundle, clone.id, record_mode="replace")
        assert plan["records"]["blocked"] is True

    async def test_plan_rejects_a_target_in_another_org(self, db_session):
        from app.core.errors import NotFoundError

        app, _org, _user, _tbl, _engine = await _source_app(db_session)
        other_org_id, _other_user = await _org_user(db_session)
        manifest = await ExportImportService(db_session).export_app(
            app.id, data_db=db_session)
        with pytest.raises(NotFoundError):
            await ExportImportService(db_session).import_plan(
                other_org_id, manifest, app.id)


class TestModelPlan:
    async def test_it_separates_what_is_created_from_what_is_matched(self, db_session):
        _app, src_org, _user, _tbl, _engine = await _source_app(db_session)
        manifest = await _model_bundle(db_session, src_org, with_records=False)
        dst_org, _dst_user, _dst_engine, _dst_app = await _target_org(db_session)

        plan = await TableTransferService(db_session).plan_model(dst_org, manifest)
        assert plan["tables"]["create"] == ["Widgets"]
        assert plan["tables"]["match"] == []
        assert plan["drops"] == []

    async def test_it_names_target_columns_the_bundle_would_leave_alone(self, db_session):
        """Converge never drops, and saying so is the difference between a user
        expecting a mirror and a user expecting a merge."""
        _app, src_org, _user, _tbl, _engine = await _source_app(db_session)
        manifest = await _model_bundle(db_session, src_org, with_records=False)
        dst = await _target_org(db_session)
        await _land_model(db_session, src_org, dst, with_records=False)
        landed = await _org_table(db_session, dst[0], "Widgets")
        await FieldService(db_session).create_field(
            landed.id, FieldCreate(name="notes", field_type="text"), actor_id=dst[1])
        await db_session.commit()

        plan = await TableTransferService(db_session).plan_model(dst[0], manifest)
        assert plan["tables"]["match"] == ["Widgets"]
        assert plan["tables"]["create"] == []
        assert {"table": "Widgets", "column": "notes", "from": "text"} in plan["columns_extra"]
        assert plan["drops"] == []

    async def test_it_refuses_a_bundle_of_the_wrong_kind(self, db_session):
        from app.core.errors import PikeException

        app, org_id, _user, _tbl, _engine = await _source_app(db_session)
        app_bundle = await ExportImportService(db_session).export_app(
            app.id, data_db=db_session)
        with pytest.raises(PikeException) as exc:
            await TableTransferService(db_session).plan_model(org_id, app_bundle)
        assert exc.value.code == "BAD_BUNDLE"


# ── workflow triggers ─────────────────────────────────────────────────────────


async def _add_workflows_with_triggers(db: AsyncSession, app, table):
    """Two workflows whose triggers exercise every remapped column: a
    record_updated trigger on A watching the `title` field and depending on B
    (so the dependency must survive id remapping regardless of bundle order),
    and a scheduled trigger on B."""
    title_field = (await db.execute(
        select(Field).where(Field.table_id == table.id, Field.name == "title")
    )).scalar_one()
    wf_a = Workflow(app_id=app.id, name="Ingest", table_id=table.id,
                    is_active=True, trigger_type="record_updated")
    wf_b = Workflow(app_id=app.id, name="Nightly", is_active=True,
                    trigger_type="scheduled", cron_expression="0 0 * * *")
    db.add(wf_a)
    db.add(wf_b)
    await db.flush()
    trig_a = WorkflowTrigger(
        workflow_id=wf_a.id, name="On widget update",
        trigger_type="record_updated", table_id=table.id,
        trigger_config={"watch_fields": [title_field.id]},
        is_active=True, runtime_id="rt-source", concurrency_policy="skip",
        depends_on_workflow_id=wf_b.id, timeout_minutes=30,
        initial_context={"source": "contract-test"})
    trig_b = WorkflowTrigger(
        workflow_id=wf_b.id, name="Nightly run", trigger_type="scheduled",
        cron_expression="0 0 * * *", is_active=True)
    db.add(trig_a)
    db.add(trig_b)
    await db.flush()
    return wf_a, wf_b, trig_a, trig_b, title_field


async def _clone_triggers(db: AsyncSession, clone_id: str) -> dict[str, WorkflowTrigger]:
    """The clone's triggers keyed by their workflow's name."""
    rows = (await db.execute(
        select(Workflow.name, WorkflowTrigger)
        .join(Workflow, Workflow.id == WorkflowTrigger.workflow_id)
        .where(Workflow.app_id == clone_id)
    )).all()
    out = {name: trig for name, trig in rows}
    assert len(out) == len(rows), "one trigger per workflow expected in these tests"
    return out


class TestWorkflowTriggers:
    """Record dispatch and the scheduler read ONLY `workflow_triggers` — a
    bundle that loses them imports workflows that never fire. These guard the
    rows themselves and every remapped column on them."""

    async def test_triggers_survive_a_round_trip(self, db_session):
        app, src_org, _user, table, _engine = await _source_app(db_session, rows=0)
        _wf_a, _wf_b, trig_a, trig_b, _title = \
            await _add_workflows_with_triggers(db_session, app, table)
        old_ids = {trig_a.id, trig_b.id}
        await db_session.commit()
        _bundle, clone, dst = await _migrate(db_session, app, src_org)

        by_wf = await _clone_triggers(db_session, clone.id)
        assert set(by_wf) == {"Ingest", "Nightly"}

        landed = await _org_table(db_session, dst[0], "Widgets")
        landed_title = (await db_session.execute(
            select(Field).where(Field.table_id == landed.id, Field.name == "title")
        )).scalar_one()

        rec = by_wf["Ingest"]
        assert rec.id not in old_ids                       # fresh id
        assert rec.trigger_type == "record_updated"
        assert rec.table_id == landed.id                   # bound to the target's table
        assert rec.table_id != table.id
        assert rec.trigger_config == {"watch_fields": [landed_title.id]}
        assert rec.is_active is True                       # preserved; workflow gates firing
        assert rec.runtime_id is None                      # org-scoped, never travels
        assert rec.concurrency_policy == "skip"
        assert rec.timeout_minutes == 30
        assert rec.initial_context == {"source": "contract-test"}

        sched = by_wf["Nightly"]
        assert sched.trigger_type == "scheduled"
        assert sched.cron_expression == "0 0 * * *"
        assert sched.is_active is True

    async def test_dependency_remaps_across_bundle_order(self, db_session):
        app, org_id, user_id, table, engine = await _source_app(db_session, rows=0)
        await _add_workflows_with_triggers(db_session, app, table)
        _bundle, clone = await _roundtrip(db_session, app, org_id, user_id, engine)

        clone_b = (await db_session.execute(
            select(Workflow).where(Workflow.app_id == clone.id, Workflow.name == "Nightly")
        )).scalar_one()
        rec = (await _clone_triggers(db_session, clone.id))["Ingest"]
        assert rec.depends_on_workflow_id == clone_b.id

    async def test_dependency_outside_the_bundle_is_dropped(self, db_session):
        """A kept-but-unmapped dependency id would make the trigger silently
        never fire (last-run lookup on a workflow that does not exist here)."""
        app, org_id, user_id, table, engine = await _source_app(db_session, rows=0)
        _wf_a, _wf_b, trig_a, _trig_b, _f = \
            await _add_workflows_with_triggers(db_session, app, table)
        trig_a.depends_on_workflow_id = str(uuid.uuid4())
        await db_session.flush()
        _bundle, clone = await _roundtrip(db_session, app, org_id, user_id, engine)

        rec = (await _clone_triggers(db_session, clone.id))["Ingest"]
        assert rec.depends_on_workflow_id is None

    async def test_an_activated_import_is_visible_to_record_dispatch(self, db_session):
        """The bug this class exists for: imported apps whose workflows sat on
        'manual' forever. The query here is the dispatcher's own — if it finds
        the trigger once the workflow is switched on, record events fire."""
        app, org_id, user_id, table, engine = await _source_app(db_session, rows=0)
        await _add_workflows_with_triggers(db_session, app, table)
        _bundle, clone = await _roundtrip(db_session, app, org_id, user_id, engine)

        dispatch = (
            select(WorkflowTrigger)
            .join(Workflow, Workflow.id == WorkflowTrigger.workflow_id)
            .where(
                WorkflowTrigger.trigger_type == "record_updated",
                WorkflowTrigger.table_id == table.id,
                WorkflowTrigger.is_active.is_(True),
                Workflow.is_active.is_(True),
            )
        )
        clone_wf = (await db_session.execute(
            select(Workflow).where(Workflow.app_id == clone.id, Workflow.name == "Ingest")
        )).scalar_one()

        # Asked about the clone specifically, not about the result set: the
        # clone binds to the SAME table as its source now, so the source app's
        # own trigger legitimately matches this query too.
        found = {t.workflow_id for t in
                 (await db_session.execute(dispatch)).scalars().all()}
        # Imported inactive: the workflow gate holds even though the trigger
        # row itself is active.
        assert clone_wf.id not in found

        clone_wf.is_active = True
        await db_session.flush()

        found = {t.workflow_id for t in
                 (await db_session.execute(dispatch)).scalars().all()}
        assert clone_wf.id in found

    async def test_sync_replaces_triggers(self, db_session):
        """Update-mode gives the same guarantee: the target ends up with the
        bundle's triggers, not whatever it had accumulated."""
        app, org_id, user_id, table, engine = await _source_app(db_session, rows=0)
        await _add_workflows_with_triggers(db_session, app, table)
        bundle = await ExportImportService(db_session).export_app(
            app.id, data_db=db_session)
        clone = await ExportImportService(db_session).import_app(
            org_id, bundle, user_id, engine=engine, data_db=db_session)
        clone_id = clone.id

        plan = await ExportImportService(db_session).import_plan(
            org_id, bundle, clone_id, record_mode="merge")
        assert plan["replaced"]["workflow_triggers"] == 2

        clone_wf = (await db_session.execute(
            select(Workflow).where(Workflow.app_id == clone_id, Workflow.name == "Ingest")
        )).scalar_one()
        junk = WorkflowTrigger(workflow_id=clone_wf.id, name="junk",
                               trigger_type="record_created", table_id=table.id)
        db_session.add(junk)
        await db_session.flush()
        junk_id = junk.id

        await ExportImportService(db_session).sync_app(
            clone_id, bundle, user_id, engine=engine,
            data_db=db_session, record_mode="merge")

        by_wf = await _clone_triggers(db_session, clone_id)
        assert set(by_wf) == {"Ingest", "Nightly"}
        assert junk_id not in {t.id for t in by_wf.values()}
        assert by_wf["Ingest"].table_id == table.id

    async def test_a_bundle_without_triggers_still_imports(self, db_session):
        """Bundles exported before triggers travelled have no `triggers` key at
        all — they must keep importing, with the old behaviour of zero trigger
        rows."""
        app, org_id, user_id, table, engine = await _source_app(db_session, rows=0)
        await _add_workflows_with_triggers(db_session, app, table)
        bundle = await ExportImportService(db_session).export_app(
            app.id, data_db=db_session)
        for wf in bundle["workflows"]:
            wf.pop("triggers", None)

        clone = await ExportImportService(db_session).import_app(
            org_id, bundle, user_id, engine=engine, data_db=db_session)

        wf_names = (await db_session.execute(
            select(Workflow.name).where(Workflow.app_id == clone.id))).scalars().all()
        assert set(wf_names) == {"Ingest", "Nightly"}
        assert await _clone_triggers(db_session, clone.id) == {}


# ── silent loss (TC-app-021) ──────────────────────────────────────────────────


class TestImportCompletenessGuard:
    """An import that loses rows must say so. On 2026-10-12 an asyncpg flush
    under the Windows selector event loop silently dropped the tail of a page
    INSERT batch: the import reported success, the audit event said `issues: 7`,
    and two pages were simply gone (docs/wip/import-page-drop-2026-10-12/).
    `_verify_derived_completeness` compares what the bundle carried against
    what landed and turns any gap into an `import_incomplete` issue.
    """

    async def test_a_clean_import_reports_no_gap(self, db_session):
        app, org_id, user_id, table, engine = await _source_app(db_session, rows=0)
        db_session.add(Dashboard(id=str(uuid.uuid4()), app_id=app.id, name="Page One"))
        db_session.add(Dashboard(id=str(uuid.uuid4()), app_id=app.id, name="Page Two"))
        await db_session.flush()

        svc = ExportImportService(db_session)
        bundle = await svc.export_app(app.id, data_db=db_session)
        clone = await svc.import_app(
            org_id, bundle, user_id, engine=engine, data_db=db_session)

        assert [i for i in svc.issues if i["kind"] == "import_incomplete"] == []
        names = (await db_session.execute(
            select(Dashboard.name).where(Dashboard.app_id == clone.id))).scalars().all()
        assert sorted(names) == ["Page One", "Page Two"]

    async def test_a_silently_skipped_form_is_reported(self, db_session):
        """A form whose table is not in the id map is skipped by the insert
        loop (`if not new_tbl_id: continue`) — the oldest silent-loss path.
        The guard must convert that skip into a named issue."""
        app, org_id, user_id, table, engine = await _source_app(db_session, rows=0)
        svc = ExportImportService(db_session)
        bundle = await svc.export_app(app.id, data_db=db_session)
        bundle["forms"] = [{
            "_eid": str(uuid.uuid4()), "_table_eid": "no-such-table",
            "name": "Ghost Form",
        }]

        await svc.import_app(org_id, bundle, user_id, engine=engine, data_db=db_session)

        gaps = [i for i in svc.issues if i["kind"] == "import_incomplete"]
        assert len(gaps) == 1
        assert gaps[0]["severity"] == "error"
        assert "Ghost Form" in gaps[0]["detail"]

    async def test_a_row_lost_in_flight_is_reported(self, db_session):
        """The 2026-10-12 shape: the insert loop ran for every page, the flush
        raised nothing, and a row still never reached the table. Simulated by
        deleting a landed page before re-running the verifier against the
        bundle that carried it."""
        from sqlalchemy import delete

        app, org_id, user_id, table, engine = await _source_app(db_session, rows=0)
        db_session.add(Dashboard(id=str(uuid.uuid4()), app_id=app.id, name="Kept Page"))
        db_session.add(Dashboard(id=str(uuid.uuid4()), app_id=app.id, name="Lost Page"))
        await db_session.flush()

        svc = ExportImportService(db_session)
        bundle = await svc.export_app(app.id, data_db=db_session)
        clone = await svc.import_app(
            org_id, bundle, user_id, engine=engine, data_db=db_session)
        assert [i for i in svc.issues if i["kind"] == "import_incomplete"] == []

        await db_session.execute(delete(Dashboard).where(
            Dashboard.app_id == clone.id, Dashboard.name == "Lost Page"))
        verifier = ExportImportService(db_session)
        await verifier._verify_derived_completeness(clone.id, bundle)

        gaps = [i for i in verifier.issues if i["kind"] == "import_incomplete"]
        assert len(gaps) == 1
        assert "Lost Page" in gaps[0]["detail"]
        assert "Kept Page" not in gaps[0]["detail"]
