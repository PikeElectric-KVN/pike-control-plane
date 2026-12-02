from typing import Annotated, Optional
from datetime import datetime

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select, or_
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.core.errors import ForbiddenError, NotFoundError
from app.models.app import App
from app.models.app_membership import AppMembership
from app.models.org import OrgMembership
from app.models.user import User
from app.models.workflow_approval import WorkflowApproval
from app.services.permission_service import PermissionService
from app.workflow.engine import resume_after_approval

router = APIRouter()


async def _authorize_approval(
    approval_id: str, db: AsyncSession, current_user: User
) -> WorkflowApproval:
    """Load an approval and confirm the caller may act on it.

    Mirrors the visibility rule in ``list_my_approvals``: a user can act on an
    approval only if they are its designated approver OR a member of the app the
    approval belongs to. Without this, any authenticated user who learns an
    approval id could decide another tenant's approval.
    """
    # `workflow_approvals` is Tier B, and an approval id in a URL is the whole
    # of what we have — there is no control-plane row to resolve the shard
    # from, so the shard has to be found by asking which one holds the id.
    # `app_memberships` below stays control-plane; the two halves of this check
    # are on different planes.
    from app.db.routing import data_db_holding

    data = await data_db_holding(db, "workflow_approvals", approval_id)
    approval = await data.get(WorkflowApproval, approval_id) if data else None
    if approval is None:
        raise NotFoundError("Approval not found")

    if approval.approver_user_id == current_user.id:
        return approval

    if approval.app_id is not None:
        is_member = await db.scalar(
            select(AppMembership.id).where(
                AppMembership.app_id == approval.app_id,
                AppMembership.user_id == current_user.id,
            )
        )
        if is_member:
            return approval

        # Implicit admins hold no `app_memberships` row by design — `require_app_member`
        # fabricates a virtual one for them — so the literal lookup above misses a super
        # admin or org owner who is not enrolled in the app. `/my-approvals` fans out
        # over every shard and has no such restriction, so without this the queue lists
        # approvals the detail route then refuses; and an app whose last enrolled member
        # leaves has a paused run nobody can resume.
        if await PermissionService(db).has_implicit_admin(current_user.id, approval.app_id):
            return approval

    raise ForbiddenError("You do not have permission to act on this approval")


class WorkflowApprovalResponse(BaseModel):
    id: str
    workflow_id: str
    run_id: str
    step_id: str
    app_id: Optional[str]
    record_id: Optional[str]
    approver_user_id: Optional[str]
    status: str
    decision_note: Optional[str]
    decided_by: Optional[str]
    created_at: str
    decided_at: Optional[str]

    @classmethod
    def from_orm(cls, a: WorkflowApproval) -> "WorkflowApprovalResponse":
        return cls(
            id=a.id,
            workflow_id=a.workflow_id,
            run_id=a.run_id,
            step_id=a.step_id,
            app_id=a.app_id,
            record_id=a.record_id,
            approver_user_id=a.approver_user_id,
            status=a.status,
            decision_note=a.decision_note,
            decided_by=a.decided_by,
            created_at=a.created_at.isoformat(),
            decided_at=a.decided_at.isoformat() if a.decided_at else None,
        )


class DecisionRequest(BaseModel):
    note: Optional[str] = None


@router.get("/my-approvals", response_model=list[WorkflowApprovalResponse], tags=["approvals"])
async def list_my_approvals(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    status: str = Query("pending"),
) -> list[WorkflowApprovalResponse]:
    """Return approvals that the current user can act on."""
    # Apps the user is a member of — plus the ones they administer *implicitly*.
    # Super admins and org owners/admins deliberately hold no `app_memberships`
    # row (`org_service.create_org` skips it; `require_app_member` fabricates a
    # virtual one), so a listing built from literal rows alone is empty for
    # exactly the identities `_authorize_approval` lets act on every approval in
    # the app. The two must agree, or the queue and the detail route disagree
    # about the same row.
    membership_result = await db.execute(
        select(AppMembership.app_id).where(AppMembership.user_id == current_user.id)
    )
    app_ids = [row[0] for row in membership_result.all()]

    perm = PermissionService(db)
    every_app = await perm.is_super_admin(current_user.id)
    if not every_app:
        org_admin_apps = await db.execute(
            select(App.id)
            .join(OrgMembership, OrgMembership.org_id == App.org_id)
            .where(
                OrgMembership.user_id == current_user.id,
                OrgMembership.role.in_(("owner", "admin")),
            )
        )
        app_ids = list({*app_ids, *(row[0] for row in org_admin_apps.all())})

    # A super admin is an implicit admin of every app, so the membership filter
    # reduces to "belongs to some app" — approvals with no app at all stay
    # approver-only, which is what the detail route enforces.
    in_scope = (
        WorkflowApproval.app_id.isnot(None) if every_app
        else WorkflowApproval.app_id.in_(app_ids)
    )
    stmt = (
        select(WorkflowApproval)
        .where(
            WorkflowApproval.status == status,
            or_(WorkflowApproval.approver_user_id == current_user.id, in_scope),
        )
        .order_by(WorkflowApproval.created_at.desc())
    )
    # This is the one approval listing with no app in its scope: a user belongs
    # to apps in more than one org, and can be a named approver in an org they
    # are not a member of at all, so the rows are spread across shards. Every
    # shard is asked and the results are merged — the per-shard ORDER BY only
    # sorts within one answer, so the sort below is what actually orders the
    # list. Bounded work: the fan-out is over shards, not orgs.
    #
    # Each row is checked against the shard its org is CURRENTLY routed to. For
    # the length of a move's soak two shards answer for the same org — the
    # target and the source copy Phase 4 leaves in place for rollback — and
    # without the filter the user sees every pending approval twice.
    from app.db.routing import data_dbs_all, owns_workflow

    approvals: list[WorkflowApproval] = []
    for data in await data_dbs_all(db):
        for approval in (await data.execute(stmt)).scalars().all():
            if await owns_workflow(db, data, approval.workflow_id):
                approvals.append(approval)
    approvals.sort(key=lambda a: a.created_at, reverse=True)
    return [WorkflowApprovalResponse.from_orm(a) for a in approvals]


@router.get(
    "/workflow-approvals/{approval_id}",
    response_model=WorkflowApprovalResponse,
    tags=["approvals"],
)
async def get_approval(
    approval_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> WorkflowApprovalResponse:
    approval = await _authorize_approval(approval_id, db, current_user)
    return WorkflowApprovalResponse.from_orm(approval)


@router.post(
    "/workflow-approvals/{approval_id}/approve",
    tags=["approvals"],
)
async def approve(
    approval_id: str,
    data: DecisionRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> dict:
    """Approve a pending workflow approval and resume execution."""
    await _authorize_approval(approval_id, db, current_user)
    result = await resume_after_approval(
        db,
        approval_id=approval_id,
        decision="approved",
        decided_by=current_user.id,
        decision_note=data.note,
    )
    return result


@router.post(
    "/workflow-approvals/{approval_id}/reject",
    tags=["approvals"],
)
async def reject(
    approval_id: str,
    data: DecisionRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> dict:
    """Reject a pending workflow approval and resume execution."""
    await _authorize_approval(approval_id, db, current_user)
    result = await resume_after_approval(
        db,
        approval_id=approval_id,
        decision="rejected",
        decided_by=current_user.id,
        decision_note=data.note,
    )
    return result
