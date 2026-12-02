import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.encryption import decrypt_secret
from app.core.errors import PikeException, ValidationError
from app.models.app import App
from app.models.app_integration import ANTHROPIC, SENDGRID, SUPPORTED_TYPES
from app.models.org import Org
from app.services.integration_service import IntegrationService


async def _make_app(db: AsyncSession) -> str:
    org = Org(
        id=str(uuid.uuid4()),
        name="IntegrationTest Org",
        slug=f"int-test-org-{uuid.uuid4().hex[:8]}",
    )
    db.add(org)
    await db.flush()
    app_row = App(
        id=str(uuid.uuid4()),
        org_id=org.id,
        name="IntegrationTest App",
        status="draft",
    )
    db.add(app_row)
    await db.flush()
    return app_row.id


@pytest.mark.asyncio
class TestIntegrationService:
    async def test_get_key_returns_none_when_unset(self, db_session: AsyncSession):
        app_id = await _make_app(db_session)
        svc = IntegrationService(db_session)
        assert await svc.get_key(app_id, SENDGRID) is None
        assert await svc.get_key(app_id, ANTHROPIC) is None

    async def test_upsert_then_get_round_trip(self, db_session: AsyncSession):
        app_id = await _make_app(db_session)
        svc = IntegrationService(db_session)
        await svc.upsert(
            app_id=app_id,
            integration_type=SENDGRID,
            value="SG.real-key-value",
            metadata={"sender_email": "x@y.com", "sender_name": "X"},
            user_id=None,
        )
        assert await svc.get_key(app_id, SENDGRID) == "SG.real-key-value"

    async def test_upsert_encrypts_at_rest(self, db_session: AsyncSession):
        from sqlalchemy import select

        from app.models.app_integration import AppIntegration

        app_id = await _make_app(db_session)
        svc = IntegrationService(db_session)
        await svc.upsert(app_id, ANTHROPIC, "sk-ant-secret", None, None)

        row = (
            await db_session.execute(
                select(AppIntegration).where(AppIntegration.app_id == app_id)
            )
        ).scalar_one()
        assert row.encrypted_value != "sk-ant-secret"
        # Fernet ciphertext is URL-safe base64; sanity check on prefix
        assert row.encrypted_value.startswith("gAAAAA")
        assert decrypt_secret(row.encrypted_value) == "sk-ant-secret"

    async def test_upsert_overwrites_existing(self, db_session: AsyncSession):
        app_id = await _make_app(db_session)
        svc = IntegrationService(db_session)
        await svc.upsert(app_id, ANTHROPIC, "first", None, None)
        await svc.upsert(app_id, ANTHROPIC, "second", None, None)
        assert await svc.get_key(app_id, ANTHROPIC) == "second"

    async def test_get_integration_returns_metadata(self, db_session: AsyncSession):
        app_id = await _make_app(db_session)
        svc = IntegrationService(db_session)
        await svc.upsert(
            app_id,
            SENDGRID,
            "SG.k",
            {"sender_email": "foo@bar.com", "sender_name": "Foo"},
            None,
        )
        result = await svc.get_integration(app_id, SENDGRID)
        assert result is not None
        assert result.key == "SG.k"
        assert result.metadata["sender_email"] == "foo@bar.com"
        assert result.metadata["sender_name"] == "Foo"

    async def test_delete_removes_row(self, db_session: AsyncSession):
        app_id = await _make_app(db_session)
        svc = IntegrationService(db_session)
        await svc.upsert(app_id, ANTHROPIC, "x", None, None)
        assert await svc.delete(app_id, ANTHROPIC) is True
        assert await svc.get_key(app_id, ANTHROPIC) is None
        # Second delete is a no-op
        assert await svc.delete(app_id, ANTHROPIC) is False

    async def test_apps_are_isolated(self, db_session: AsyncSession):
        app_a = await _make_app(db_session)
        app_b = await _make_app(db_session)
        svc = IntegrationService(db_session)
        await svc.upsert(app_a, ANTHROPIC, "for-A", None, None)
        assert await svc.get_key(app_a, ANTHROPIC) == "for-A"
        assert await svc.get_key(app_b, ANTHROPIC) is None

    async def test_invalid_type_rejected(self, db_session: AsyncSession):
        svc = IntegrationService(db_session)
        with pytest.raises(ValidationError):
            await svc.get_key("any-app", "stripe")
        with pytest.raises(ValidationError):
            await svc.upsert("any-app", "stripe", "k", None, "u")

    async def test_empty_value_rejected(self, db_session: AsyncSession):
        app_id = await _make_app(db_session)
        svc = IntegrationService(db_session)
        with pytest.raises(ValidationError):
            await svc.upsert(app_id, ANTHROPIC, "  ", None, None)

    async def test_get_key_or_raise(self, db_session: AsyncSession):
        app_id = await _make_app(db_session)
        svc = IntegrationService(db_session)
        with pytest.raises(PikeException) as exc:
            await svc.get_key_or_raise(app_id, ANTHROPIC, code="ANTHROPIC_NOT_CONFIGURED")
        assert exc.value.code == "ANTHROPIC_NOT_CONFIGURED"

        await svc.upsert(app_id, ANTHROPIC, "real-key", None, None)
        assert await svc.get_key_or_raise(app_id, ANTHROPIC, code="X") == "real-key"

    async def test_list_for_app_always_returns_all_types(self, db_session: AsyncSession):
        app_id = await _make_app(db_session)
        svc = IntegrationService(db_session)
        rows = await svc.list_for_app(app_id)
        # One card per supported type (sendgrid, anthropic, openai, …), so this
        # stays correct as new integration types are added to SUPPORTED_TYPES.
        assert {r["integration_type"] for r in rows} == set(SUPPORTED_TYPES)
        assert all(r["configured"] is False for r in rows)

        await svc.upsert(
            app_id,
            SENDGRID,
            "SG.k",
            {"sender_email": "a@b.com", "sender_name": "A"},
            None,
        )
        rows = await svc.list_for_app(app_id)
        sg_row = next(r for r in rows if r["integration_type"] == SENDGRID)
        an_row = next(r for r in rows if r["integration_type"] == ANTHROPIC)
        assert sg_row["configured"] is True
        assert sg_row["metadata"]["sender_email"] == "a@b.com"
        assert an_row["configured"] is False
