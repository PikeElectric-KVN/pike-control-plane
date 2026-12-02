import secrets
from datetime import datetime, timedelta

import httpx
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.core.config import settings
from app.core.errors import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.core.logger import get_logger
from app.models.org_integration import SENDGRID
from app.models.org_invite import OrgInvite
from app.models.org import OrgMembership
from app.repositories.membership_repo import OrgInviteRepository
from app.repositories.org_repo import OrgMembershipRepository
from app.repositories.user_repo import UserRepository
from app.services.org_integration_service import OrgIntegrationService

logger = get_logger(__name__)


async def _send_org_invite_email(db: AsyncSession, org_id: str, invitee_email: str, token: str, org_name: str) -> None:
    integration = await OrgIntegrationService(db).get_integration(org_id, SENDGRID)
    if not integration:
        logger.warning(
            "org_invite_email_skipped: no SendGrid integration configured for org",
            org_id=org_id,
        )
        return

    sender_email = integration.metadata.get("sender_email")
    sender_name = integration.metadata.get("sender_name")
    if not sender_email or not sender_name:
        logger.warning(
            "org_invite_email_skipped: SendGrid integration missing sender_email/sender_name",
            org_id=org_id,
        )
        return

    accept_url = f"{settings.FRONTEND_URL}/accept-org-invite/{token}"
    payload = {
        "personalizations": [{"to": [{"email": invitee_email}]}],
        "from": {"email": sender_email, "name": sender_name},
        "subject": f"You've been invited to join {org_name} on {settings.APP_NAME}",
        "content": [{
            "type": "text/plain",
            "value": (
                f"You've been invited to join {org_name} on {settings.APP_NAME}.\n\n"
                f"Accept your invitation here:\n{accept_url}\n\n"
                f"This link expires in 7 days."
            ),
        }],
    }
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.post(
                "https://api.sendgrid.com/v3/mail/send",
                headers={"Authorization": f"Bearer {integration.key}", "Content-Type": "application/json"},
                json=payload,
            )
        if resp.status_code >= 400:
            logger.error("org_invite_email_failed", status=resp.status_code, body=resp.text[:200])
        else:
            logger.info("org_invite_email_sent", invitee_email=invitee_email)
    except Exception as exc:
        logger.error("org_invite_email_error", error=str(exc))


class OrgInvitationService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.invite_repo = OrgInviteRepository(db)
        self.org_membership_repo = OrgMembershipRepository(db)
        self.user_repo = UserRepository(db)

    async def send_invite(
        self,
        org_id: str,
        org_name: str,
        invitee_email: str,
        role: str,
        invited_by: str,
    ) -> OrgInvite:
        # If already a member, reject
        existing_user = await self.user_repo.get_by_email(invitee_email)
        if existing_user:
            existing_membership = await self.org_membership_repo.get_by_org_and_user(org_id, existing_user.id)
            if existing_membership:
                raise ConflictError(f"{invitee_email} is already a member of this organization")

        # Reject duplicate pending invite
        existing_invite = (await self.db.execute(
            select(OrgInvite).where(
                OrgInvite.org_id == org_id,
                OrgInvite.invitee_email == invitee_email,
                OrgInvite.status == "pending",
            )
        )).scalar_one_or_none()
        if existing_invite:
            raise ConflictError(f"A pending invite already exists for {invitee_email}")

        token = secrets.token_urlsafe(32)
        expires_at = datetime.utcnow() + timedelta(days=7)
        invite = await self.invite_repo.create(
            org_id=org_id,
            invitee_email=invitee_email,
            role=role,
            token=token,
            status="pending",
            expires_at=expires_at,
            invited_by=invited_by,
        )
        await _send_org_invite_email(self.db, org_id, invitee_email, token, org_name)
        logger.info("org_invite_sent", org_id=org_id, invitee_email=invitee_email)
        return invite

    async def accept_invite(self, token: str, user_id: str, user_email: str) -> OrgMembership:
        invite = await self.invite_repo.get_by_token(token)
        if not invite:
            raise NotFoundError("Invite not found or already used")
        # Only the invited email's account may accept — a leaked/guessed token
        # must not grant org membership to an arbitrary authenticated user.
        if (invite.invitee_email or "").strip().lower() != (user_email or "").strip().lower():
            raise ForbiddenError("This invitation was sent to a different email address")
        if invite.status != "pending":
            raise ValidationError(f"Invite is already {invite.status}")
        if invite.expires_at < datetime.utcnow():
            raise ValidationError("Invite has expired")

        existing = await self.org_membership_repo.get_by_org_and_user(invite.org_id, user_id)
        if existing:
            await self.invite_repo.update(invite, status="accepted")
            return existing

        membership = await self.org_membership_repo.create(
            org_id=invite.org_id,
            user_id=user_id,
            role=invite.role,
        )
        await self.invite_repo.update(invite, status="accepted")
        logger.info("org_invite_accepted", org_id=invite.org_id, user_id=user_id)
        return membership

    async def cancel_invite(self, invite_id: str) -> None:
        invite = await self.invite_repo.get_by_id(invite_id)
        if not invite:
            raise NotFoundError(f"Invite {invite_id} not found")
        if invite.status != "pending":
            raise ValidationError(f"Cannot cancel invite with status {invite.status}")
        await self.invite_repo.update(invite, status="cancelled")

    async def list_invites(self, org_id: str, offset: int = 0, limit: int = 50) -> tuple[list[OrgInvite], int]:
        return await self.invite_repo.list_by_org(org_id=org_id, offset=offset, limit=limit)

    async def get_by_token(self, token: str) -> OrgInvite | None:
        return await self.invite_repo.get_by_token(token)
