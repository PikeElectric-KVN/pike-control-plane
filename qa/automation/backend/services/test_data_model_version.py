"""The org data model as a versioned, comparable asset.

Tables stopped belonging to apps, which left the schema an org asset with no way
to say what state it is in. `DataModelService` gives it the two things
`AppVersion` gives an app — a release number and a content hash — and these
tests pin the one property the whole scheme rests on:

    two orgs holding the same model must fingerprint identically, and two orgs
    holding different models must not.

Everything else here is a consequence of that. What the fingerprint covers is a
judgement call (ids and physical names out, because they are regenerated per
install; labels and canvas coordinates out, because they are cosmetic), so the
inclusion and exclusion lists are pinned explicitly rather than left to the
implementation to decide quietly later.

Plain ORM rows throughout — the fingerprint reads catalogue tables only and
never touches a physical table, so there is no DDL to provision or clean up.
"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import PikeException
from app.models.app import App
from app.models.field import Field
from app.models.org import Org
from app.models.relationship import TableRelationship
from app.models.table import Table
from app.models.user import User
from app.services.data_model_service import DataModelService

pytestmark = pytest.mark.asyncio


# ── seeding ───────────────────────────────────────────────────────────────────


async def _org(db: AsyncSession) -> tuple[str, str, str]:
    """An org with one user and one app. Returns `(org_id, app_id, user_id)`.

    The app exists only because `table_relationships.app_id` is still NOT NULL —
    a leftover from the old ownership model. Nothing here treats it as owning
    anything.
    """
    uid = uuid.uuid4().hex[:8]
    org = Org(id=str(uuid.uuid4()), name=f"Org {uid}", slug=f"org-{uid}")
    user = User(id=str(uuid.uuid4()), email=f"u-{uid}@example.com",
                hashed_password="x", full_name="U")
    db.add_all([org, user])
    await db.flush()
    app = App(id=str(uuid.uuid4()), org_id=org.id, name=f"App {uid}", created_by=user.id)
    db.add(app)
    await db.flush()
    return org.id, app.id, user.id


async def _table(db: AsyncSession, org_id: str, name: str, **kw) -> Table:
    # The physical name is deliberately randomised: it differs between two
    # installs of the same model, and the fingerprint must not notice.
    t = Table(
        id=str(uuid.uuid4()), org_id=org_id, name=name,
        physical_table_name=f"s_{uuid.uuid4().hex[:12]}.{name.lower().replace(' ', '_')}",
        **kw,
    )
    db.add(t)
    await db.flush()
    return t


async def _field(db: AsyncSession, table: Table, name: str, field_type="text", **kw) -> Field:
    f = Field(id=str(uuid.uuid4()), table_id=table.id, name=name, field_type=field_type, **kw)
    db.add(f)
    await db.flush()
    return f


async def _rel(db: AsyncSession, app_id: str, src: Table, dst: Table, **kw) -> TableRelationship:
    r = TableRelationship(
        id=str(uuid.uuid4()), app_id=app_id,
        from_table_id=src.id, to_table_id=dst.id,
        relationship_type=kw.pop("relationship_type", "one_to_many"),
        fk_column_name=kw.pop("fk_column_name", "parent_id"),
        **kw,
    )
    db.add(r)
    await db.flush()
    return r


async def _model(db: AsyncSession) -> tuple[str, str, str, Table, Table]:
    """A two-table model with a relationship between them.

    Returns `(org_id, app_id, user_id, work_orders, assets)`.
    """
    org_id, app_id, user_id = await _org(db)
    wo = await _table(db, org_id, "Work Orders")
    assets = await _table(db, org_id, "Assets")
    await _field(db, wo, "status", is_required=True)
    await _field(db, wo, "cost", field_type="number")
    await _field(db, assets, "serial", is_unique=True)
    await _rel(db, app_id, wo, assets)
    return org_id, app_id, user_id, wo, assets


# ── what the fingerprint means ────────────────────────────────────────────────


class TestFingerprintIdentity:
    """Same model ⇒ same hash; different model ⇒ different hash. Nothing in this
    class is incidental: each exclusion is something that legitimately differs
    between two installs, and each inclusion is something that changes what the
    model can store."""

    async def test_two_orgs_built_the_same_way_fingerprint_identically(self, db_session):
        """The property the whole scheme rests on.

        The two orgs share nothing — different ids, different physical table
        names, different apps — so a hash that reached any of those would differ
        here, and "staging matches prod" could never be answered by comparison.
        """
        svc = DataModelService(db_session)
        org_a, *_ = await _model(db_session)
        org_b, *_ = await _model(db_session)

        assert await svc.fingerprint(org_a) == await svc.fingerprint(org_b)

    async def test_recomputing_an_untouched_model_gives_the_same_hash(self, db_session):
        """Stability across reads. Dict iteration order or a non-canonical JSON
        encoding would show up here first."""
        svc = DataModelService(db_session)
        org_id, *_ = await _model(db_session)

        assert await svc.fingerprint(org_id) == await svc.fingerprint(org_id)

    async def test_adding_a_field_changes_it(self, db_session):
        svc = DataModelService(db_session)
        org_id, _app, _user, wo, _assets = await _model(db_session)
        before = await svc.fingerprint(org_id)

        await _field(db_session, wo, "priority")

        assert await svc.fingerprint(org_id) != before

    async def test_renaming_a_field_changes_it(self, db_session):
        svc = DataModelService(db_session)
        org_id, _app, _user, wo, _assets = await _model(db_session)
        before = await svc.fingerprint(org_id)

        field = await _field_named(db_session, wo, "status")
        field.name = "state"
        await db_session.flush()

        assert await svc.fingerprint(org_id) != before

    async def test_retyping_a_field_changes_it(self, db_session):
        """A text column and a number column hold different things. Two installs
        that disagree on this are not the same model, however identical the
        names look in a list."""
        svc = DataModelService(db_session)
        org_id, _app, _user, wo, _assets = await _model(db_session)
        before = await svc.fingerprint(org_id)

        field = await _field_named(db_session, wo, "status")
        assert field.field_type == "text", "the seed must start somewhere else"
        field.field_type = "number"
        await db_session.flush()

        assert await svc.fingerprint(org_id) != before

    async def test_a_constraint_change_alone_changes_it(self, db_session):
        """`is_required` / `is_unique` decide what the table will accept, so a
        model that dropped a NOT NULL is a different model even though every
        name and type still matches."""
        svc = DataModelService(db_session)
        org_id, _app, _user, wo, _assets = await _model(db_session)
        before = await svc.fingerprint(org_id)

        field = await _field_named(db_session, wo, "status")
        field.is_required = not field.is_required
        await db_session.flush()

        assert await svc.fingerprint(org_id) != before

    async def test_a_new_table_changes_it(self, db_session):
        svc = DataModelService(db_session)
        org_id, *_ = await _model(db_session)
        before = await svc.fingerprint(org_id)

        await _table(db_session, org_id, "Inspections")

        assert await svc.fingerprint(org_id) != before

    async def test_a_new_relationship_changes_it(self, db_session):
        svc = DataModelService(db_session)
        org_id, app_id, _user, wo, assets = await _model(db_session)
        before = await svc.fingerprint(org_id)

        await _rel(db_session, app_id, assets, wo, fk_column_name="wo_id")

        assert await svc.fingerprint(org_id) != before


class TestFingerprintIgnores:
    """The exclusions, pinned. Every one of these is something an install varies
    on its own; if any started counting, a faithful copy would report as drifted
    and the signal would be worthless."""

    async def test_a_canvas_move_does_not_change_it(self, db_session):
        """Dragging a box in the designer is not a schema change."""
        svc = DataModelService(db_session)
        org_id, app_id, _user, wo, assets = await _model(db_session)
        rel = await _rel(db_session, app_id, assets, wo, fk_column_name="wo_id")
        before = await svc.fingerprint(org_id)

        rel.canvas_x, rel.canvas_y = 980.0, 412.5
        await db_session.flush()

        assert await svc.fingerprint(org_id) == before

    async def test_cosmetic_text_does_not_change_it(self, db_session):
        """Labels, descriptions and display order are presentation. Two orgs
        that disagree only on a field's label hold the same data."""
        svc = DataModelService(db_session)
        org_id, _app, _user, wo, _assets = await _model(db_session)
        before = await svc.fingerprint(org_id)

        wo.description = "Scheduled maintenance work"
        wo.display_name = "Work Order Queue"
        field = await _field_named(db_session, wo, "status")
        field.label = "Current status"
        field.display_order = 17
        await db_session.flush()

        assert await svc.fingerprint(org_id) == before

    async def test_system_fields_do_not_change_it(self, db_session):
        """The platform creates these identically everywhere, so they carry no
        information — and counting them would make the hash depend on which
        platform version provisioned the table."""
        svc = DataModelService(db_session)
        org_id, _app, _user, wo, _assets = await _model(db_session)
        before = await svc.fingerprint(org_id)

        await _field(db_session, wo, "created_by", is_system=True)

        assert await svc.fingerprint(org_id) == before

    async def test_case_and_padding_in_names_do_not_change_it(self, db_session):
        """Names are compared the way the platform compares them — table names
        are unique per org case-insensitively — so "Work Orders" and "work
        orders" are one table, not two models."""
        svc = DataModelService(db_session)
        org_id, _app, _user, wo, _assets = await _model(db_session)
        before = await svc.fingerprint(org_id)

        wo.name = "  WORK ORDERS "
        await db_session.flush()

        assert await svc.fingerprint(org_id) == before

    async def test_another_orgs_tables_do_not_change_it(self, db_session):
        """Scoping check. A fingerprint that leaked across orgs would make every
        org in a shared control plane drift whenever any other one changed."""
        svc = DataModelService(db_session)
        org_id, *_ = await _model(db_session)
        before = await svc.fingerprint(org_id)

        other_org, *_ = await _org(db_session)
        await _table(db_session, other_org, "Somebody Elses Table")

        assert await svc.fingerprint(org_id) == before


class TestRelationshipScope:
    async def test_a_siblings_relationship_still_counts(self, db_session):
        """Relationships are read by TABLE, not by `app_id`.

        `table_relationships.app_id` survives from the old ownership model, but a
        relationship between two org tables is part of the org's model no matter
        which app drew it. Scoping by app is exactly how an app export could
        ship a table while leaving behind the relationship that gives it
        meaning — so the model must not repeat that mistake.
        """
        svc = DataModelService(db_session)
        org_id, _app, user_id, wo, assets = await _model(db_session)
        before = await svc.fingerprint(org_id)

        sibling = App(id=str(uuid.uuid4()), org_id=org_id, name="Sibling", created_by=user_id)
        db_session.add(sibling)
        await db_session.flush()
        await _rel(db_session, sibling.id, assets, wo, fk_column_name="wo_id")

        assert await svc.fingerprint(org_id) != before


# ── publishing ────────────────────────────────────────────────────────────────


class TestPublish:
    async def test_the_first_publish_is_version_one(self, db_session):
        svc = DataModelService(db_session)
        org_id, *_ = await _model(db_session)

        version = await svc.publish(org_id, release_notes="initial")

        assert version.version_number == 1
        assert version.fingerprint == await svc.fingerprint(org_id)
        assert version.release_notes == "initial"

    async def test_publishing_again_advances_the_number(self, db_session):
        svc = DataModelService(db_session)
        org_id, _app, _user, wo, _assets = await _model(db_session)
        await svc.publish(org_id)

        await _field(db_session, wo, "priority")
        second = await svc.publish(org_id)

        assert second.version_number == 2

    async def test_the_snapshot_records_the_model_as_published(self, db_session):
        """The stored snapshot is what lets two versions be diffed later without
        either bundle still being around."""
        svc = DataModelService(db_session)
        org_id, *_ = await _model(db_session)

        version = await svc.publish(org_id)

        names = [t["name"] for t in version.snapshot["tables"]]
        assert names == ["assets", "work orders"]
        assert len(version.snapshot["relationships"]) == 1

    async def test_publish_at_lands_on_the_number_it_is_given(self, db_session):
        """Import depends on this. A bundle carries the number its source was
        published at, and the target has to land on that same number — otherwise
        "v7" means one thing here and another there, and comparing installs by
        number is meaningless."""
        svc = DataModelService(db_session)
        org_id, *_ = await _model(db_session)

        version = await svc.publish_at(org_id, 7)

        assert version.version_number == 7
        assert await svc.latest_version_number(org_id) == 7

    async def test_the_same_number_cannot_be_published_twice(self, db_session):
        svc = DataModelService(db_session)
        org_id, *_ = await _model(db_session)
        await svc.publish_at(org_id, 7)

        with pytest.raises(PikeException) as exc:
            await svc.publish_at(org_id, 7)

        assert exc.value.status_code == 409

    async def test_each_org_counts_separately(self, db_session):
        svc = DataModelService(db_session)
        org_a, *_ = await _model(db_session)
        org_b, *_ = await _model(db_session)
        await svc.publish(org_a)
        await svc.publish(org_a)

        assert (await svc.publish(org_b)).version_number == 1


class TestStatus:
    async def test_an_unpublished_org_has_no_version_and_has_not_drifted(self, db_session):
        """Never published is not the same as out of date — nothing has been
        claimed yet, so there is nothing to contradict."""
        svc = DataModelService(db_session)
        org_id, *_ = await _model(db_session)

        status = await svc.status(org_id)

        assert status["version_number"] is None
        assert status["drifted"] is False
        assert status["current_fingerprint"] == await svc.fingerprint(org_id)

    async def test_straight_after_publishing_the_two_fingerprints_agree(self, db_session):
        svc = DataModelService(db_session)
        org_id, *_ = await _model(db_session)
        await svc.publish(org_id)

        status = await svc.status(org_id)

        assert status["version_number"] == 1
        assert status["published_fingerprint"] == status["current_fingerprint"]
        assert status["drifted"] is False

    async def test_a_change_after_publishing_shows_as_drift(self, db_session):
        """The reason a fingerprint is carried as well as a number. The org
        still calls itself v1 and is no longer v1; only the hash can see that,
        and without it every comparison against another install is a lie.
        """
        svc = DataModelService(db_session)
        org_id, _app, _user, wo, _assets = await _model(db_session)
        await svc.publish(org_id)

        await _field(db_session, wo, "added_by_hand")
        status = await svc.status(org_id)

        assert status["version_number"] == 1
        assert status["drifted"] is True
        assert status["published_fingerprint"] != status["current_fingerprint"]

    async def test_status_reports_the_highest_version_not_the_newest_row(self, db_session):
        """Read by number, so a back-filled or out-of-order publish cannot make
        "where this org is" ambiguous."""
        svc = DataModelService(db_session)
        org_id, *_ = await _model(db_session)
        await svc.publish_at(org_id, 9)
        await svc.publish_at(org_id, 3)

        assert (await svc.status(org_id))["version_number"] == 9


class TestAssertAdvances:
    """An import must move the target FORWARD. A version number is worth
    something only while one number names one model everywhere, and that holds
    only if a given version lands on a target once."""

    async def test_a_newer_bundle_is_allowed(self, db_session):
        svc = DataModelService(db_session)
        org_id, *_ = await _model(db_session)
        await svc.publish_at(org_id, 5)

        await svc.assert_advances(org_id, 6)  # no raise

    async def test_the_same_version_is_refused(self, db_session):
        """Re-running v7 over an org already at v7 would leave two installs
        calling different schemas "v7" — the exact confusion versions exist to
        prevent."""
        svc = DataModelService(db_session)
        org_id, *_ = await _model(db_session)
        await svc.publish_at(org_id, 7)

        with pytest.raises(PikeException) as exc:
            await svc.assert_advances(org_id, 7)

        assert exc.value.status_code == 409
        assert "7" in exc.value.message

    async def test_an_older_version_is_refused(self, db_session):
        svc = DataModelService(db_session)
        org_id, *_ = await _model(db_session)
        await svc.publish_at(org_id, 9)

        with pytest.raises(PikeException):
            await svc.assert_advances(org_id, 7)

    async def test_an_unversioned_org_accepts_anything(self, db_session):
        svc = DataModelService(db_session)
        org_id, *_ = await _model(db_session)

        await svc.assert_advances(org_id, 1)  # no raise

    async def test_an_unversioned_bundle_is_not_policed(self, db_session):
        """Nothing to enforce — and refusing here would block every import of a
        model that was never published."""
        svc = DataModelService(db_session)
        org_id, *_ = await _model(db_session)
        await svc.publish_at(org_id, 4)

        await svc.assert_advances(org_id, None)  # no raise


# ── helpers used above ────────────────────────────────────────────────────────


async def _field_named(db: AsyncSession, table: Table, name: str) -> Field:
    """The named field, by name rather than by position.

    Deliberately not "the first field": a positional pick silently becomes a
    no-op the moment the seed order shifts or a field's type happens to match
    what the test was about to set it to, and the assertion then passes for the
    wrong reason.
    """
    from sqlalchemy import select

    return (await db.execute(
        select(Field).where(Field.table_id == table.id, Field.name == name)
    )).scalar_one()
