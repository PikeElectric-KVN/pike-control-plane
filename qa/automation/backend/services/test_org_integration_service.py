import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.encryption import decrypt_secret
from app.core.errors import ValidationError
from app.models.org import Org
from app.models.org_integration import SENDGRID
from app.services.org_integration_service import OrgIntegrationService


async def _make_org(db: AsyncSession) -> str:
    org = Org(
        id=str(uuid.uuid4()),
        name="OrgIntegrationTest Org",
        slug=f"org-int-test-{uuid.uuid4().hex[:8]}",
    )
    db.add(org)
    await db.flush()
    return org.id


@pytest.mark.asyncio
class TestOrgIntegrationService:
    async def test_get_returns_none_when_unset(self, db_session: AsyncSession):
        org_id = await _make_org(db_session)
        svc = OrgIntegrationService(db_session)
        assert await svc.get_integration(org_id, SENDGRID) is None

    async def test_upsert_then_get_round_trip(self, db_session: AsyncSession):
        org_id = await _make_org(db_session)
        svc = OrgIntegrationService(db_session)
        await svc.upsert(
            org_id=org_id,
            integration_type=SENDGRID,
            value="SG.org-key",
            metadata={"sender_email": "ops@example.com", "sender_name": "Org Ops"},
            user_id=None,
        )
        got = await svc.get_integration(org_id, SENDGRID)
        assert got is not None
        assert got.key == "SG.org-key"
        assert got.metadata["sender_email"] == "ops@example.com"

    async def test_upsert_encrypts_at_rest(self, db_session: AsyncSession):
        from sqlalchemy import select

        from app.models.org_integration import OrgIntegration

        org_id = await _make_org(db_session)
        svc = OrgIntegrationService(db_session)
        await svc.upsert(
            org_id,
            SENDGRID,
            "SG.real",
            {"sender_email": "a@b.com", "sender_name": "A"},
            None,
        )
        row = (
            await db_session.execute(
                select(OrgIntegration).where(OrgIntegration.org_id == org_id)
            )
        ).scalar_one()
        assert row.encrypted_value != "SG.real"
        assert row.encrypted_value.startswith("gAAAAA")
        assert decrypt_secret(row.encrypted_value) == "SG.real"

    async def test_orgs_are_isolated(self, db_session: AsyncSession):
        org_a = await _make_org(db_session)
        org_b = await _make_org(db_session)
        svc = OrgIntegrationService(db_session)
        await svc.upsert(
            org_a,
            SENDGRID,
            "SG.for-A",
            {"sender_email": "a@b.com", "sender_name": "A"},
            None,
        )
        got_a = await svc.get_integration(org_a, SENDGRID)
        got_b = await svc.get_integration(org_b, SENDGRID)
        assert got_a is not None and got_a.key == "SG.for-A"
        assert got_b is None

    async def test_delete_removes_row(self, db_session: AsyncSession):
        org_id = await _make_org(db_session)
        svc = OrgIntegrationService(db_session)
        await svc.upsert(
            org_id,
            SENDGRID,
            "SG.x",
            {"sender_email": "a@b.com", "sender_name": "A"},
            None,
        )
        assert await svc.delete(org_id, SENDGRID) is True
        assert await svc.get_integration(org_id, SENDGRID) is None
        assert await svc.delete(org_id, SENDGRID) is False

    async def test_invalid_type_rejected(self, db_session: AsyncSession):
        svc = OrgIntegrationService(db_session)
        with pytest.raises(ValidationError):
            await svc.get_integration("any-org", "anthropic")
        with pytest.raises(ValidationError):
            await svc.upsert("any-org", "anthropic", "x", None, None)
