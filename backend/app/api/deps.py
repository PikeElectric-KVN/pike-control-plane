from collections.abc import AsyncGenerator
from typing import Annotated, NamedTuple

from fastapi import Depends, Header, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select as _select, text

from app.auth.jwt import verify_token
from app.core.config import settings
from app.core.errors import ForbiddenError, NotFoundError, UnauthorizedError
from app.db.routing import (
    close_data_sessions,
    commit_data_sessions,
    data_session_for_org,
    rollback_data_sessions,
)
from app.db.session import AsyncSessionLocal
from app.models.app_membership import AppMembership
from app.models.org import OrgMembership
from app.models.user import User
from app.models.app import App
from app.models.role import Role
from app.models.field import Field
from app.models.table import Table
from app.repositories.membership_repo import AppMembershipRepository
from app.repositories.org_repo import OrgMembershipRepository
from app.repositories.user_repo import UserRepository

http_bearer = HTTPBearer(auto_error=False)


def is_super_admin(user: User) -> bool:
    """True if the user has the DB-level super admin flag OR their email is in SUPER_ADMIN_EMAILS."""
    allowed = settings.super_admin_email_set
    return user.is_super_admin or (bool(allowed) and user.email.lower() in allowed)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        try:
            yield session
            # See app/db/session.py:get_db for why the data plane commits
            # first and the sweeps run last.
            await commit_data_sessions(session)
            await session.commit()
            from app.services.data_plane_sweeper import run_pending_sweeps
            await run_pending_sweeps(session)
        except Exception:
            await rollback_data_sessions(session)
            await session.rollback()
            raise
        finally:
            await close_data_sessions(session)
            await session.close()


async def org_id_from_path(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> str:
    """Resolve the org that owns the entity this request addresses.

    Routes identify a tenant by whichever of `org_id` / `app_id` / `table_id`
    is in their path, so this checks them in that order — most direct first,
    so the common case costs no extra query. `apps.org_id` and `tables.org_id`
    both exist, which is what makes the two indirect cases single lookups.
    """
    params = request.path_params
    org_id = params.get("org_id")
    if org_id:
        return str(org_id)

    for param, table in (("app_id", "apps"), ("table_id", "tables")):
        value = params.get(param)
        if not value:
            continue
        row = (await db.execute(
            text(f"SELECT org_id FROM {table} WHERE id = :id"), {"id": str(value)}
        )).first()
        if row is None or row[0] is None:
            raise NotFoundError(f"{table[:-1].capitalize()} {value} not found")
        return str(row[0])

    raise RuntimeError(
        "get_data_db was used on a route with no org_id, app_id or table_id path "
        "parameter — it cannot tell which shard to open. Resolve the org in the "
        "handler and use app.db.routing.data_session_for_org instead."
    )


async def get_data_db(
    db: Annotated[AsyncSession, Depends(get_db)],
    org_id: Annotated[str, Depends(org_id_from_path)],
) -> AsyncGenerator[AsyncSession, None]:
    """A session on the shard holding this request's org data.

    This is a *second*, independent transaction alongside the control session
    from `get_db`; the two do not commit together. A handler that writes to
    both must order them deliberately — see `data_session_for_org` for the
    rule and why it fails the way it does.
    """
    async with data_session_for_org(db, org_id) as session:
        yield session


async def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(http_bearer)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> User:
    if not credentials:
        raise UnauthorizedError("Missing Authorization header")

    payload = verify_token(credentials.credentials)
    user_id = payload.get("sub")
    if not user_id:
        raise UnauthorizedError("Invalid token payload")

    user_repo = UserRepository(db)
    user = await user_repo.get_by_id(user_id)
    if not user:
        raise UnauthorizedError("User not found")

    if not user.is_active:
        raise UnauthorizedError("User account is inactive")

    return user


async def require_org_member(
    org_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> OrgMembership:
    from sqlalchemy import select as _select
    # Super admins have implicit admin access to every org.
    if is_super_admin(current_user):
        virtual = OrgMembership()
        virtual.id = "virtual"
        virtual.org_id = org_id
        virtual.user_id = current_user.id
        virtual.role = "admin"
        return virtual
    membership_repo = OrgMembershipRepository(db)
    membership = await membership_repo.get_by_org_and_user(org_id, current_user.id)
    if membership:
        return membership
    # Allow app-only members (invited to an app in this org but not direct org members)
    from app.models.app import App
    result = await db.execute(
        _select(AppMembership)
        .join(App, App.id == AppMembership.app_id)
        .where(AppMembership.user_id == current_user.id, App.org_id == org_id)
    )
    if result.scalar_one_or_none():
        # Return a virtual org membership with "member" role so app-only users
        # can access read-only org endpoints (list apps, get org info).
        virtual = OrgMembership()
        virtual.id = "virtual"
        virtual.org_id = org_id
        virtual.user_id = current_user.id
        virtual.role = "member"
        return virtual
    raise ForbiddenError(f"User is not a member of org {org_id}")


async def require_app_member(
    app_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> AppMembership:
    membership_repo = AppMembershipRepository(db)
    membership = await membership_repo.get_by_app_and_user(app_id, current_user.id)
    if membership:
        return membership
    # Super admins have implicit Admin access to every app — to every app that
    # EXISTS. Without this lookup the branch fabricated a membership for any id
    # in the path, so a super admin cleared the gate for an app that was never
    # created; routes that write before they read then reached the INSERT and
    # tripped a foreign key, i.e. a 500 where the org-admin branch below (which
    # has always loaded the app) gives a clean refusal.
    if is_super_admin(current_user):
        if not (await db.execute(_select(App).where(App.id == app_id))).scalar_one_or_none():
            raise NotFoundError(f"App {app_id} not found")
        admin_role = (
            await db.execute(_select(Role).where(Role.app_id == app_id, Role.name == "Admin"))
        ).scalar_one_or_none()
        virtual = AppMembership()
        virtual.id = "virtual"
        virtual.app_id = app_id
        virtual.user_id = current_user.id
        virtual.role_id = admin_role.id if admin_role else None
        # Mapped column with no value on a transient object reads back as None,
        # which fails bool validation downstream (AppPermissionsResponse). Set it
        # explicitly so the virtual row is a complete, valid membership.
        virtual.portal_only = False
        return virtual
    # Org admins/owners have implicit access to all apps in their org.
    app_row = (await db.execute(_select(App).where(App.id == app_id))).scalar_one_or_none()
    if app_row:
        org_membership_repo = OrgMembershipRepository(db)
        org_membership = await org_membership_repo.get_by_org_and_user(app_row.org_id, current_user.id)
        if org_membership and org_membership.role in ("owner", "admin"):
            # Org admins/owners get implicit Admin access to all apps.
            admin_role = (
                await db.execute(_select(Role).where(Role.app_id == app_id, Role.name == "Admin"))
            ).scalar_one_or_none()
            virtual = AppMembership()
            virtual.id = "virtual"
            virtual.app_id = app_id
            virtual.user_id = current_user.id
            virtual.role_id = admin_role.id if admin_role else None
            virtual.portal_only = False
            return virtual
    raise ForbiddenError(f"User is not a member of app {app_id}")


class ActingApp(NamedTuple):
    """Which app a table request is being made *as*.

    A `/tables/{table_id}/...` route carries no app in its path, but RBAC is
    per-app: a user's roles, field hide/readonly rules and row security all live
    on an app. So every such request has to be attributed to one, and `acting`
    is that app — the one whose roles are applied.

    Tables themselves belong to the ORG, not to an app (see `app.models.table`),
    so there is no second "owner" id here any more. `org_id` is the table's org
    and is the hard tenancy boundary: an org is a shard (`shard_for_org`), so
    `acting` is only ever an app inside it.
    """

    # None = acting as the ORG itself: the org has no app this user can act as,
    # and the user is the org's owner/admin or a super admin. Their admin
    # rights apply; app-level field rules and row filters don't (there is no
    # app). See `_org_scope_allowed`.
    acting: str | None
    org_id: str


async def _org_scope_allowed(db: AsyncSession, current_user: User, org_id: str) -> bool:
    """May this user work on the org's tables with no app to act as?

    Org owners/admins and super admins can — otherwise an org with no apps yet
    (a fresh environment, a data model promoted ahead of its apps) has tables
    nobody can see or design."""
    if is_super_admin(current_user):
        return True
    m = await OrgMembershipRepository(db).get_by_org_and_user(org_id, current_user.id)
    return bool(m and m.role in ("owner", "admin"))


async def _is_app_member(db: AsyncSession, current_user: User, app_id: str) -> bool:
    """Non-raising form of `require_app_member`, including its implicit-admin paths."""
    try:
        await require_app_member(app_id, current_user, db)
        return True
    except ForbiddenError:
        return False


async def _role_anchor_app(db: AsyncSession, current_user: User, org_id: str) -> str | None:
    """The app in `org_id` whose roles apply to this user, with no header to say.

    Tables have no owning app, so when a request does not name one there is
    nothing to fall back *to* except the user's own access: pick the app in the
    table's org where they actually hold a role, and run RBAC against that role.

    Deterministic by `(created_at, id)` because `acting` also selects the field
    hide/readonly sets, row-security filters and saved views — a user whose
    memberships span two apps in one org must not see those flip between
    requests. The browser names the app explicitly on every call
    (`X-Pike-App-Id`), so this only governs direct API callers.

    This grants nothing new: the header already lets a user act as any app in
    the org they are a member of, so every app reachable here was reachable
    before. Returns None when they hold no role in the org at all.
    """
    # Implicit admins have no membership row but do hold Admin on every app in
    # the org (see `require_app_member`), so for them any app is a valid anchor.
    if is_super_admin(current_user):
        return (await db.execute(
            _select(App.id).where(App.org_id == org_id)
            .order_by(App.created_at, App.id).limit(1)
        )).scalar_one_or_none()

    org_membership = await OrgMembershipRepository(db).get_by_org_and_user(org_id, current_user.id)
    if org_membership and org_membership.role in ("owner", "admin"):
        return (await db.execute(
            _select(App.id).where(App.org_id == org_id)
            .order_by(App.created_at, App.id).limit(1)
        )).scalar_one_or_none()

    return (await db.execute(
        _select(App.id)
        .join(AppMembership, AppMembership.app_id == App.id)
        .where(App.org_id == org_id, AppMembership.user_id == current_user.id)
        .order_by(App.created_at, App.id)
        .limit(1)
    )).scalar_one_or_none()


async def _resolve_acting_app(
    db: AsyncSession,
    current_user: User,
    org_id: str,
    hint: str | None,
) -> ActingApp:
    """Pick the app whose roles govern this table request.

    The browser supplies `hint` as `X-Pike-App-Id` (see the request interceptor
    in `frontend/src/api/client.ts`). It is honoured only when the named app is
    in the SAME ORG as the table and the user is a member of it, so the header
    selects among role sets the user already holds rather than granting anything
    new. Same org is the hard boundary: an org is a shard (see `shard_for_org`),
    so honouring another org's app would both leak across tenants and route the
    read to the wrong database.

    Anything else — no header, another org's app, an app the user has no
    membership in, a stale id from a closed tab — falls through to
    `_role_anchor_app`. Falling through rather than raising matters: a stale
    header must not lock a user out of a table they have a role for.
    """
    if hint:
        candidate_org = (await db.execute(
            _select(App.org_id).where(App.id == hint)
        )).scalar_one_or_none()
        if (
            candidate_org is not None
            and str(candidate_org) == org_id
            and await _is_app_member(db, current_user, hint)
        ):
            return ActingApp(acting=hint, org_id=org_id)

    anchor = await _role_anchor_app(db, current_user, org_id)
    if anchor is None:
        # No app to act as. The org's owners/admins (and super admins) still
        # act as the org; anyone else has no role set that could permit this.
        if await _org_scope_allowed(db, current_user, org_id):
            from app.services.permission_service import enter_org_scope
            enter_org_scope(org_id)
            return ActingApp(acting=None, org_id=org_id)
        raise ForbiddenError("You do not have access to this table")
    return ActingApp(acting=anchor, org_id=org_id)


async def acting_app_for_table(
    table_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    x_pike_app_id: Annotated[str | None, Header(alias="X-Pike-App-Id")] = None,
) -> ActingApp:
    """Which app a `/tables/{table_id}/...` request acts as.

    The route carries no app in its path and the table itself names none, so the
    app is resolved from the caller: the header they sent, or failing that the
    app in the table's org where they hold a role.
    """
    org_id = (await db.execute(
        _select(Table.org_id).where(Table.id == table_id)
    )).scalar_one_or_none()
    if org_id is None:
        raise NotFoundError(f"Table {table_id} not found")
    return await _resolve_acting_app(db, current_user, str(org_id), x_pike_app_id)


async def acting_app_for_field(
    field_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    x_pike_app_id: Annotated[str | None, Header(alias="X-Pike-App-Id")] = None,
) -> ActingApp:
    """`acting_app_for_table`, for the `/fields/{field_id}` routes."""
    org_id = (await db.execute(
        _select(Table.org_id)
        .select_from(Field)
        .join(Table, Table.id == Field.table_id)
        .where(Field.id == field_id)
    )).scalar_one_or_none()
    if org_id is None:
        raise NotFoundError(f"Field {field_id} not found")
    return await _resolve_acting_app(db, current_user, str(org_id), x_pike_app_id)


async def require_app_config_access(
    app_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    membership: Annotated[AppMembership, Depends(require_app_member)],
) -> AppMembership:
    """Gate builder/configuration + governance endpoints.

    A portal-only member can reach the published app and exercise their role
    inside it, but must not touch the builder side. Super admins and org
    owners/admins always retain full builder access regardless of the flag —
    they may have a real membership row (resolved before the virtual-admin
    elevation in require_app_member) that happens to carry portal_only, so we
    exempt implicit admins explicitly rather than relying on the row's shape.
    """
    await assert_app_config_access(db, current_user, app_id, membership)
    return membership


async def assert_app_config_access(
    db: AsyncSession, current_user: User, app_id: str,
    membership: AppMembership | None = None,
) -> None:
    """The portal-only rule, callable rather than injected.

    Routes keyed on a child resource — `PATCH`/`DELETE /relationships/{id}`,
    which take a relationship id rather than an app id — cannot depend on
    `require_app_config_access`, because it resolves `app_id` from the path.
    They were therefore the only configuration writes in the designer with no
    portal-only check at all, so a member holding the app's Admin *role* with
    `portal_only = True` was refused `POST /apps/{id}/relationships` but could
    freely retype and delete the very edges they could not create. Sharing one
    implementation is what keeps the two paths from drifting again.
    """
    if membership is None:
        membership = await AppMembershipRepository(db).get_by_app_and_user(app_id, current_user.id)
    if getattr(membership, "portal_only", False):
        from app.services.permission_service import PermissionService
        if not await PermissionService(db).has_implicit_admin(current_user.id, app_id):
            raise ForbiddenError("Portal-only members cannot access app configuration")


#: What the org-level Tables / DB Designer screens can do, and which app's role
#: grants it. `view` is a plain `table:view`; every other action is a builder
#: write, so it also needs config access (not portal-only) — exactly the gates
#: the app-level routes applied before these screens moved to the org.
ORG_TABLE_ACTIONS = ("view", "create", "edit", "delete", "export")


async def org_table_access(
    db: AsyncSession, current_user: User, org_id: str,
) -> dict[str, str | None]:
    """For each org-level table action, the app in `org_id` whose role grants it.

    Tables belong to the org, but roles live on apps. So the org screens keep
    the rights a user already had: an action is allowed at org level when ANY
    app in the org grants it, and is carried out as that app — which is what
    decides field publishing, audit attribution and the app a new relationship
    is stamped with. `None` means no app grants it.

    Deterministic by `(created_at, id)`, like `_role_anchor_app`, so the same
    user always acts as the same app.
    """
    found, _portal_only = await _org_table_access(db, current_user, org_id)
    return found


async def _org_table_access(
    db: AsyncSession, current_user: User, org_id: str,
) -> tuple[dict[str, str | None], set[str]]:
    """`org_table_access`, plus the actions a role WOULD grant but only in apps
    where the user is portal-only — so a refusal can say why."""
    from app.services.permission_service import PermissionService

    found: dict[str, str | None] = dict.fromkeys(ORG_TABLE_ACTIONS)
    portal_only: set[str] = set()
    perm = PermissionService(db)
    app_ids = (await db.execute(
        _select(App.id).where(App.org_id == org_id).order_by(App.created_at, App.id)
    )).scalars().all()
    for app_id in app_ids:
        if all(found.values()):
            break
        if not await _is_app_member(db, current_user, app_id):
            continue
        try:
            await assert_app_config_access(db, current_user, app_id)
            configurable = True
        except ForbiddenError:
            configurable = False
        for action in ORG_TABLE_ACTIONS:
            if found[action]:
                continue
            # Export is a read of the whole table set, gated like the app route
            # it replaces: config access plus view.
            check = "view" if action == "export" else action
            if not await perm.check_permission(current_user.id, app_id, "table", check):
                continue
            if action != "view" and not configurable:
                portal_only.add(action)
                continue
            found[action] = app_id
    # No app grants it — the org's owners/admins act as the org ("" = no app;
    # see ActingApp.acting).
    if not all(found.values()) and await _org_scope_allowed(db, current_user, org_id):
        for action in ORG_TABLE_ACTIONS:
            if found[action] is None:
                found[action] = ""
    return found, portal_only


async def require_org_table_app(
    db: AsyncSession, current_user: User, org_id: str, action: str,
) -> str | None:
    """The app to carry out an org-level table `action` as, or 403.

    None = acting as the org itself (no app grants it, and the caller is the
    org's owner/admin or a super admin) — same meaning as `ActingApp.acting`."""
    found, portal_only = await _org_table_access(db, current_user, org_id)
    app_id = found.get(action)
    if app_id == "":
        from app.services.permission_service import enter_org_scope
        enter_org_scope(org_id)
        return None
    if not app_id:
        if action in portal_only:
            # Same wording as `assert_app_config_access`: the role allows it,
            # the portal-only flag is what refuses it.
            raise ForbiddenError("Portal-only members cannot access app configuration")
        raise ForbiddenError(f"You do not have '{action}' permission on tables in this org")
    return app_id
