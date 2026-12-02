"""Moving an org's data model between installs.

The model used to ride inside every app bundle. Pulling it out only helps if the
bundle that replaces it is strictly better behaved, so what these tests guard is
the behaviour that was impossible before:

* a model can move **without** an app, and an app's records can be left behind
  or brought along per table;
* importing the same model twice CONVERGES — it does not leave a second
  "Widgets" and does not quietly drop a column somebody's rows depend on;
* the version number and the fingerprint agree with each other afterwards, so
  "is staging the same as prod" has an answer.

These provision real physical tables, so they follow the same teardown as
`test_export_import_contract.py`: the `*_safe` DDL helpers commit on their own
connections and survive the test transaction's rollback.
"""
from __future__ import annotations

import uuid

import pytest
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import settings
from app.core.errors import PikeException
from app.db.routing import engine_for_org
from app.models.field import Field
from app.models.org import Org
from app.models.relationship import TableRelationship
from app.models.table import Table
from app.models.user import User
from app.schemas.app import AppCreate
from app.schemas.field import FieldCreate
from app.schemas.table import TableCreate
from app.services.app_service import AppService
from app.services.data_model_service import DataModelService
from app.services.export_bundle import open_bundle
from app.services.field_service import FieldService
from app.services.table_service import TableService
from app.services.table_transfer_service import TableTransferService

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture(autouse=True)
async def _drop_leaked_tenant_schemas(db_session):
    """Physical DDL commits outside the test transaction, so the rollback does
    not undo it. Drop whatever the test provisioned.

    Takes `db_session` so it can release that session's locks first: these tests
    commit, and `db_session`'s own rollback runs AFTER this fixture, so without
    the rollback here `DROP SCHEMA … CASCADE` waits forever on the locks this
    session still holds.
    """
    from app.db.routing import close_data_sessions, rollback_data_sessions

    yield
    await rollback_data_sessions(db_session)
    await db_session.rollback()
    await close_data_sessions(db_session)

    engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("SET LOCAL lock_timeout = '20s'"))
            rows = await conn.execute(text(
                "SELECT schema_name FROM information_schema.schemata "
                "WHERE schema_name ~ '^(app|org)_'"
            ))
            for (name,) in rows.fetchall():
                await conn.execute(text(f'DROP SCHEMA IF EXISTS "{name}" CASCADE'))
    finally:
        await engine.dispose()


# ── seeding ───────────────────────────────────────────────────────────────────


async def _org(db: AsyncSession):
    """An org with a user and one app, schema provisioned and COMMITTED.

    The commit is not optional: the `*_safe` DDL helpers an import uses open
    their own connections, and `CREATE SCHEMA IF NOT EXISTS` from one of those
    blocks indefinitely on an uncommitted CREATE SCHEMA in this session.
    """
    uid = uuid.uuid4().hex[:8]
    org = Org(id=str(uuid.uuid4()), name=f"Org {uid}", slug=f"org-{uid}")
    user = User(id=str(uuid.uuid4()), email=f"u-{uid}@example.com",
                hashed_password="x", full_name="U")
    db.add_all([org, user])
    await db.flush()
    app = await AppService(db).create_app(
        org.id, AppCreate(name=f"App {uid}"), creator_user_id=user.id)
    engine = await engine_for_org(db, org.id)
    await db.commit()
    return org.id, app.id, user.id, engine


async def _table(db: AsyncSession, app_id: str, org_id: str, user_id: str,
                 name: str, fields: list[tuple[str, str]]) -> Table:
    table = await TableService(db).create_table(
        app_id, org_id, TableCreate(name=name), actor_id=user_id)
    for fname, ftype in fields:
        await FieldService(db).create_field(
            table.id, FieldCreate(name=fname, field_type=ftype), actor_id=user_id)
    return table


async def _rows(db: AsyncSession, table: Table, n: int) -> None:
    for i in range(n):
        await db.execute(
            text(f'INSERT INTO {table.physical_table_name} (id, title) VALUES (:id, :t)'),
            {"id": f"{table.id[:8]}-{i}", "t": f"row {i}"},
        )


async def _source(db: AsyncSession):
    """An org holding a two-table model with rows in both.

    Returns `(org_id, app_id, user_id, engine, widgets, parts)`.
    """
    org_id, app_id, user_id, engine = await _org(db)
    widgets = await _table(db, app_id, org_id, user_id, "Widgets",
                           [("title", "text"), ("qty", "number")])
    parts = await _table(db, app_id, org_id, user_id, "Parts", [("title", "text")])
    await _rows(db, widgets, 3)
    await _rows(db, parts, 2)
    await db.commit()
    return org_id, app_id, user_id, engine, widgets, parts


async def _count(db: AsyncSession, org_id: str, name: str) -> int:
    table = await _org_table(db, org_id, name)
    return (await db.execute(
        text(f"SELECT count(*) FROM {table.physical_table_name}")
    )).scalar() or 0


async def _org_table(db: AsyncSession, org_id: str, name: str) -> Table:
    return (await db.execute(
        select(Table).where(Table.org_id == org_id, Table.name == name)
    )).scalar_one()


async def _field_names(db: AsyncSession, table: Table) -> set[str]:
    return {f.name for f in (await db.execute(
        select(Field).where(Field.table_id == table.id, Field.is_system == False)  # noqa: E712
    )).scalars().all()}


# ── export ────────────────────────────────────────────────────────────────────


class TestExportModel:
    async def test_every_table_in_the_org_travels(self, db_session):
        """Not "every table this app made" — tables have no owning app, and the
        whole point of a model bundle is that it is the org's, entire."""
        org_id, *_ = await _source(db_session)

        bundle = await TableTransferService(db_session).export_model(org_id)

        assert {t["name"] for t in bundle["tables"]} == {"Widgets", "Parts"}
        assert bundle["kind"] == "pike-data-model"

    async def test_records_are_opt_in_per_table(self, db_session):
        """The two reasons to move a model pull in opposite directions —
        promoting a schema wants no rows, cloning an org wants all of them — so
        the choice is per table rather than one switch."""
        org_id, _app, _user, _engine, widgets, _parts = await _source(db_session)

        bundle = await TableTransferService(db_session).export_model(
            org_id, record_tables={widgets.id})

        by_name = {t["name"]: t for t in bundle["tables"]}
        assert len(by_name["Widgets"]["records"]) == 3
        assert "records" not in by_name["Parts"]

    async def test_a_table_left_out_still_reports_its_size(self, db_session):
        """So an export modal can price bringing the rows along without first
        transferring them."""
        org_id, _app, _user, _engine, _widgets, _parts = await _source(db_session)

        bundle = await TableTransferService(db_session).export_model(org_id)

        assert {t["name"]: t["record_count"] for t in bundle["tables"]} == {
            "Widgets": 3, "Parts": 2,
        }

    async def test_the_bundle_carries_the_version_and_the_fingerprint(self, db_session):
        org_id, *_ = await _source(db_session)
        svc = DataModelService(db_session)
        await svc.publish(org_id)

        bundle = await TableTransferService(db_session).export_model(org_id)

        assert bundle["data_model_version"]["version_number"] == 1
        assert bundle["data_model_version"]["fingerprint"] == await svc.fingerprint(org_id)
        assert bundle["data_model_version"]["drifted"] is False

    async def test_an_unpublished_model_still_exports(self, db_session):
        """Refusing here would make the first export of any org impossible, and
        a bundle with no number is perfectly importable — there is simply
        nothing to compare it against."""
        org_id, *_ = await _source(db_session)

        bundle = await TableTransferService(db_session).export_model(org_id)

        assert bundle["data_model_version"]["version_number"] is None
        assert len(bundle["tables"]) == 2

    async def test_a_relationship_drawn_by_a_sibling_app_travels(self, db_session):
        """Relationships are read by TABLE, not by `app_id`. Scoping by app is
        how an app export shipped a table while leaving behind the relationship
        that gave it meaning."""
        org_id, _app, user_id, _engine, widgets, parts = await _source(db_session)
        sibling = await AppService(db_session).create_app(
            org_id, AppCreate(name="Sibling"), creator_user_id=user_id)
        db_session.add(TableRelationship(
            id=str(uuid.uuid4()), app_id=sibling.id,
            from_table_id=widgets.id, to_table_id=parts.id,
            relationship_type="one_to_many", fk_column_name="part_id",
        ))
        await db_session.flush()

        bundle = await TableTransferService(db_session).export_model(org_id)

        assert len(bundle["relationships"]) == 1


# ── import ────────────────────────────────────────────────────────────────────


class TestImportIntoAnEmptyOrg:
    async def test_the_model_arrives_whole(self, db_session):
        src, *_ = await _source(db_session)
        bundle = await TableTransferService(db_session).export_model(src)
        dst, dst_app, dst_user, dst_engine = await _org(db_session)

        result = await TableTransferService(db_session).import_model(
            dst, bundle, dst_user, app_id=dst_app, engine=dst_engine)
        await db_session.commit()

        assert {c["name"] for c in result["created"]} == {"Widgets", "Parts"}
        assert await _field_names(db_session, await _org_table(db_session, dst, "Widgets")) \
            == {"title", "qty"}

    async def test_two_orgs_from_one_bundle_fingerprint_identically(self, db_session):
        """The property that makes a version number worth carrying. If this
        failed, "both installs report v7" would prove nothing."""
        src, *_ = await _source(db_session)
        bundle = await TableTransferService(db_session).export_model(src)
        svc = DataModelService(db_session)

        prints = []
        for _ in range(2):
            org, app, user, engine = await _org(db_session)
            await TableTransferService(db_session).import_model(
                org, bundle, user, app_id=app, engine=engine)
            await db_session.commit()
            prints.append(await svc.fingerprint(org))

        assert prints[0] == prints[1]
        assert prints[0] == await svc.fingerprint(src)

    async def test_opted_in_rows_arrive_and_the_others_do_not(self, db_session):
        src, _app, _user, _engine, widgets, _parts = await _source(db_session)
        bundle = await TableTransferService(db_session).export_model(
            src, record_tables={widgets.id})
        dst, dst_app, dst_user, dst_engine = await _org(db_session)

        await TableTransferService(db_session).import_model(
            dst, bundle, dst_user, app_id=dst_app, engine=dst_engine)
        await db_session.commit()

        assert await _count(db_session, dst, "Widgets") == 3
        # Schema, no rows — the table is there and usable, just empty.
        assert await _count(db_session, dst, "Parts") == 0

    async def test_the_target_lands_on_the_sources_version(self, db_session):
        """Not its own next number. "v7 of this model" has to name one thing
        across every install, or comparing by number is meaningless."""
        src, *_ = await _source(db_session)
        svc = DataModelService(db_session)
        await svc.publish_at(src, 7)
        bundle = await TableTransferService(db_session).export_model(src)
        dst, dst_app, dst_user, dst_engine = await _org(db_session)

        await TableTransferService(db_session).import_model(
            dst, bundle, dst_user, app_id=dst_app, engine=dst_engine)
        await db_session.commit()

        status = await svc.status(dst)
        assert status["version_number"] == 7
        assert status["drifted"] is False

    async def test_a_relationship_is_rebuilt_with_its_fk_column(self, db_session):
        src, src_app, _user, _engine, widgets, parts = await _source(db_session)
        db_session.add(TableRelationship(
            id=str(uuid.uuid4()), app_id=src_app,
            from_table_id=widgets.id, to_table_id=parts.id,
            relationship_type="one_to_many", fk_column_name="part_id",
        ))
        await db_session.commit()
        bundle = await TableTransferService(db_session).export_model(src)
        dst, dst_app, dst_user, dst_engine = await _org(db_session)

        await TableTransferService(db_session).import_model(
            dst, bundle, dst_user, app_id=dst_app, engine=dst_engine)
        await db_session.commit()

        target = await _org_table(db_session, dst, "Widgets")
        cols = {r[0] for r in (await db_session.execute(
            text("SELECT column_name FROM information_schema.columns "
                 "WHERE table_schema = split_part(:p,'.',1) "
                 "AND table_name = split_part(:p,'.',2)"),
            {"p": target.physical_table_name},
        )).all()}
        assert "part_id" in cols

    async def test_a_bundle_of_the_wrong_kind_is_refused(self, db_session):
        dst, dst_app, dst_user, dst_engine = await _org(db_session)

        with pytest.raises(PikeException) as exc:
            await TableTransferService(db_session).import_model(
                dst, {"kind": "pike-tables", "tables": []}, dst_user,
                app_id=dst_app, engine=dst_engine)

        assert exc.value.status_code == 400


class TestConverge:
    """Importing onto an org that already holds part of the model. This is the
    case that made the old app-bundle behaviour untenable: every app bundle
    carried the whole schema, so importing two of them did the same table twice.
    """

    async def test_a_table_the_org_already_has_is_matched_not_duplicated(self, db_session):
        src, *_ = await _source(db_session)
        bundle = await TableTransferService(db_session).export_model(src)
        dst, dst_app, dst_user, dst_engine = await _org(db_session)
        await _table(db_session, dst_app, dst, dst_user, "Widgets", [("title", "text")])
        await db_session.commit()

        result = await TableTransferService(db_session).import_model(
            dst, bundle, dst_user, app_id=dst_app, engine=dst_engine)
        await db_session.commit()

        assert {m["name"] for m in result["matched"]} == {"Widgets"}
        assert {c["name"] for c in result["created"]} == {"Parts"}
        names = (await db_session.execute(
            select(Table.name).where(Table.org_id == dst)
        )).scalars().all()
        assert sorted(names) == ["Parts", "Widgets"]

    async def test_a_missing_field_is_added_to_the_matched_table(self, db_session):
        src, *_ = await _source(db_session)
        bundle = await TableTransferService(db_session).export_model(src)
        dst, dst_app, dst_user, dst_engine = await _org(db_session)
        await _table(db_session, dst_app, dst, dst_user, "Widgets", [("title", "text")])
        await db_session.commit()

        await TableTransferService(db_session).import_model(
            dst, bundle, dst_user, app_id=dst_app, engine=dst_engine)
        await db_session.commit()

        target = await _org_table(db_session, dst, "Widgets")
        assert await _field_names(db_session, target) == {"title", "qty"}
        cols = {r[0] for r in (await db_session.execute(
            text("SELECT column_name FROM information_schema.columns "
                 "WHERE table_schema = split_part(:p,'.',1) "
                 "AND table_name = split_part(:p,'.',2)"),
            {"p": target.physical_table_name},
        )).all()}
        assert "qty" in cols, "the fields row exists but the column was not provisioned"

    async def test_a_field_the_bundle_does_not_have_survives(self, db_session):
        """Converge never drops. On the other side of a removed column is
        somebody's data, and an import is not the place to decide it is
        expendable."""
        src, *_ = await _source(db_session)
        bundle = await TableTransferService(db_session).export_model(src)
        dst, dst_app, dst_user, dst_engine = await _org(db_session)
        await _table(db_session, dst_app, dst, dst_user, "Widgets",
                     [("title", "text"), ("local_note", "text")])
        await db_session.commit()

        await TableTransferService(db_session).import_model(
            dst, bundle, dst_user, app_id=dst_app, engine=dst_engine)
        await db_session.commit()

        target = await _org_table(db_session, dst, "Widgets")
        assert "local_note" in await _field_names(db_session, target)

    async def test_a_clashing_field_type_is_reported_not_rewritten(self, db_session):
        """Retyping a live column can truncate or coerce, and nothing in an
        import knows enough about the existing rows to make that call."""
        src, *_ = await _source(db_session)
        bundle = await TableTransferService(db_session).export_model(src)
        dst, dst_app, dst_user, dst_engine = await _org(db_session)
        await _table(db_session, dst_app, dst, dst_user, "Widgets",
                     [("title", "text"), ("qty", "text")])
        await db_session.commit()

        svc = TableTransferService(db_session)
        await svc.import_model(dst, bundle, dst_user, app_id=dst_app, engine=dst_engine)
        await db_session.commit()

        target = await _org_table(db_session, dst, "Widgets")
        qty = (await db_session.execute(
            select(Field).where(Field.table_id == target.id, Field.name == "qty")
        )).scalar_one()
        assert qty.field_type == "text"
        assert any(i["kind"] == "field_type_mismatch" for i in svc.issues)

    async def test_importing_the_same_model_twice_changes_nothing_the_second_time(
        self, db_session
    ):
        """Re-running an import must be a no-op, not a second set of tables and
        a second FK column beside the first."""
        src, src_app, _user, _engine, widgets, parts = await _source(db_session)
        db_session.add(TableRelationship(
            id=str(uuid.uuid4()), app_id=src_app,
            from_table_id=widgets.id, to_table_id=parts.id,
            relationship_type="one_to_many", fk_column_name="part_id",
        ))
        await db_session.commit()
        bundle = await TableTransferService(db_session).export_model(src)
        dst, dst_app, dst_user, dst_engine = await _org(db_session)

        for _ in range(2):
            # `stamp_version=False` so the version gate is not what makes this
            # pass — the convergence is what is under test.
            await TableTransferService(db_session).import_model(
                dst, bundle, dst_user, app_id=dst_app, engine=dst_engine,
                stamp_version=False)
            await db_session.commit()

        names = (await db_session.execute(
            select(Table.name).where(Table.org_id == dst)
        )).scalars().all()
        assert sorted(names) == ["Parts", "Widgets"]
        target = await _org_table(db_session, dst, "Widgets")
        rels = (await db_session.execute(
            select(TableRelationship).where(TableRelationship.from_table_id == target.id)
        )).scalars().all()
        assert len(rels) == 1


class TestVersionGate:
    async def test_importing_the_version_the_org_already_has_is_refused(self, db_session):
        src, *_ = await _source(db_session)
        await DataModelService(db_session).publish_at(src, 7)
        bundle = await TableTransferService(db_session).export_model(src)
        dst, dst_app, dst_user, dst_engine = await _org(db_session)
        await TableTransferService(db_session).import_model(
            dst, bundle, dst_user, app_id=dst_app, engine=dst_engine)
        await db_session.commit()

        with pytest.raises(PikeException) as exc:
            await TableTransferService(db_session).import_model(
                dst, bundle, dst_user, app_id=dst_app, engine=dst_engine)

        assert exc.value.status_code == 409
        assert "7" in exc.value.message

    async def test_an_older_bundle_is_refused(self, db_session):
        src, *_ = await _source(db_session)
        await DataModelService(db_session).publish_at(src, 3)
        bundle = await TableTransferService(db_session).export_model(src)
        dst, dst_app, dst_user, dst_engine = await _org(db_session)
        await DataModelService(db_session).publish_at(dst, 9)
        await db_session.commit()

        with pytest.raises(PikeException):
            await TableTransferService(db_session).import_model(
                dst, bundle, dst_user, app_id=dst_app, engine=dst_engine)

    async def test_an_unversioned_bundle_imports_without_stamping(self, db_session):
        src, *_ = await _source(db_session)
        bundle = await TableTransferService(db_session).export_model(src)
        dst, dst_app, dst_user, dst_engine = await _org(db_session)

        await TableTransferService(db_session).import_model(
            dst, bundle, dst_user, app_id=dst_app, engine=dst_engine)
        await db_session.commit()

        assert (await DataModelService(db_session).status(dst))["version_number"] is None
        assert len((await db_session.execute(
            select(Table).where(Table.org_id == dst)
        )).scalars().all()) == 2

    async def test_converging_onto_extra_tables_warns_that_the_number_lies(self, db_session):
        """The target now says v7 while holding more than v7 does. Importable,
        but the number alone no longer proves the two installs match, and the
        user has to be told that rather than discover it later."""
        src, *_ = await _source(db_session)
        await DataModelService(db_session).publish_at(src, 7)
        bundle = await TableTransferService(db_session).export_model(src)
        dst, dst_app, dst_user, dst_engine = await _org(db_session)
        await _table(db_session, dst_app, dst, dst_user, "Local Only", [("note", "text")])
        await db_session.commit()

        svc = TableTransferService(db_session)
        await svc.import_model(dst, bundle, dst_user, app_id=dst_app, engine=dst_engine)
        await db_session.commit()

        assert (await DataModelService(db_session).status(dst))["version_number"] == 7
        assert any(i["kind"] == "fingerprint_mismatch" for i in svc.issues)


# ── the archive ───────────────────────────────────────────────────────────────


class TestModelZip:
    """The streamed form. It exists because the JSON bundle holds every row in
    memory at once, which is fine for a schema and untenable for an org's data —
    and because an app bundle no longer carries records, this is now the ONLY
    path a large org's rows can travel."""

    async def test_the_manifest_is_readable_without_the_rows(self, db_session):
        """Written first and uncompressed, so a client can size an import by
        slicing the head of the file — no zip library, no upload."""
        org_id, _app, _user, _engine, widgets, _parts = await _source(db_session)

        fh = await TableTransferService(db_session).export_model_zip(
            org_id, record_tables={widgets.id})
        with open_bundle(fh) as bundle:
            by_name = {t["name"]: t for t in bundle.manifest["tables"]}

        assert by_name["Widgets"]["has_records"] is True
        assert by_name["Parts"]["has_records"] is False
        # The rows streamed into `records/`; a manifest carrying them too would
        # defeat the entire point of the format.
        assert "records" not in by_name["Widgets"]
        assert by_name["Widgets"]["record_count"] == 3

    async def test_the_rows_arrive_through_the_archive(self, db_session):
        org_id, _app, _user, _engine, widgets, _parts = await _source(db_session)
        fh = await TableTransferService(db_session).export_model_zip(
            org_id, record_tables={widgets.id})
        dst, dst_app, dst_user, dst_engine = await _org(db_session)

        with open_bundle(fh) as opened:
            await TableTransferService(db_session).import_model(
                dst, opened.as_import_bundle(), dst_user,
                app_id=dst_app, engine=dst_engine)
        await db_session.commit()

        assert await _count(db_session, dst, "Widgets") == 3

    async def test_a_table_left_out_arrives_with_schema_and_no_rows(self, db_session):
        """The opt-in has to survive the archive, where "no rows wanted" and
        "no rows here" look identical from the manifest alone — which is why the
        flag is carried explicitly rather than inferred from an absent key."""
        org_id, _app, _user, _engine, widgets, _parts = await _source(db_session)
        fh = await TableTransferService(db_session).export_model_zip(
            org_id, record_tables={widgets.id})
        dst, dst_app, dst_user, dst_engine = await _org(db_session)

        with open_bundle(fh) as opened:
            await TableTransferService(db_session).import_model(
                dst, opened.as_import_bundle(), dst_user,
                app_id=dst_app, engine=dst_engine)
        await db_session.commit()

        parts = await _org_table(db_session, dst, "Parts")
        assert await _field_names(db_session, parts) == {"title"}
        assert await _count(db_session, dst, "Parts") == 0

    async def test_an_opted_out_table_does_not_touch_the_targets_rows(self, db_session):
        """Converge means the target's own data survives. A schema-only table in
        the bundle must not reach the rows already sitting in the match — in
        replace mode an empty row list would empty it, and that is the one
        outcome nobody asked for."""
        org_id, _app, _user, _engine, widgets, _parts = await _source(db_session)
        fh = await TableTransferService(db_session).export_model_zip(
            org_id, record_tables={widgets.id})
        dst, dst_app, dst_user, dst_engine = await _org(db_session)
        dst_parts = await _table(db_session, dst_app, dst, dst_user, "Parts",
                                 [("title", "text")])
        await _rows(db_session, dst_parts, 4)
        await db_session.commit()

        with open_bundle(fh) as opened:
            await TableTransferService(db_session).import_model(
                dst, opened.as_import_bundle(), dst_user, app_id=dst_app,
                engine=dst_engine, record_mode="replace")
        await db_session.commit()

        assert await _count(db_session, dst, "Parts") == 4

    async def test_an_empty_opted_in_table_is_still_opted_in(self, db_session):
        """`has_records` is not "this table had rows". An opted-in table that
        happens to be empty still says True, and replace mode then empties the
        target to match — which is what makes the model bundle able to express
        "these two installs hold the same data"."""
        org_id, app_id, user_id, _engine = await _org(db_session)
        empty = await _table(db_session, app_id, org_id, user_id, "Widgets",
                             [("title", "text")])
        await db_session.commit()

        fh = await TableTransferService(db_session).export_model_zip(
            org_id, record_tables={empty.id})
        dst, dst_app, dst_user, dst_engine = await _org(db_session)
        dst_widgets = await _table(db_session, dst_app, dst, dst_user, "Widgets",
                                   [("title", "text")])
        await _rows(db_session, dst_widgets, 2)
        await db_session.commit()

        with open_bundle(fh) as opened:
            await TableTransferService(db_session).import_model(
                dst, opened.as_import_bundle(), dst_user, app_id=dst_app,
                engine=dst_engine, record_mode="replace")
        await db_session.commit()

        assert await _count(db_session, dst, "Widgets") == 0
