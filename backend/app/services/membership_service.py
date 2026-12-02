from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.emitter import emit_event
from app.audit.events import EventCategory, EventType
from app.core.errors import ConflictError, NotFoundError
from app.models.app_membership import AppMembership
from app.repositories.membership_repo import AppMembershipRepository


class MembershipService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.membership_repo = AppMembershipRepository(db)

    async def add_member(
        self,
        app_id: str,
        org_id: str,
        user_id: str,
        role_id: str,
        actor_id: str,
        portal_only: bool = False,
    ) -> AppMembership:
        existing = await self.membership_repo.get_by_app_and_user(app_id, user_id)
        if existing:
            raise ConflictError(f"User {user_id} is already a member of app {app_id}")

        membership = await self.membership_repo.create(
            app_id=app_id,
            user_id=user_id,
            role_id=role_id,
            portal_only=portal_only,
        )

        await emit_event(
            db=self.db,
            org_id=org_id,
            event_category=EventCategory.ADMIN,
            event_type=EventType.MEMBER_ADDED,
            actor_id=actor_id,
            app_id=app_id,
            resource_type="membership",
            resource_id=membership.id,
            after={"user_id": user_id, "role_id": role_id, "portal_only": portal_only},
        )

        return membership

    async def update_member_role(
        self,
        app_id: str,
        org_id: str,
        user_id: str,
        role_id: str | None,
        actor_id: str,
        portal_only: bool | None = None,
    ) -> AppMembership:
        membership = await self.membership_repo.get_by_app_and_user(app_id, user_id)
        if not membership:
            raise NotFoundError(f"User {user_id} is not a member of app {app_id}")

        before = {"role_id": membership.role_id, "portal_only": getattr(membership, "portal_only", False)}
        updated = await self.membership_repo.update(membership, role_id=role_id, portal_only=portal_only)

        await emit_event(
            db=self.db,
            org_id=org_id,
            event_category=EventCategory.ADMIN,
            event_type="MEMBER_ROLE_UPDATED",
            actor_id=actor_id,
            app_id=app_id,
            resource_type="membership",
            resource_id=membership.id,
            before=before,
            after={"role_id": role_id, "portal_only": getattr(updated, "portal_only", False)},
        )

        return updated

    async def remove_member(
        self, app_id: str, org_id: str, user_id: str, actor_id: str
    ) -> None:
        membership = await self.membership_repo.get_by_app_and_user(app_id, user_id)
        if not membership:
            raise NotFoundError(f"User {user_id} is not a member of app {app_id}")

        await emit_event(
            db=self.db,
            org_id=org_id,
            event_category=EventCategory.ADMIN,
            event_type=EventType.MEMBER_REMOVED,
            actor_id=actor_id,
            app_id=app_id,
            resource_type="membership",
            resource_id=membership.id,
            before={"user_id": user_id},
        )

        await self.membership_repo.delete(membership)

    async def list_members(self, app_id: str, offset: int = 0, limit: int = 50) -> tuple[list[AppMembership], int]:
        return await self.membership_repo.list_by_app(app_id=app_id, offset=offset, limit=limit)

    async def get_membership(self, app_id: str, user_id: str) -> AppMembership:
        membership = await self.membership_repo.get_by_app_and_user(app_id, user_id)
        if not membership:
            raise NotFoundError(f"User {user_id} is not a member of app {app_id}")
        return membership
