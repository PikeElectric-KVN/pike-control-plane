"""Promotion requests — the SOURCE side of an environment-to-environment move.

An org admin asks for an app (with the data model it binds to) or the org's
data model alone to go to the next environment. Both bundles are built and
FROZEN here at request time, so the approver in the target reviews exactly
what will land, whatever happens in this environment afterwards.

The target environment holds a peer key (`peer_link_service`) and pulls:
lists the requests addressed to it, downloads the frozen bundles, claims one,
and reports the outcome back. Nothing here ever calls out.
"""
from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any

import structlog
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.emitter import emit_event
from app.audit.events import EventCategory, EventType
from app.core.config import settings
from app.core.errors import ForbiddenError, NotFoundError, PikeException, ValidationError
from app.models.app import App
from app.models.app_version import AppVersion
from app.models.org import Org, OrgMembership
from app.models.promotion import (
    FINAL_STATUSES, OPEN_STATUSES, PeerLink, PromotionBundle, PromotionRequest,
)
from app.models.table import Table
from app.models.user import User
from app.services.peer_link_service import PeerLinkService, same_env
from app.services.platform_settings import publish_via_promotion_only

logger = structlog.get_logger()

KIND_APP = "app"
KIND_MODEL = "data_model"


def _conflict(code: str, message: str) -> PikeException:
    return PikeException(code=code, message=message, status_code=409)


def _quoted(physical: str) -> str:
    return ".".join('"' + p.replace('"', '""') + '"' for p in physical.split("."))


def _subject(kind: str, org_id: str, app_id: str | None) -> str:
    return app_id if kind == KIND_APP and app_id else f"model:{org_id}"


def request_dict(req: PromotionRequest) -> dict[str, Any]:
    """The request as the requester (and the peer) sees it."""
    return {
        "id": req.id,
        "kind": req.kind,
        "org_id": req.org_id,
        "org_slug": req.org_slug,
        "org_name": req.org_name,
        "app_id": req.app_id,
        "app_name": req.app_name,
        "lineage_id": req.lineage_id,
        "version_number": req.version_number,
        "model_version": req.model_version,
        "model_fingerprint": req.model_fingerprint,
        "target_env": req.target_env,
        "reference_tables": req.reference_tables or [],
        "note": req.note,
        "requester_email": req.requester_email,
        "status": req.status,
        "decided_by": req.decided_by,
        "decision_note": req.decision_note,
        "decided_at": req.decided_at.isoformat() if req.decided_at else None,
        "target_version": req.target_version,
        "result": req.result,
        "created_at": req.created_at.isoformat() if req.created_at else None,
    }


class PromotionRequestService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    # ── Who may ask ──────────────────────────────────────────────────────────

    async def assert_can_request(self, user: User, org_id: str) -> None:
        """Org owners/admins (and super admins) request promotions — it moves
        the org's shared data model too, so an app role is not enough."""
        from app.services.permission_service import PermissionService

        if await PermissionService(self.db).is_super_admin(user.id):
            return
        m = (await self.db.execute(
            select(OrgMembership).where(OrgMembership.org_id == org_id, OrgMembership.user_id == user.id)
        )).scalar_one_or_none()
        if not m or m.role not in ("owner", "admin"):
            raise ForbiddenError("Only org owners and admins can request a promotion")

    # ── Preflight ────────────────────────────────────────────────────────────

    async def _latest_app_version(self, app_id: str) -> int:
        return (await self.db.execute(
            select(func.max(AppVersion.version_number)).where(AppVersion.app_id == app_id)
        )).scalar() or 0

    async def _open_request(self, kind: str, org_id: str, app_id: str | None, target_env: str) -> PromotionRequest | None:
        return (await self.db.execute(
            select(PromotionRequest).where(
                PromotionRequest.subject_key == _subject(kind, org_id, app_id),
                func.lower(PromotionRequest.target_env) == target_env.strip().lower(),
                PromotionRequest.status.in_(OPEN_STATUSES),
            ).limit(1)
        )).scalar_one_or_none()

    async def _reference_candidates(self, org_id: str) -> list[dict]:
        """Every table in the org, with its row count, for the 'reference
        data' checklist. Counts run in a savepoint each, so a table whose
        physical name has gone missing reads as 0 instead of aborting."""
        from app.db.routing import data_db

        ddb = await data_db(self.db, org_id)
        rows = (await self.db.execute(
            select(Table.id, Table.name, Table.display_name, Table.physical_table_name)
            .where(Table.org_id == org_id).order_by(Table.name)
        )).all()
        out = []
        for tid, name, display, phys in rows:
            count = 0
            if phys:
                try:
                    async with ddb.begin_nested():
                        count = (await ddb.execute(text(f"SELECT count(*) FROM {_quoted(phys)}"))).scalar() or 0
                except Exception:  # noqa: BLE001 — a count is advisory
                    count = 0
            out.append({"id": tid, "name": name, "display_name": display, "rows": int(count)})
        return out

    async def preflight(self, *, kind: str, org_id: str, app_id: str | None, target_env: str | None) -> dict:
        """Everything the Request modal shows, and every reason it would be
        refused — computed, not thrown, so the modal can explain each one."""
        from app.services.data_model_service import DataModelService
        from app.services.publishing_service import PublishingService

        targets = await PeerLinkService(self.db).active_targets()
        blockers: list[dict] = []
        out: dict[str, Any] = {"kind": kind, "targets": targets, "target_env": target_env}

        if not targets:
            blockers.append({"code": "NO_PROMOTION_TARGETS",
                             "message": "No next environment is set up. A super admin issues a key for it under Admin → Promotions."})
        elif target_env and not any(same_env(target_env, t) for t in targets):
            blockers.append({"code": "UNKNOWN_TARGET", "message": f"'{target_env}' is not a promotion target here."})

        if kind == KIND_APP and app_id:
            latest = await self._latest_app_version(app_id)
            changes = await PublishingService(self.db).unpublished_changes(app_id, include_tables=False)
            out["app"] = {
                "latest_version": latest or None,
                "clean": bool(changes.get("clean")) and latest > 0,
                "changes": {k: changes.get(k) for k in ("added", "removed", "modified")},
            }
            if not latest:
                blockers.append({"code": "APP_NOT_PUBLISHED",
                                 "message": "Publish the app first — a promotion carries a published version.",
                                 "fixable": True})
            elif not changes.get("clean"):
                blockers.append({"code": "APP_UNPUBLISHED_CHANGES",
                                 "message": f"The draft has changes since v{latest}. Publish v{latest + 1} and request that.",
                                 "fixable": True})

        model = await DataModelService(self.db).status(org_id)
        out["data_model"] = model
        notices: list[dict] = []
        locked = await publish_via_promotion_only(self.db)
        if not model.get("version_number") or model.get("drifted"):
            nxt = (model.get("version_number") or 0) + 1
            if locked:
                blockers.append({
                    "code": "DATA_MODEL_UNPUBLISHED" if not model.get("version_number") else "DATA_MODEL_DRIFTED",
                    "message": ("Tables here changed since the last data model version, and this environment "
                                "publishes only by promotion. Undo the table changes, or promote them from the "
                                "environment below first."),
                })
            else:
                # Promote mints the version itself — nobody has to know about
                # "publishing the data model" as a separate step.
                notices.append({
                    "code": "DATA_MODEL_WILL_PUBLISH",
                    "message": (f"Data model v{nxt} will be published with this request"
                                + (f" (tables changed since v{model['version_number']})." if model.get("version_number") else ".")),
                })
        if locked:
            for b in blockers:
                if b["code"] in ("APP_NOT_PUBLISHED", "APP_UNPUBLISHED_CHANGES"):
                    b["fixable"] = False
                    b["message"] += " This environment publishes only by promotion, so promote that version from the environment below first."
        out["notices"] = notices

        if target_env:
            existing = await self._open_request(kind, org_id, app_id, target_env)
            if existing:
                out["open_request"] = request_dict(existing)
                blockers.append({"code": "PROMOTION_ALREADY_OPEN",
                                 "message": f"A request to {existing.target_env} is already open. Cancel it or wait for a decision."})

        out["reference_tables"] = await self._reference_candidates(org_id)
        out["blockers"] = blockers
        out["max_bundle_mb"] = settings.PROMOTION_MAX_BUNDLE_MB
        return out

    # ── Create ───────────────────────────────────────────────────────────────

    async def create(
        self,
        user: User,
        *,
        kind: str,
        org_id: str,
        app_id: str | None,
        target_env: str,
        reference_table_ids: list[str],
        note: str | None,
        version_number: int | None = None,
        publish_first: bool = False,
    ) -> PromotionRequest:
        """Check, freeze both bundles, and file the request.

        Refusals are 409s with a code the modal maps to a fix:
        APP_NOT_PUBLISHED, APP_UNPUBLISHED_CHANGES, APP_VERSION_NOT_LATEST,
        PROMOTION_ALREADY_OPEN; PUBLISH_VIA_PROMOTION_ONLY where versions arrive only
        by promotion. An unpublished or changed data model is published as part of
        the request.
        """
        from app.db.routing import data_db
        from app.services.data_model_service import DataModelService
        from app.services.publishing_service import PublishingService

        if kind not in (KIND_APP, KIND_MODEL):
            raise ValidationError("kind must be 'app' or 'data_model'")
        await self.assert_can_request(user, org_id)

        targets = await PeerLinkService(self.db).active_targets()
        target = next((t for t in targets if same_env(target_env, t)), None)
        if target is None:
            raise NotFoundError(f"'{target_env}' is not a promotion target here")

        org = (await self.db.execute(select(Org).where(Org.id == org_id))).scalar_one()
        app: App | None = None
        if kind == KIND_APP:
            app = (await self.db.execute(select(App).where(App.id == app_id, App.org_id == org_id))).scalar_one_or_none()
            if app is None:
                raise NotFoundError("App not found")
            latest = await self._latest_app_version(app.id)
            changes = await PublishingService(self.db).unpublished_changes(app.id, include_tables=False)
            if latest and not changes.get("clean") and publish_first:
                await PublishingService(self.db).publish(
                    app.id, user.id, release_notes=(note or f"Published for promotion to {target}"),
                )
                latest = await self._latest_app_version(app.id)
            elif not latest:
                if publish_first:
                    await PublishingService(self.db).publish(app.id, user.id, release_notes=note)
                    latest = await self._latest_app_version(app.id)
                else:
                    raise _conflict("APP_NOT_PUBLISHED", "Publish the app first.")
            elif not changes.get("clean"):
                raise _conflict("APP_UNPUBLISHED_CHANGES",
                                f"The draft has changes since v{latest}. Publish them first.")
            if version_number is not None and version_number != latest:
                raise _conflict("APP_VERSION_NOT_LATEST",
                                f"v{version_number} is not the latest published version (v{latest}).")
            version_number = latest

        model = await DataModelService(self.db).status(org_id)
        if not model.get("version_number") or model.get("drifted"):
            # Mint the next model version as part of the request. Refused (with
            # an explanation) where versions arrive only by promotion.
            await DataModelService(self.db).publish(
                org_id, actor_id=user.id, release_notes=(note or f"Published for promotion to {target}"),
            )
            model = await DataModelService(self.db).status(org_id)

        if await self._open_request(kind, org_id, app.id if app else None, target):
            raise _conflict("PROMOTION_ALREADY_OPEN", f"A request to {target} is already open.")

        # Only this org's tables can travel as reference data.
        org_tables = {
            r[0]: r[1] for r in (await self.db.execute(
                select(Table.id, Table.name).where(Table.org_id == org_id)
            )).all()
        }
        wanted = [tid for tid in dict.fromkeys(reference_table_ids or []) if tid in org_tables]
        unknown = set(reference_table_ids or []) - set(org_tables)
        if unknown:
            raise ValidationError("Some reference tables are not in this org.")

        req = PromotionRequest(
            kind=kind, org_id=org_id, org_slug=org.slug, org_name=org.name,
            app_id=app.id if app else None, app_name=app.name if app else None,
            lineage_id=app.lineage_id if app else None,
            subject_key=_subject(kind, org_id, app.id if app else None),
            version_number=version_number,
            model_version=model["version_number"], model_fingerprint=model.get("published_fingerprint"),
            target_env=target,
            reference_tables=[{"id": tid, "name": org_tables[tid]} for tid in wanted],
            note=(note or "").strip() or None,
            requested_by=user.id, requester_email=user.email, status="pending",
        )
        self.db.add(req)
        await self.db.flush()

        ddb = await data_db(self.db, org_id)
        cap = settings.PROMOTION_MAX_BUNDLE_MB * 1024 * 1024
        model_bytes = await self._read_all(await self._export_model(org_id, set(wanted), ddb))
        if app is not None:
            # Knowledge-base vectors ride along so documents land searchable when
            # the target embeds with the same model (no re-embedding, no cost).
            # If that makes the bundle too big, send text only — the target
            # re-embeds after applying.
            app_bytes = await self._read_all(await self._export_app(app.id, ddb, embeddings=True))
            if len(app_bytes) > cap:
                app_bytes = await self._read_all(await self._export_app(app.id, ddb, embeddings=False))
            await self._store(req, "app", app_bytes, cap)
        await self._store(req, "model", model_bytes, cap)

        # The bundles took a moment to build; make sure what they froze is still
        # what was checked (a publish racing this request would otherwise be
        # promoted under the older number).
        if app is not None and await self._latest_app_version(app.id) != version_number:
            raise _conflict("APP_VERSION_NOT_LATEST", "A newer version was published while the request was being built. Try again.")

        await emit_event(
            db=self.db, org_id=org_id, event_category=EventCategory.ADMIN,
            event_type=EventType.PROMOTION_REQUESTED, actor_id=user.id,
            app_id=app.id if app else None, resource_type="promotion_request", resource_id=req.id,
            after={"kind": kind, "target_env": target, "version_number": version_number,
                   "model_version": req.model_version, "reference_tables": [t["name"] for t in req.reference_tables]},
        )
        return req

    async def _export_app(self, app_id: str, ddb: AsyncSession, *, embeddings: bool = True):
        from app.services.export_import_service import ExportImportService
        return await ExportImportService(self.db).export_zip(
            app_id, data_db=ddb, include_kb_embeddings=embeddings,
        )

    async def _export_model(self, org_id: str, record_tables: set[str], ddb: AsyncSession):
        from app.services.table_transfer_service import TableTransferService
        return await TableTransferService(self.db).export_model_zip(
            org_id, record_tables=record_tables, data_db=ddb, include_attachments=False,
        )

    @staticmethod
    async def _read_all(fh) -> bytes:
        try:
            fh.seek(0)
            return fh.read()
        finally:
            try:
                fh.close()
            except Exception:  # noqa: BLE001
                pass

    async def _store(self, req: PromotionRequest, kind: str, content: bytes, cap: int) -> None:
        from app.services.export_bundle import open_bundle

        if len(content) > cap:
            raise PikeException(
                code="PROMOTION_BUNDLE_TOO_LARGE",
                message=(f"The {'app' if kind == 'app' else 'data model'} bundle is "
                         f"{len(content) // (1024 * 1024)} MB, over the {settings.PROMOTION_MAX_BUNDLE_MB} MB limit. "
                         "Promote fewer reference tables."),
                status_code=413,
            )
        with open_bundle(content) as opened:
            manifest = opened.manifest
        self.db.add(PromotionBundle(
            request_id=req.id, kind=kind, content=content, manifest=manifest,
            size_bytes=len(content), sha256=hashlib.sha256(content).hexdigest(),
        ))
        await self.db.flush()

    # ── Requester views ──────────────────────────────────────────────────────

    async def get(self, request_id: str) -> PromotionRequest:
        req = await self.db.get(PromotionRequest, request_id)
        if req is None:
            raise NotFoundError("Promotion request not found")
        return req

    async def list_for_app(self, app_id: str) -> list[PromotionRequest]:
        return list((await self.db.execute(
            select(PromotionRequest).where(PromotionRequest.app_id == app_id)
            .order_by(PromotionRequest.created_at.desc()).limit(100)
        )).scalars().all())

    async def list_for_org(self, org_id: str, kind: str | None = None) -> list[PromotionRequest]:
        q = select(PromotionRequest).where(PromotionRequest.org_id == org_id)
        if kind:
            q = q.where(PromotionRequest.kind == kind)
        return list((await self.db.execute(q.order_by(PromotionRequest.created_at.desc()).limit(200))).scalars().all())

    async def cancel(self, user: User, request_id: str) -> PromotionRequest:
        req = await self.get(request_id)
        await self.assert_can_request(user, req.org_id)
        if req.status != "pending":
            raise _conflict("PROMOTION_NOT_PENDING",
                            "Only a pending request can be cancelled — this one is already "
                            f"{req.status.replace('_', ' ')}.")
        req.status = "cancelled"
        req.decided_at = datetime.utcnow()
        req.decided_by = user.email
        await self._purge(req.id)
        await emit_event(
            db=self.db, org_id=req.org_id, event_category=EventCategory.ADMIN,
            event_type=EventType.PROMOTION_CANCELLED, actor_id=user.id, app_id=req.app_id,
            resource_type="promotion_request", resource_id=req.id,
        )
        return req

    async def _purge(self, request_id: str) -> None:
        for b in (await self.db.execute(
            select(PromotionBundle).where(PromotionBundle.request_id == request_id)
        )).scalars().all():
            b.content = None

    # ── Peer (the target environment, via its key) ───────────────────────────

    def _addressed(self, link: PeerLink):
        return func.lower(PromotionRequest.target_env) == link.target_env.lower()

    async def peer_list(self, link: PeerLink, status: str | None = "pending") -> list[dict]:
        q = select(PromotionRequest).where(self._addressed(link))
        if status:
            q = q.where(PromotionRequest.status.in_(status.split(",")))
        rows = (await self.db.execute(q.order_by(PromotionRequest.created_at).limit(200))).scalars().all()
        return [request_dict(r) for r in rows]

    async def peer_get(self, link: PeerLink, request_id: str, *, manifests: bool = True) -> dict:
        req = await self._peer_request(link, request_id)
        bundles = (await self.db.execute(
            select(PromotionBundle).where(PromotionBundle.request_id == req.id)
        )).scalars().all()
        out = request_dict(req)
        out["bundles"] = {
            b.kind: {
                "sha256": b.sha256, "size_bytes": b.size_bytes, "available": b.content is not None,
                **({"manifest": b.manifest} if manifests else {}),
            }
            for b in bundles
        }
        return out

    async def _peer_request(self, link: PeerLink, request_id: str) -> PromotionRequest:
        req = await self.db.get(PromotionRequest, request_id)
        # Another environment's request is "not found" to this key, not "forbidden".
        if req is None or not same_env(req.target_env, link.target_env):
            raise NotFoundError("Promotion request not found")
        return req

    async def peer_bundle(self, link: PeerLink, request_id: str, kind: str) -> PromotionBundle:
        req = await self._peer_request(link, request_id)
        if req.status in FINAL_STATUSES:
            raise _conflict("PROMOTION_FINAL", f"This request is already {req.status}.")
        b = (await self.db.execute(
            select(PromotionBundle).where(PromotionBundle.request_id == req.id, PromotionBundle.kind == kind)
        )).scalar_one_or_none()
        if b is None or b.content is None:
            raise NotFoundError("Bundle not found")
        return b

    async def peer_claim(self, link: PeerLink, request_id: str, decided_by: str | None) -> dict:
        """pending → in_progress. Idempotent for the link that holds the claim,
        so a target retrying after a timeout is not locked out of its own claim."""
        req = await self._peer_request(link, request_id)
        if req.status == "in_progress" and req.claimed_by_link_id == link.id:
            return request_dict(req)
        if req.status != "pending":
            raise _conflict("PROMOTION_NOT_PENDING", f"This request is {req.status.replace('_', ' ')}.")
        req.status = "in_progress"
        req.claimed_by_link_id = link.id
        req.decided_by = decided_by
        await self.db.flush()
        await emit_event(
            db=self.db, org_id=req.org_id, event_category=EventCategory.ADMIN,
            event_type=EventType.PROMOTION_CLAIMED, app_id=req.app_id,
            resource_type="promotion_request", resource_id=req.id,
            after={"target_env": link.target_env, "decided_by": decided_by},
        )
        return request_dict(req)

    async def peer_outcome(self, link: PeerLink, request_id: str, payload: dict) -> dict:
        """Record what the target did. Idempotent: the same outcome reported
        twice (a retried report) is a no-op, a different one is refused."""
        status = payload.get("status")
        if status not in ("approved", "rejected", "failed"):
            raise ValidationError("status must be approved, rejected or failed")
        req = await self._peer_request(link, request_id)
        if req.status == status:
            return request_dict(req)
        if req.status in FINAL_STATUSES:
            raise _conflict("PROMOTION_FINAL", f"This request is already {req.status}.")
        if status == "rejected" and req.status not in ("pending", "in_progress"):
            raise _conflict("PROMOTION_NOT_OPEN", "Only an open request can be rejected.")
        if status in ("approved", "failed") and req.status != "in_progress":
            raise _conflict("PROMOTION_NOT_CLAIMED", "Claim the request before reporting its result.")
        if status in ("approved", "failed") and req.claimed_by_link_id != link.id:
            raise _conflict("PROMOTION_NOT_CLAIMED", "Another key holds the claim on this request.")

        req.status = status
        req.decided_by = (payload.get("decided_by") or req.decided_by or "")[:255] or None
        req.decision_note = payload.get("note")
        req.decided_at = datetime.utcnow()
        req.target_version = payload.get("target_version")
        req.result = payload.get("result")
        await self._purge(req.id)
        await self.db.flush()

        event = {"approved": EventType.PROMOTION_APPROVED, "rejected": EventType.PROMOTION_REJECTED,
                 "failed": EventType.PROMOTION_FAILED}[status]
        await emit_event(
            db=self.db, org_id=req.org_id, event_category=EventCategory.ADMIN, event_type=event,
            app_id=req.app_id, resource_type="promotion_request", resource_id=req.id,
            after={"target_env": req.target_env, "decided_by": req.decided_by, "note": req.decision_note},
            status="failure" if status == "failed" else "success",
        )
        await self._notify(req)
        return request_dict(req)

    async def _notify(self, req: PromotionRequest) -> None:
        if not req.requested_by:
            return
        from app.db.routing import data_db
        from app.models.notification import Notification

        what = req.app_name and f"{req.app_name} v{req.version_number}" or f"Data model v{req.model_version}"
        verb = {"approved": "was promoted to", "rejected": "was rejected for", "failed": "failed to promote to"}[req.status]
        message = f"{what} {verb} {req.target_env}."
        if req.decided_by:
            message += f" Decided by {req.decided_by}."
        if req.decision_note:
            message += f" Note: {req.decision_note}"
        try:
            ddb = await data_db(self.db, req.org_id)
            ddb.add(Notification(
                user_id=req.requested_by, app_id=req.app_id,
                title=f"Promotion to {req.target_env} {req.status}", message=message[:4000],
            ))
        except Exception as exc:  # noqa: BLE001 — a missed bell must not undo the outcome
            logger.warning("promotion_notify_failed", request_id=req.id, error=str(exc))
