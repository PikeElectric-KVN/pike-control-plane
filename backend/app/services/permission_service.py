from contextvars import ContextVar
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.app import App
from app.models.app_membership import AppMembership
from app.models.field import Field
from app.models.role import FieldPermission, PermissionGrant, Role, RowSecurityFilter
from app.models.org import OrgMembership
from app.models.user import User
from app.core.config import settings

# ── Built-in role default permissions ─────────────────────────────────────────

RESOURCE_TYPES = ["table", "form", "report", "dashboard", "workflow", "kanban", "chart", "map", "schedule", "timesheet", "lookup", "agent", "tool", "rule", "data_grid", "knowledge_base", "section"]
RESOURCE_ACTIONS = ["view", "create", "edit", "delete", "run"]
DATA_RESOURCE = "record"
DATA_ACTIONS = ["view", "create", "edit", "delete"]
VIEW_RESOURCE = "view"        # SQL views
VIEW_ACTIONS = ["view", "create", "edit", "delete", "run"]
AI_RESOURCE = "ai"            # AI chat/query/build
AI_ACTIONS = ["run", "create"]  # run = query/chat, create = AI build
LOOKUP_RESOURCE = "lookup"    # Lookup definitions (reusable dropdown option sets)
LOOKUP_ACTIONS = ["view", "create", "edit", "delete"]

_BUILTIN_GRANTS: dict[str, list[dict]] = {
    "Viewer": [
        # Can view all resources
        *[{"resource_type": rt, "resource_id": None, "action": "view", "allowed": True} for rt in RESOURCE_TYPES],
        # Can view records
        {"resource_type": DATA_RESOURCE, "resource_id": None, "action": "view", "allowed": True},
        # Can view SQL views (read-only). No AI chat — Viewer is strictly read-only.
        {"resource_type": VIEW_RESOURCE, "resource_id": None, "action": "view", "allowed": True},
    ],
    "Contributor": [
        # Can view all resources and run them (submit forms, trigger workflows, etc.)
        # Lookups are schema elements — contributors can view but not manage them
        *[{"resource_type": rt, "resource_id": None, "action": act, "allowed": True}
          for rt in RESOURCE_TYPES for act in (["view"] if rt == LOOKUP_RESOURCE else ["view", "run"])],
        # Full CRUD on records
        *[{"resource_type": DATA_RESOURCE, "resource_id": None, "action": act, "allowed": True}
          for act in DATA_ACTIONS],
        # Can view and run SQL views; can use AI chat
        {"resource_type": VIEW_RESOURCE, "resource_id": None, "action": "view", "allowed": True},
        {"resource_type": VIEW_RESOURCE, "resource_id": None, "action": "run", "allowed": True},
        {"resource_type": AI_RESOURCE, "resource_id": None, "action": "run", "allowed": True},
    ],
    "Admin": [
        # Full access to all resources
        *[{"resource_type": rt, "resource_id": None, "action": act, "allowed": True}
          for rt in RESOURCE_TYPES for act in (LOOKUP_ACTIONS if rt == LOOKUP_RESOURCE else RESOURCE_ACTIONS)],
        # Full data access
        *[{"resource_type": DATA_RESOURCE, "resource_id": None, "action": act, "allowed": True}
          for act in DATA_ACTIONS],
        # Full access to SQL views and AI
        *[{"resource_type": VIEW_RESOURCE, "resource_id": None, "action": act, "allowed": True}
          for act in VIEW_ACTIONS],
        *[{"resource_type": AI_RESOURCE, "resource_id": None, "action": act, "allowed": True}
          for act in AI_ACTIONS],
    ],
}


# Key under which the request-scoped permission memo lives in `Session.info`.
# See PermissionService._memo for why the session (not the service instance) is
# the right scope.
_MEMO_KEY = "_perm_memo"


# The org a request is acting as when there is no app (see
# `deps._resolve_acting_app`). Set only by the resolver after it has checked
# the caller is that org's owner/admin or a super admin; `app_id=None` in this
# service means "that org", and means nothing when unset.
_org_scope: ContextVar[str | None] = ContextVar("permission_org_scope", default=None)


def enter_org_scope(org_id: str) -> None:
    _org_scope.set(org_id)


class PermissionService:
    def __init__(self, db: AsyncSession):
        self.db = db

    # ── Request-scoped memoization ────────────────────────────────────────────
    #
    # Resolving one record-list request re-enters the same handful of metadata
    # lookups ~20 times: check_permission, get_row_filter_expr and
    # build_hidden_columns each call has_implicit_admin (which calls
    # _is_super_admin + _get_org_role) and _get_membership_and_role from
    # scratch. Every repeat is a full parse+plan, because app/db/session.py has
    # to disable both statement caches and force plan_cache_mode=force_custom_plan
    # for DDL-at-runtime safety. Issuing fewer statements is the only lever.
    #
    # The cache lives on `db.info`, not on `self`, because PermissionService is
    # constructed fresh at ~195 call sites — an instance attribute would only
    # dedupe within a single route. `get_db` yields a brand-new AsyncSession per
    # request, so `db.info` *is* request scope, and every PermissionService bound
    # to that session shares one memo. No call site has to change.
    #
    # Invalidation is in app/db/session.py: an after_flush/after_soft_rollback
    # listener drops the memo as soon as any RBAC row is written.

    async def _memo(self, key: tuple, factory):
        """Return a cached value for `key`, computing it via `factory()` once.

        `key` MUST start with the user id for any user-scoped lookup — two users
        sharing a request-scoped session would otherwise read each other's
        permissions.
        """
        cache = self.db.info.setdefault(_MEMO_KEY, {})
        if key in cache:
            return cache[key]
        value = await factory()
        cache[key] = value
        return value

    @staticmethod
    def invalidate(db: AsyncSession) -> None:
        """Drop the request-scoped permission memo.

        The after_flush listener in app/db/session.py covers ORM writes. Call
        this explicitly after a Core/`text()` write to roles, memberships,
        grants, field permissions or row-security filters, which bypass the ORM
        unit of work and therefore never fire that event.
        """
        db.info.pop(_MEMO_KEY, None)

    async def is_super_admin(self, user_id: str) -> bool:
        """Public form of `_is_super_admin`, for callers outside this class.

        The flag cannot be read off `User.is_super_admin` alone — the
        `SUPER_ADMIN_EMAILS` env list is never synced into the column — so
        anything authorising a super admin has to come through here.
        """
        return await self._is_super_admin(user_id)

    async def _is_super_admin(self, user_id: str) -> bool:
        return await self._memo(
            ("super_admin", user_id),
            lambda: self._is_super_admin_uncached(user_id),
        )

    async def _is_super_admin_uncached(self, user_id: str) -> bool:
        # Super admin = DB flag OR email in the SUPER_ADMIN_EMAILS env list. The
        # env list is never synced into users.is_super_admin, so an env-listed
        # super admin has the column set to False; mirror the same OR check the
        # rest of the app uses (see routes/users.py `_is_super_admin`) — otherwise
        # implicit-admin resolution here disagrees with /users/me and the user is
        # treated as a plain app member.
        result = await self.db.execute(
            select(User.is_super_admin, User.email).where(User.id == user_id)
        )
        row = result.first()
        if row is None:
            return False
        is_flagged, email = row
        if is_flagged:
            return True
        allowed = settings.super_admin_email_set
        return bool(allowed) and (email or "").lower() in allowed

    async def _is_app_creator(self, user_id: str, app_id: str) -> bool:
        """Return True if user created this app (fallback Admin for pre-seeded apps)."""
        return await self._memo(
            ("app_creator", user_id, app_id),
            lambda: self._is_app_creator_uncached(user_id, app_id),
        )

    async def _is_app_creator_uncached(self, user_id: str, app_id: str) -> bool:
        result = await self.db.execute(
            select(App.created_by).where(App.id == app_id)
        )
        row = result.scalar_one_or_none()
        return row == user_id

    async def _get_org_role(self, user_id: str, app_id: str) -> str | None:
        """Return the user's org role for the org this app belongs to, or None."""
        return await self._memo(
            ("org_role", user_id, app_id),
            lambda: self._get_org_role_uncached(user_id, app_id),
        )

    async def _get_org_role_uncached(self, user_id: str, app_id: str) -> str | None:
        app_result = await self.db.execute(select(App.org_id).where(App.id == app_id))
        org_id = app_result.scalar_one_or_none()
        if not org_id:
            return None
        membership_result = await self.db.execute(
            select(OrgMembership).where(
                OrgMembership.org_id == org_id,
                OrgMembership.user_id == user_id,
            )
        )
        membership = membership_result.scalar_one_or_none()
        return membership.role if membership else None

    async def _is_org_admin(self, user_id: str, app_id: str) -> bool:
        """Return True if the user is an org owner/admin for the org this app belongs to."""
        return (await self._get_org_role(user_id, app_id)) in ("owner", "admin")

    async def has_implicit_admin(self, user_id: str, app_id: str | None) -> bool:
        """Super admins and org owners/admins always have full builder access,
        regardless of any app membership flags (e.g. portal_only).

        `app_id=None` is the ORG scope: a table request in an org with no app
        to act as (see `deps._resolve_acting_app`). The resolver only issues it
        to the table org's owners/admins and super admins, and records that org
        with `enter_org_scope`; this re-checks the caller against THAT org, so a
        stray `None` from any other path grants nothing."""
        if app_id is None:
            return await self._is_org_scope_admin(user_id)
        return await self._is_super_admin(user_id) or await self._is_org_admin(user_id, app_id)

    async def _is_org_scope_admin(self, user_id: str) -> bool:
        org_id = _org_scope.get()
        if not org_id:
            return False  # nothing resolved an org scope for this request
        if await self._is_super_admin(user_id):
            return True
        from app.models.org import OrgMembership
        return (await self.db.execute(
            select(OrgMembership.id).where(
                OrgMembership.user_id == user_id,
                OrgMembership.org_id == org_id,
                OrgMembership.role.in_(("owner", "admin")),
            ).limit(1)
        )).first() is not None

    async def _get_membership_and_role(
        self, user_id: str, app_id: str
    ) -> tuple[AppMembership | None, Role | None]:
        return await self._memo(
            ("membership_role", user_id, app_id),
            lambda: self._get_membership_and_role_uncached(user_id, app_id),
        )

    async def _get_membership_and_role_uncached(
        self, user_id: str, app_id: str
    ) -> tuple[AppMembership | None, Role | None]:
        membership_result = await self.db.execute(
            select(AppMembership).where(
                AppMembership.user_id == user_id,
                AppMembership.app_id == app_id,
            )
        )
        membership = membership_result.scalar_one_or_none()
        if not membership:
            return None, None

        role_result = await self.db.execute(
            select(Role).where(Role.id == membership.role_id)
        )
        role = role_result.scalar_one_or_none()
        return membership, role

    async def get_effective_permissions(self, user_id: str, app_id: str) -> dict:
        return await self._memo(
            ("effective_perms", user_id, app_id),
            lambda: self._get_effective_permissions_uncached(user_id, app_id),
        )

    async def _get_effective_permissions_uncached(self, user_id: str, app_id: str) -> dict:
        if await self._is_super_admin(user_id):
            return {
                "role_id": "_super_admin",
                "role_name": "Admin",
                "is_builtin": True,
                "grants": _BUILTIN_GRANTS["Admin"],
            }
        membership, role = await self._get_membership_and_role(user_id, app_id)

        if not membership or not role:
            if await self._is_app_creator(user_id, app_id):
                return {
                    "role_id": "_creator",
                    "role_name": "Admin",
                    "is_builtin": True,
                    "grants": _BUILTIN_GRANTS["Admin"],
                }
            org_role = await self._get_org_role(user_id, app_id)
            if org_role in ("owner", "admin"):
                return {
                    "role_id": "_org_admin",
                    "role_name": "Admin",
                    "is_builtin": True,
                    "grants": _BUILTIN_GRANTS["Admin"],
                }
            if org_role == "member":
                return {
                    "role_id": "_org_member",
                    "role_name": "Viewer",
                    "is_builtin": True,
                    "grants": _BUILTIN_GRANTS["Viewer"],
                }
            return {"role_id": None, "role_name": None, "is_builtin": False, "grants": []}

        if role.is_builtin:
            grants = _BUILTIN_GRANTS.get(role.name, [])
        else:
            grants_result = await self.db.execute(
                select(PermissionGrant).where(PermissionGrant.role_id == membership.role_id)
            )
            grants = [
                {
                    "resource_type": g.resource_type,
                    "resource_id": g.resource_id,
                    "action": g.action,
                    "allowed": g.allowed,
                }
                for g in grants_result.scalars().all()
            ]

        return {
            "role_id": membership.role_id,
            "role_name": role.name,
            "is_builtin": role.is_builtin,
            "grants": grants,
        }

    async def is_app_admin(self, user_id: str, app_id: str) -> bool:
        """Return True if the user has Admin-level access to this app."""
        # Super admins and org owners/admins are implicit Admins of every app in
        # their org — full builder access regardless of any real AppMembership
        # row they happen to hold (e.g. a Viewer/portal-only row).
        if await self.has_implicit_admin(user_id, app_id):
            return True
        permissions = await self.get_effective_permissions(user_id, app_id)
        if not permissions["role_id"]:
            return await self._is_app_creator(user_id, app_id)
        # Built-in Admin role
        if permissions.get("is_builtin") and permissions.get("role_name") == "Admin":
            return True
        # Custom role: must have create+edit+delete on table (full resource management)
        grants = permissions.get("grants", [])
        admin_actions = {"create", "edit", "delete", "run"}
        table_grants = {g["action"] for g in grants if g["resource_type"] == "table" and g.get("allowed")}
        return admin_actions.issubset(table_grants)

    async def check_permission(
        self,
        user_id: str,
        app_id: str,
        resource_type: str,
        action: str,
        resource_id: str | None = None,
    ) -> bool:
        # Implicit admins (super admin / org owner-admin) have full access even
        # when they hold a real non-Admin membership row in this app.
        if await self.has_implicit_admin(user_id, app_id):
            return True
        permissions = await self.get_effective_permissions(user_id, app_id)

        if not permissions["role_id"]:
            return await self._is_app_creator(user_id, app_id)

        # Admin built-in always has full access
        if permissions.get("is_builtin") and permissions.get("role_name") == "Admin":
            return True

        # Specific resource_id match takes precedence over wildcard (None)
        specific_result: bool | None = None
        wildcard_result: bool | None = None

        for grant in permissions["grants"]:
            if grant["resource_type"] != resource_type or grant["action"] != action:
                continue
            if grant.get("resource_id") and grant["resource_id"] == resource_id:
                specific_result = grant["allowed"]
            elif not grant.get("resource_id"):
                wildcard_result = grant["allowed"]

        if specific_result is not None:
            return specific_result
        if wildcard_result is not None:
            return wildcard_result

        # run implies view: a user who can execute a workflow can also see it.
        if action == "view" and resource_type == "workflow":
            return await self.check_permission(user_id, app_id, "workflow", "run", resource_id)

        return False

    async def get_field_restrictions(
        self, user_id: str, app_id: str | None, table_id: str
    ) -> list[dict]:
        if app_id is None:
            return []  # org scope: field restrictions live on app roles
        # Memoized mainly for build_hidden_columns / build_readonly_columns,
        # which are routinely called back-to-back on the same table and each
        # recompute this from scratch.
        return await self._memo(
            ("field_restrictions", user_id, app_id, table_id),
            lambda: self._get_field_restrictions_uncached(user_id, app_id, table_id),
        )

    async def _get_field_restrictions_uncached(
        self, user_id: str, app_id: str, table_id: str
    ) -> list[dict]:
        if await self.has_implicit_admin(user_id, app_id):
            return []
        membership, role = await self._get_membership_and_role(user_id, app_id)
        if not membership or not role:
            return []

        if role.is_builtin and role.name == "Admin":
            return []

        fields_result = await self.db.execute(
            text("SELECT id FROM fields WHERE table_id = :table_id"),
            {"table_id": table_id},
        )
        field_ids = [row[0] for row in fields_result.fetchall()]
        if not field_ids:
            return []

        fp_result = await self.db.execute(
            select(FieldPermission).where(
                FieldPermission.role_id == membership.role_id,
                FieldPermission.field_id.in_(field_ids),
            )
        )
        fps = fp_result.scalars().all()

        return [
            {"field_id": fp.field_id, "is_hidden": fp.is_hidden, "is_readonly": fp.is_readonly}
            for fp in fps
        ]

    async def get_row_filter_expr(
        self, user_id: str, app_id: str, table_id: str
    ) -> dict | None:
        if await self.has_implicit_admin(user_id, app_id):
            return None
        membership, role = await self._get_membership_and_role(user_id, app_id)
        if not membership or not role:
            return None

        if role.is_builtin and role.name == "Admin":
            return None

        rsf_result = await self.db.execute(
            select(RowSecurityFilter).where(
                RowSecurityFilter.role_id == membership.role_id,
                RowSecurityFilter.table_id == table_id,
            )
        )
        rsf = rsf_result.scalar_one_or_none()
        return rsf.filter_expr if rsf else None

    async def build_rls_where(
        self, user_id: str, app_id: str, table_id: str, key_prefix: str = "rls",
    ) -> tuple[str, dict] | None:
        """Return (sql_fragment, params) for the caller's row-security filter, or None.

        Resolves what the stored filter only names: the caller's email for
        `{{current_user_email}}`, and the physical tables `in_related` conditions
        point at. Related tables must sit in the filtered table's org — a filter
        can't be made to read another tenant's rows by naming its table id.
        """
        from app.api.routes.records import _build_rls_where
        from app.models.table import Table

        expr = await self.get_row_filter_expr(user_id, app_id, table_id)
        if not expr:
            return None

        conditions = (expr.get("conditions") or []) if isinstance(expr, dict) else []
        related_ids = {
            str(c["value"].get("table_id"))
            for c in conditions
            if isinstance(c, dict) and c.get("op") == "in_related"
            and isinstance(c.get("value"), dict) and c["value"].get("table_id")
        }
        related_tables: dict[str, str] = {}
        if related_ids:
            org_id = select(Table.org_id).where(Table.id == table_id).scalar_subquery()
            rows = await self.db.execute(
                select(Table.id, Table.physical_table_name).where(
                    Table.id.in_(related_ids), Table.org_id == org_id,
                )
            )
            related_tables = {r[0]: r[1] for r in rows.all()}

        user_email = (await self.db.execute(
            select(User.email).where(User.id == user_id)
        )).scalar_one_or_none()
        # `key_prefix` keeps bind names unique when one statement filters
        # several tables (AI chat SQL).
        return _build_rls_where(expr, user_id, user_email, related_tables, key_prefix)

    async def build_hidden_columns(
        self, user_id: str, app_id: str, table_id: str
    ) -> set[str]:
        restrictions = await self.get_field_restrictions(user_id, app_id, table_id)
        hidden_field_ids = list({r["field_id"] for r in restrictions if r["is_hidden"]})
        if not hidden_field_ids:
            return set()

        result = await self.db.execute(
            select(Field.name).where(Field.id.in_(hidden_field_ids))
        )
        return set(result.scalars().all())

    async def build_readonly_columns(
        self, user_id: str, app_id: str, table_id: str
    ) -> set[str]:
        restrictions = await self.get_field_restrictions(user_id, app_id, table_id)
        readonly_field_ids = list({r["field_id"] for r in restrictions if r["is_readonly"]})
        if not readonly_field_ids:
            return set()

        result = await self.db.execute(
            select(Field.name).where(Field.id.in_(readonly_field_ids))
        )
        return set(result.scalars().all())

    async def build_hidden_columns_all_tables(
        self, user_id: str, app_id: str
    ) -> set[str]:
        """Every field NAME hidden for this user's role across ALL tables.

        Used to mask SQL-view-based reports, whose arbitrary SELECT columns have
        no field-id mapping — we can only match by name. This errs toward
        over-masking (a view column coincidentally sharing a hidden field's name
        is masked too), which is the safe direction for field security."""
        if await self.has_implicit_admin(user_id, app_id):
            return set()
        membership, role = await self._get_membership_and_role(user_id, app_id)
        if not membership or not role:
            return set()
        if role.is_builtin and role.name == "Admin":
            return set()

        fp_result = await self.db.execute(
            select(FieldPermission.field_id).where(
                FieldPermission.role_id == membership.role_id,
                FieldPermission.is_hidden.is_(True),
            )
        )
        hidden_field_ids = [row[0] for row in fp_result.all()]
        if not hidden_field_ids:
            return set()

        result = await self.db.execute(
            select(Field.name).where(Field.id.in_(hidden_field_ids))
        )
        return set(result.scalars().all())

    # Sentinel shown in place of a hidden field's value. The real value never
    # leaves the server; a populated hidden cell becomes this mask so the
    # frontend can render ***** (and distinguish populated from empty) without
    # exposing the underlying data.
    MASKED_VALUE = "*****"

    @staticmethod
    def apply_column_filter(records: list[dict], hidden_columns: set[str]) -> list[dict]:
        if not hidden_columns:
            return records
        return [{k: v for k, v in rec.items() if k not in hidden_columns} for rec in records]

    @staticmethod
    def mask_hidden_columns(records: list[dict], hidden_columns: set[str]) -> list[dict]:
        """Replace populated hidden-field values with a mask instead of dropping
        the key. The column still renders (as *****) but the value is never sent
        to the client. Empty values (None / "") are left as-is so the frontend
        can show an empty cell rather than a misleading mask."""
        if not hidden_columns:
            return records
        out: list[dict] = []
        for rec in records:
            masked = dict(rec)
            for col in hidden_columns:
                if col in masked and masked[col] not in (None, ""):
                    masked[col] = PermissionService.MASKED_VALUE
            out.append(masked)
        return out

    @staticmethod
    def strip_readonly_from_input(data: dict, readonly_columns: set[str]) -> dict:
        if not readonly_columns:
            return data
        return {k: v for k, v in data.items() if k not in readonly_columns}
