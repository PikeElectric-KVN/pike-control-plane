import base64
import json
from typing import Annotated
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db, is_super_admin
from app.core.config import settings
from app.core.errors import ForbiddenError, PikeException
from app.core.strings import escape_like
from app.models.user import User
from app.schemas.user import LoginRequest, TokenResponse, UserCreate, UserResponse
from app.services.auth_service import AuthService

router = APIRouter()


@router.post("/auth/register", response_model=UserResponse, status_code=201, tags=["auth"])
async def register(
    data: UserCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> UserResponse:
    service = AuthService(db)
    user = await service.register_user(data)
    return UserResponse.model_validate(user)


@router.post("/auth/login", response_model=TokenResponse, tags=["auth"])
async def login(
    data: LoginRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> TokenResponse:
    service = AuthService(db)
    return await service.login_user(data.email, data.password)


@router.get("/users/me", response_model=UserResponse, tags=["users"])
async def get_me(
    current_user: Annotated[User, Depends(get_current_user)],
) -> UserResponse:
    return UserResponse.model_validate(current_user).model_copy(update={"is_super_admin": is_super_admin(current_user)})


@router.get("/auth/microsoft/login", tags=["auth"])
async def microsoft_login(from_url: str = "/home") -> RedirectResponse:
    """Redirect the browser to Microsoft's OAuth2 authorization page."""
    if not settings.MICROSOFT_CLIENT_ID:
        raise PikeException(code="SSO_NOT_CONFIGURED", message="Microsoft SSO is not configured", status_code=503)

    redirect_uri = f"{settings.BACKEND_URL}/api/v1/auth/microsoft/callback"
    state = base64.urlsafe_b64encode(json.dumps({"from": from_url}).encode()).decode()

    params = {
        "client_id": settings.MICROSOFT_CLIENT_ID,
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "scope": "openid profile email User.Read",
        "state": state,
        "response_mode": "query",
    }
    auth_url = f"https://login.microsoftonline.com/{settings.MICROSOFT_TENANT_ID}/oauth2/v2.0/authorize?{urlencode(params)}"
    return RedirectResponse(url=auth_url)


@router.get("/auth/microsoft/callback", tags=["auth"])
async def microsoft_callback(
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    """Handle the OAuth2 callback from Microsoft, issue a Pike JWT, redirect to frontend."""
    frontend_error_url = f"{settings.FRONTEND_URL}/login?sso_error=1"

    if error or not code:
        return RedirectResponse(url=frontend_error_url)

    # Decode state to recover the original `from` URL
    from_url = "/home"
    if state:
        try:
            payload = json.loads(base64.urlsafe_b64decode(state + "=="))
            from_url = payload.get("from", "/home")
        except Exception:
            pass

    redirect_uri = f"{settings.BACKEND_URL}/api/v1/auth/microsoft/callback"

    # Exchange authorization code for access token
    async with httpx.AsyncClient() as client:
        token_resp = await client.post(
            f"https://login.microsoftonline.com/{settings.MICROSOFT_TENANT_ID}/oauth2/v2.0/token",
            data={
                "client_id": settings.MICROSOFT_CLIENT_ID,
                "client_secret": settings.MICROSOFT_CLIENT_SECRET,
                "code": code,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
        )
        if token_resp.status_code != 200:
            return RedirectResponse(url=frontend_error_url)

        ms_token = token_resp.json().get("access_token")
        if not ms_token:
            return RedirectResponse(url=frontend_error_url)

        # Fetch user profile from Microsoft Graph
        graph_resp = await client.get(
            "https://graph.microsoft.com/v1.0/me",
            headers={"Authorization": f"Bearer {ms_token}"},
        )
        if graph_resp.status_code != 200:
            return RedirectResponse(url=frontend_error_url)

        profile = graph_resp.json()

    email = profile.get("mail") or profile.get("userPrincipalName", "")
    full_name = profile.get("displayName") or profile.get("givenName", "") or email.split("@")[0]

    if not email:
        return RedirectResponse(url=frontend_error_url)

    service = AuthService(db)
    try:
        token_response = await service.sso_login_or_register(
            email=email.lower(),
            full_name=full_name,
        )
    except Exception:
        return RedirectResponse(url=frontend_error_url)

    # Redirect to frontend callback page with JWT
    frontend_callback = (
        f"{settings.FRONTEND_URL}/auth/callback"
        f"?token={token_response.access_token}"
        f"&from={base64.urlsafe_b64encode(from_url.encode()).decode()}"
    )
    return RedirectResponse(url=frontend_callback)


@router.get("/admin/users", response_model=list[UserResponse], tags=["admin"])
async def list_all_users(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> list[UserResponse]:
    """List all users. Superadmin only."""
    if not is_super_admin(current_user):
        raise ForbiddenError("Superadmin access required")
    results = await db.execute(select(User).order_by(User.created_at))
    return [UserResponse.model_validate(u) for u in results.scalars().all()]


@router.delete("/admin/users/{user_id}", status_code=204, tags=["admin"])
async def delete_user(
    user_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> None:
    """Permanently delete a user. Superadmin only."""
    if not is_super_admin(current_user):
        raise ForbiddenError("Superadmin access required")
    if user_id == current_user.id:
        raise HTTPException(status_code=400, detail="Cannot delete your own account")
    user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    # notifications/attachments/record_comments reference this user from the
    # shards, where the users table is not visible — their CASCADE and SET NULL
    # no longer exist. Fans out over every shard, since a user belongs to no
    # single org. Runs after the commit below.
    from app.services.data_plane_sweeper import DataPlaneSweeper
    await DataPlaneSweeper(db).schedule_user(user_id)

    await db.delete(user)
    await db.commit()


class SuperAdminEntry(BaseModel):
    id: str
    email: str
    full_name: str
    from_env: bool


class AddSuperAdminRequest(BaseModel):
    user_id: str


@router.get("/admin/superadmins", response_model=list[SuperAdminEntry], tags=["admin"])
async def list_superadmins(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> list[SuperAdminEntry]:
    """List all super admins (DB-flagged + env-listed). Superadmin only."""
    if not is_super_admin(current_user):
        raise ForbiddenError("Superadmin access required")
    env_emails = settings.super_admin_email_set
    results = await db.execute(select(User).order_by(User.full_name))
    users = results.scalars().all()
    entries = []
    seen_ids: set[str] = set()
    for u in users:
        in_env = u.email.lower() in env_emails
        if u.is_super_admin or in_env:
            entries.append(SuperAdminEntry(id=u.id, email=u.email, full_name=u.full_name, from_env=in_env))
            seen_ids.add(u.id)
    return entries


@router.post("/admin/superadmins", response_model=SuperAdminEntry, status_code=201, tags=["admin"])
async def add_superadmin(
    data: AddSuperAdminRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> SuperAdminEntry:
    """Grant super admin to a user. Superadmin only."""
    if not is_super_admin(current_user):
        raise ForbiddenError("Superadmin access required")
    user = (await db.execute(select(User).where(User.id == data.user_id))).scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    user.is_super_admin = True
    await db.commit()
    in_env = user.email.lower() in settings.super_admin_email_set
    return SuperAdminEntry(id=user.id, email=user.email, full_name=user.full_name, from_env=in_env)


@router.delete("/admin/superadmins/{user_id}", status_code=204, tags=["admin"])
async def remove_superadmin(
    user_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> None:
    """Revoke super admin from a user. Superadmin only."""
    if not is_super_admin(current_user):
        raise ForbiddenError("Superadmin access required")
    if user_id == current_user.id:
        raise HTTPException(status_code=400, detail="Cannot remove super admin from your own account")
    user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    user.is_super_admin = False
    await db.commit()


@router.get("/users/search", response_model=list[UserResponse], tags=["users"])
async def search_users(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    q: str = Query(..., min_length=1),
) -> list[UserResponse]:
    """Search users by email or name.

    Super admins search everyone (the /admin picker). Everyone else only sees
    users they already share an org or app with, plus an exact-email match —
    enough for the org-settings direct-add flow without letting any account
    enumerate the whole user table across tenants.
    """
    from sqlalchemy import func, or_

    pattern = f"%{escape_like(q)}%"
    stmt = select(User).where(
        or_(User.email.ilike(pattern, escape="\\"), User.full_name.ilike(pattern, escape="\\"))
    )
    if not is_super_admin(current_user):
        from app.models.app_membership import AppMembership
        from app.models.org import OrgMembership

        my_orgs = select(OrgMembership.org_id).where(OrgMembership.user_id == current_user.id)
        my_apps = select(AppMembership.app_id).where(AppMembership.user_id == current_user.id)
        stmt = stmt.where(
            or_(
                User.id.in_(select(OrgMembership.user_id).where(OrgMembership.org_id.in_(my_orgs))),
                User.id.in_(select(AppMembership.user_id).where(AppMembership.app_id.in_(my_apps))),
                func.lower(User.email) == q.strip().lower(),
            )
        )
    results = await db.execute(stmt.limit(10))
    return [UserResponse.model_validate(u) for u in results.scalars().all()]
