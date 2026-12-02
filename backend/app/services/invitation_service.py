import secrets
from datetime import datetime, timedelta

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.emitter import emit_event
from app.audit.events import EventCategory, EventType
from app.core.config import settings
from app.core.errors import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.core.logger import get_logger
from app.models.app_integration import SENDGRID
from app.models.app_invite import AppInvite
from app.models.app_membership import AppMembership
from app.repositories.membership_repo import AppInviteRepository, AppMembershipRepository
from app.repositories.org_repo import OrgMembershipRepository
from app.repositories.user_repo import UserRepository
from app.schemas.membership import InviteRequest
from app.services.integration_service import IntegrationService

logger = get_logger(__name__)


async def _send_invite_email(db: AsyncSession, app_id: str, invitee_email: str, token: str) -> None:
    integration = await IntegrationService(db).get_integration(app_id, SENDGRID)
    if not integration:
        logger.warning(
            "invite_email_skipped: no SendGrid integration configured for app",
            app_id=app_id,
        )
        return

    sender_email = integration.metadata.get("sender_email")
    sender_name = integration.metadata.get("sender_name")
    if not sender_email or not sender_name:
        logger.warning(
            "invite_email_skipped: SendGrid integration missing sender_email/sender_name",
            app_id=app_id,
        )
        return

    accept_url = f"{settings.FRONTEND_URL}/invitations/{token}/accept"
    payload = {
        "personalizations": [{"to": [{"email": invitee_email}]}],
        "from": {"email": sender_email, "name": sender_name},
        "subject": f"You've been invited to join an app on {settings.APP_NAME}",
        "content": [{
            "type": "text/plain",
            "value": (
                f"You've been invited to join an app on {settings.APP_NAME}.\n\n"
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
            logger.error("invite_email_failed", status=resp.status_code, body=resp.text[:200])
        else:
            logger.info("invite_email_sent", invitee_email=invitee_email)
    except Exception as exc:
        logger.error("invite_email_error", error=str(exc))


class InvitationService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.invite_repo = AppInviteRepository(db)
        self.membership_repo = AppMembershipRepository(db)
        self.org_membership_repo = OrgMembershipRepository(db)
        self.user_repo = UserRepository(db)

    async def send_invite(
        self,
        app_id: str,
        org_id: str,
        data: InviteRequest,
        invited_by: str,
    ) -> AppInvite:
        token = secrets.token_urlsafe(32)
        expires_at = datetime.utcnow() + timedelta(days=7)

        invite = await self.invite_repo.create(
            app_id=app_id,
            invitee_email=data.invitee_email,
            role_id=data.role_id,
            token=token,
            status="pending",
            expires_at=expires_at,
            invited_by=invited_by,
        )

        logger.info("invite_sent", app_id=app_id, invitee_email=data.invitee_email, token=token)
        await _send_invite_email(self.db, app_id, data.invitee_email, token)

        await emit_event(
            db=self.db,
            org_id=org_id,
            event_category=EventCategory.ADMIN,
            event_type=EventType.INVITE_SENT,
            actor_id=invited_by,
            app_id=app_id,
            resource_type="invite",
            resource_id=invite.id,
            after={"invitee_email": data.invitee_email},
        )

        return invite

    async def accept_invite(self, token: str, user_id: str, user_email: str) -> AppMembership:
        invite = await self.invite_repo.get_by_token(token)
        if not invite:
            raise NotFoundError("Invite not found or has already been used")

        # The invite is addressed to a specific email — only that account may
        # accept it, otherwise anyone holding the token gains the invited role.
        if (invite.invitee_email or "").strip().lower() != (user_email or "").strip().lower():
            raise ForbiddenError("This invitation was sent to a different email address")

        if invite.status != "pending":
            raise ValidationError(f"Invite is already {invite.status}")

        if invite.expires_at < datetime.utcnow():
            raise ValidationError("Invite has expired")

        existing = await self.membership_repo.get_by_app_and_user(invite.app_id, user_id)
        if existing:
            raise ConflictError("You are already a member of this app")

        # Resolve org_id from the app
        from sqlalchemy import text
        result = await self.db.execute(
            text("SELECT org_id FROM apps WHERE id = :id"), {"id": invite.app_id}
        )
        row = result.fetchone()
        org_id = row[0] if row else "00000000-0000-0000-0000-000000000000"

        # Add to app membership
        membership = await self.membership_repo.create(
            app_id=invite.app_id,
            user_id=user_id,
            role_id=invite.role_id,
        )

        # Add to org membership if not already a member
        org_membership = await self.org_membership_repo.get_by_org_and_user(org_id, user_id)
        if not org_membership:
            await self.org_membership_repo.create(
                org_id=org_id,
                user_id=user_id,
                role="member",
            )

        await self.invite_repo.update(invite, status="accepted")

        await emit_event(
            db=self.db,
            org_id=org_id,
            event_category=EventCategory.ADMIN,
            event_type=EventType.INVITE_ACCEPTED,
            actor_id=user_id,
            app_id=invite.app_id,
            resource_type="invite",
            resource_id=invite.id,
        )

        return membership

    async def cancel_invite(self, invite_id: str, org_id: str, actor_id: str,
                            app_id: str | None = None) -> None:
        invite = await self.invite_repo.get_by_id(invite_id)
        if not invite:
            raise NotFoundError(f"Invite {invite_id} not found")

        # Scoped to the app in the URL. The caller was authorised against
        # `{app_id}`, so without this an app admin who learns an invite id can
        # revoke a pending invitation belonging to another app — in another org.
        # 404 rather than 403: the caller has no business knowing it exists.
        if app_id is not None and invite.app_id != app_id:
            raise NotFoundError(f"Invite {invite_id} not found")

        if invite.status != "pending":
            raise ValidationError(f"Cannot cancel invite with status {invite.status}")

        await self.invite_repo.update(invite, status="cancelled")

    async def list_invites(self, app_id: str, offset: int = 0, limit: int = 50) -> tuple[list[AppInvite], int]:
        return await self.invite_repo.list_by_app(app_id=app_id, offset=offset, limit=limit)
