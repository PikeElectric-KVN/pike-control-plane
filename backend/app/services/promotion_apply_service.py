"""Promotions — the TARGET side: review what the upstream offers, and apply it.

The super admin of this environment configures ONE upstream (the environment
below), whose key was issued there. From then on:

* the inbox lists the upstream's pending requests addressed to this
  environment, fetched live;
* `plan` shows what approving one would do here, computed with the same
  planners the import screens use;
* `approve` claims it upstream, downloads and checks both frozen bundles, and
  applies them in ONE transaction (data model, then app) — a failure leaves
  nothing behind — then reports the outcome back;
* `reject` reports a rejection with the approver's note.

Every decision is logged in `promotion_logs`. Reporting back is retried (on the
next inbox load, or by hand) so a network blip after a successful apply never
leaves the source thinking the request is still open.
"""
from __future__ import annotations

import time
from datetime import datetime
from typing import Any

import structlog
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.emitter import emit_event
from app.audit.events import EventCategory, EventType
from app.core.config import settings
from app.core.encryption import decrypt_secret, encrypt_secret
from app.core.errors import ConflictError, NotFoundError, PikeException, ValidationError
from app.models.app_version import AppVersion
from app.models.org import Org
from app.models.promotion import PromotionLog, PromotionUpstream
from app.models.user import User
from app.services.peer_client import PeerClient, validate_base_url
from app.services.peer_link_service import KEY_PREFIX

logger = structlog.get_logger()

_COUNT_CACHE: dict[str, tuple[float, int]] = {}
_COUNT_TTL = 60.0


def log_dict(log: PromotionLog) -> dict[str, Any]:
    return {
        "id": log.id,
        "upstream_name": log.upstream_name,
        "source_request_id": log.source_request_id,
        "kind": log.kind,
        "source_org_slug": log.source_org_slug,
        "app_name": log.app_name,
        "version_number": log.version_number,
        "model_version": log.model_version,
        "target_org_id": log.target_org_id,
        "target_app_id": log.target_app_id,
        "mode": log.mode,
        "status": log.status,
        "decided_by_email": log.decided_by_email,
        "decision_note": log.decision_note,
        "result": log.result,
        "error": log.error,
        "report_status": log.report_status,
        "report_error": log.report_error,
        "created_at": log.created_at.isoformat() if log.created_at else None,
        "updated_at": log.updated_at.isoformat() if log.updated_at else None,
    }


def upstream_dict(up: PromotionUpstream | None) -> dict[str, Any] | None:
    if up is None:
        return None
    return {
        "id": up.id, "name": up.name, "base_url": up.base_url, "key_prefix": up.key_prefix,
        "upstream_env": up.upstream_env, "last_error": up.last_error,
        "last_checked_at": up.last_checked_at.isoformat() if up.last_checked_at else None,
    }


def _strip_manifests(req: dict) -> dict:
    out = dict(req)
    out["bundles"] = {
        k: {kk: vv for kk, vv in (v or {}).items() if kk != "manifest"}
        for k, v in (req.get("bundles") or {}).items()
    }
    return out


def _names(items: list | None) -> list[str]:
    return [str(i.get("name")) for i in (items or []) if isinstance(i, dict) and i.get("name")]


class PromotionApplyService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    # ── Upstream ─────────────────────────────────────────────────────────────

    async def get_upstream(self) -> PromotionUpstream | None:
        return (await self.db.execute(
            select(PromotionUpstream).order_by(PromotionUpstream.created_at).limit(1)
        )).scalar_one_or_none()

    async def require_upstream(self) -> PromotionUpstream:
        up = await self.get_upstream()
        if up is None:
            raise PikeException(code="NO_UPSTREAM", message="No upstream environment is configured.", status_code=409)
        return up

    @staticmethod
    def local_env() -> str:
        env = (settings.ENVIRONMENT_NAME or "").strip()
        if not env:
            raise PikeException(
                code="ENVIRONMENT_NAME_UNSET",
                message=("This environment has no ENVIRONMENT_NAME, so it cannot identify itself to the upstream. "
                         "The deploy workflow sets it on the backend container app; until the next deploy, set it "
                         "with `az containerapp update --set-env-vars ENVIRONMENT_NAME=<name>`."),
                status_code=409,
            )
        return env

    async def set_upstream(self, *, name: str, base_url: str, key: str | None, actor: User) -> PromotionUpstream:
        name = (name or "").strip()
        if not name or len(name) > 64:
            raise ValidationError("Name the upstream environment, e.g. 'Dev'.")
        url = validate_base_url(base_url)
        up = await self.get_upstream()
        if key:
            key = key.strip()
            if not key.startswith(KEY_PREFIX):
                raise ValidationError(f"That is not a promotion key — they start with '{KEY_PREFIX}'.")
        elif up is None:
            raise ValidationError("Paste the key the upstream issued for this environment.")
        if up is None:
            up = PromotionUpstream(name=name, base_url=url, key_ciphertext=encrypt_secret(key),
                                   key_prefix=key[:14] + "…", created_by=actor.id)
            self.db.add(up)
        else:
            up.name, up.base_url = name, url
            if key:
                up.key_ciphertext, up.key_prefix = encrypt_secret(key), key[:14] + "…"
            up.upstream_env, up.last_error = None, None
        await self.db.flush()
        _COUNT_CACHE.clear()
        logger.info("promotion_upstream_set", name=name, base_url=url, actor_id=actor.id)
        return up

    async def delete_upstream(self, actor: User) -> None:
        up = await self.get_upstream()
        if up is not None:
            await self.db.delete(up)
            _COUNT_CACHE.clear()
            logger.info("promotion_upstream_removed", actor_id=actor.id)

    def client(self, up: PromotionUpstream) -> PeerClient:
        return PeerClient(up.base_url, decrypt_secret(up.key_ciphertext), local_env=self.local_env())

    async def test_upstream(self) -> dict:
        up = await self.require_upstream()
        up.last_checked_at = datetime.utcnow()
        try:
            meta = await self.client(up).meta()
        except PikeException as exc:
            up.last_error = exc.message
            await self.db.commit()
            raise
        up.upstream_env = meta.get("environment_name") or None
        up.last_error = None
        await self.db.commit()
        return {"ok": True, "upstream": upstream_dict(up), "meta": meta}

    # ── Inbox ────────────────────────────────────────────────────────────────

    async def _logs_by_source(self, upstream_name: str, ids: list[str]) -> dict[str, PromotionLog]:
        if not ids:
            return {}
        rows = (await self.db.execute(
            select(PromotionLog).where(PromotionLog.upstream_name == upstream_name,
                                       PromotionLog.source_request_id.in_(ids))
        )).scalars().all()
        return {r.source_request_id: r for r in rows}

    async def inbox(self) -> dict:
        up = await self.get_upstream()
        if up is None:
            return {"upstream": None, "requests": [], "error": None}
        await self.flush_reports(up)
        try:
            reqs = await self.client(up).list_requests("pending,in_progress")
        except PikeException as exc:
            up.last_error = exc.message
            await self.db.commit()
            return {"upstream": upstream_dict(up), "requests": [], "error": exc.message}
        if up.last_error:
            up.last_error = None
            await self.db.commit()
        logs = await self._logs_by_source(up.name, [r["id"] for r in reqs])
        for r in reqs:
            log = logs.get(r["id"])
            r["local"] = log_dict(log) if log else None
        _COUNT_CACHE[up.id] = (time.monotonic(), len(reqs))
        return {"upstream": upstream_dict(up), "requests": reqs, "error": None}

    async def inbox_count(self) -> int:
        up = await self.get_upstream()
        if up is None or not (settings.ENVIRONMENT_NAME or "").strip():
            return 0
        hit = _COUNT_CACHE.get(up.id)
        if hit and time.monotonic() - hit[0] < _COUNT_TTL:
            return hit[1]
        try:
            n = len(await self.client(up).list_requests("pending"))
        except PikeException:
            n = 0
        _COUNT_CACHE[up.id] = (time.monotonic(), n)
        return n

    # ── Plan ─────────────────────────────────────────────────────────────────

    async def _target_org(self, req: dict, explicit: str | None) -> Org | None:
        if explicit:
            org = await self.db.get(Org, explicit)
            if org is None:
                raise NotFoundError("Target organization not found")
            return org
        # Where this app (or this org's model) landed before.
        q = select(PromotionLog.target_org_id).where(PromotionLog.status == "applied",
                                                     PromotionLog.target_org_id.is_not(None))
        if req.get("kind") == "app" and req.get("lineage_id"):
            q = q.where(PromotionLog.lineage_id == req["lineage_id"])
        else:
            q = q.where(PromotionLog.kind == req.get("kind"), PromotionLog.source_org_slug == req.get("org_slug"))
        prior = (await self.db.execute(q.order_by(PromotionLog.created_at.desc()).limit(1))).scalar_one_or_none()
        if prior:
            org = await self.db.get(Org, prior)
            if org is not None:
                return org
        if req.get("org_slug"):
            return (await self.db.execute(select(Org).where(Org.slug == req["org_slug"]))).scalar_one_or_none()
        return None

    async def _model_action(self, org_id: str, incoming: int | None) -> tuple[str, int | None]:
        from app.services.data_model_service import DataModelService
        current = await DataModelService(self.db).latest_version_number(org_id)
        if not incoming or not current or current < incoming:
            return "import", current or None
        return ("records_only" if current == incoming else "skip_ahead"), current

    async def plan(self, request_id: str, target_org_id: str | None = None) -> dict:
        from app.services.export_import_service import ExportImportService
        from app.services.table_transfer_service import TableTransferService

        up = await self.require_upstream()
        req = await self.client(up).get_request(request_id)
        orgs = (await self.db.execute(select(Org.id, Org.name, Org.slug).order_by(Org.name))).all()
        out: dict[str, Any] = {
            "request": _strip_manifests(req),
            "org_candidates": [{"id": o[0], "name": o[1], "slug": o[2]} for o in orgs],
            "org": None, "blockers": [], "warnings": [],
        }
        existing = (await self._logs_by_source(up.name, [request_id])).get(request_id)
        out["log"] = log_dict(existing) if existing else None
        if req.get("status") not in ("pending", "in_progress"):
            out["blockers"].append({"code": "PROMOTION_NOT_OPEN", "message": f"The request is {req.get('status')}."})

        org = await self._target_org(req, target_org_id)
        if org is None:
            out["blockers"].append({"code": "ORG_REQUIRED",
                                    "message": f"No organization here matches '{req.get('org_slug')}'. Pick the one to promote into."})
            return out
        out["org"] = {"id": org.id, "name": org.name, "slug": org.slug}

        bundles = req.get("bundles") or {}
        model_manifest = (bundles.get("model") or {}).get("manifest") or {}
        action, current = await self._model_action(org.id, req.get("model_version"))
        out["data_model"] = {
            "action": action, "incoming": req.get("model_version"), "target_version": current,
            "plan": await TableTransferService(self.db).plan_model(org.id, model_manifest),
            "reference_tables": req.get("reference_tables") or [],
        }
        if action == "skip_ahead":
            out["warnings"].append({"code": "DATA_MODEL_AHEAD",
                                    "message": f"This org's data model is at v{current}, ahead of v{req.get('model_version')}; it will be left as it is."})

        if req.get("kind") == "app":
            app_manifest = (bundles.get("app") or {}).get("manifest") or {}
            svc = ExportImportService(self.db)
            match, how = await svc.match_app(org.id, app_manifest)
            iplan = await svc.import_plan(org.id, app_manifest, target_app_id=match.id if match else None)
            if match:
                wd = await svc.workflow_diff(match.id, app_manifest)
                wd.pop("_keep_ids", None)
            else:
                wd = {"kept": [], "new_off": _names(app_manifest.get("workflows")), "removed": [], "ambiguous": []}
            out["app"] = {
                "mode": "update" if match else "create",
                "match": {"id": match.id, "name": match.name, "how": how} if match else None,
                "plan": iplan,
                "workflows": wd,
                "risky": {
                    "tools": _names(app_manifest.get("tools")),
                    "agents": _names(app_manifest.get("agents")),
                    "mcp_servers": _names(app_manifest.get("mcp_servers")),
                },
            }
            if (iplan.get("app_version") or {}).get("blocked"):
                out["blockers"].append({
                    "code": "APP_TARGET_AHEAD",
                    "message": (f"{match.name if match else 'The app'} is already at "
                                f"v{iplan['app_version'].get('target')} here, not behind v{req.get('version_number')}. "
                                "Publish a higher version at the source and request again."),
                })
            if (iplan.get("data_model") or {}).get("blocked") and action == "skip_ahead":
                out["blockers"].append({"code": "DATA_MODEL_MISSING",
                                        "message": "The app needs tables or columns this org's data model does not have, and the model here is ahead of the promoted one."})
        return out

    # ── Decide ───────────────────────────────────────────────────────────────

    async def _existing_log(self, up: PromotionUpstream, request_id: str) -> PromotionLog | None:
        return (await self._logs_by_source(up.name, [request_id])).get(request_id)

    async def approve(self, request_id: str, actor: User, target_org_id: str | None = None) -> dict:
        from app.db.routing import (
            commit_data_sessions, data_db, engine_for_org, rollback_data_sessions,
        )
        from app.services.export_bundle import open_bundle
        from app.services.export_import_service import ExportImportService
        from app.services.table_transfer_service import TableTransferService

        up = await self.require_upstream()
        existing = await self._existing_log(up, request_id)
        if existing is not None:
            if existing.status == "applied":
                return log_dict(existing)  # idempotent: the second click is a no-op
            raise ConflictError(
                {"applying": "This request is being applied right now.",
                 "rejected": "This request was rejected here.",
                 "failed": "Applying this request failed. Ask for a new request once the cause is fixed."}
                .get(existing.status, f"This request is {existing.status}.")
            )

        client = self.client(up)
        req = await client.get_request(request_id)
        if req.get("status") not in ("pending", "in_progress"):
            raise ConflictError(f"The request is {req.get('status')}.")
        org = await self._target_org(req, target_org_id)
        if org is None:
            raise ValidationError("Pick the organization to promote into.")
        org_id = org.id
        kind = req["kind"]

        log = PromotionLog(
            upstream_id=up.id, upstream_name=up.name, source_request_id=request_id, kind=kind,
            source_org_slug=req.get("org_slug"), app_name=req.get("app_name"), lineage_id=req.get("lineage_id"),
            version_number=req.get("version_number"), model_version=req.get("model_version"),
            target_org_id=org_id, status="applying", decided_by=actor.id, decided_by_email=actor.email,
        )
        self.db.add(log)
        await self.db.commit()  # a second approver now sees "applying", not a free request
        log_id = log.id

        claimed = False
        try:
            await client.claim(request_id, actor.email)
            claimed = True
            cap = settings.PROMOTION_MAX_BUNDLE_MB * 1024 * 1024
            bundles = req.get("bundles") or {}
            model_bytes = await client.download(request_id, "model", expected_sha256=bundles["model"]["sha256"], max_bytes=cap)
            app_bytes = None
            if kind == "app":
                app_bytes = await client.download(request_id, "app", expected_sha256=bundles["app"]["sha256"], max_bytes=cap)
        except (PikeException, KeyError) as exc:
            message = exc.message if isinstance(exc, PikeException) else "The request is missing a bundle."
            await self._fail(log_id, message, report=claimed)
            raise

        engine = await engine_for_org(self.db, org_id)
        ddb = await data_db(self.db, org_id)
        model_opened = open_bundle(model_bytes)
        app_opened = open_bundle(app_bytes) if app_bytes is not None else None
        tts: TableTransferService | None = None
        try:
            model_b = model_opened.as_import_bundle()
            if kind == "app":
                svc = ExportImportService(self.db)
                # The source is the source of truth: KB documents whose text
                # changed there are updated here (never deleted).
                svc.kb_update_changed = True
                app_b = app_opened.as_import_bundle()
                match, _how = await svc.match_app(org_id, app_b)
                if match is not None:
                    app = await svc.sync_app(
                        match.id, app_b, actor.id, engine, data_db=ddb,
                        model_bundle=model_b, model_record_mode="upsert", workflow_policy="preserve",
                    )
                    mode = "update"
                else:
                    app = await svc.import_app(
                        org_id, app_b, actor.id, engine,
                        app_name_override=req.get("app_name"), data_db=ddb, model_bundle=model_b,
                    )
                    mode = "create"
                app_id, app_name = app.id, app.name
                version = (await self.db.execute(
                    select(func.max(AppVersion.version_number)).where(AppVersion.app_id == app_id)
                )).scalar()
                result = {
                    "app_id": app_id, "app_name": app_name, "app_version": version,
                    "data_model": {"action": getattr(svc, "model_action", None)},
                    "workflows": getattr(svc, "workflow_report", None),
                    "knowledge_bases": svc.kb_report,
                    "issues": svc.issues,
                }
            else:
                tts = TableTransferService(self.db)
                r = await tts.import_model(
                    org_id, model_b, actor.id, app_id=None, engine=engine, data_db=ddb,
                    record_mode="upsert", version_policy="auto",
                )
                mode, app_id, version = "model", None, None
                result = {
                    "data_model": {"action": r.get("action"), "created": r.get("created"),
                                   "matched": r.get("matched"), "fields_added": r.get("fields_added"),
                                   "records": r.get("records"), "version": r.get("data_model_version")},
                    "issues": r.get("issues"),
                }
            await commit_data_sessions(self.db)
            log = await self.db.get(PromotionLog, log_id)
            log.status, log.mode, log.target_app_id, log.result = "applied", mode, app_id, result
            await emit_event(
                db=self.db, org_id=org_id, event_category=EventCategory.ADMIN,
                event_type=EventType.PROMOTION_APPLIED, actor_id=actor.id, app_id=app_id,
                resource_type="promotion_log", resource_id=log_id,
                after={"from": up.name, "source_request_id": request_id, "mode": mode,
                       "version_number": req.get("version_number"), "model_version": req.get("model_version")},
            )
            await self.db.commit()
        except Exception as exc:
            await rollback_data_sessions(self.db)
            await self.db.rollback()
            if tts is not None:
                await tts.rollback_physical(engine)
            message = exc.message if isinstance(exc, PikeException) else f"{type(exc).__name__}: {exc}"
            logger.exception("promotion_apply_failed", request_id=request_id, error=message)
            await self._fail(log_id, message, report=True)
            raise PikeException(code="PROMOTION_APPLY_FAILED",
                                message=f"Nothing was changed — applying the promotion failed: {message}",
                                status_code=422) from exc
        finally:
            model_opened.close()
            if app_opened is not None:
                app_opened.close()

        log = await self.db.get(PromotionLog, log_id)
        await self._report(log, {"status": "approved", "decided_by": actor.email,
                                 "target_version": version, "result": _summary(log)})
        _COUNT_CACHE.clear()
        return log_dict(log)

    async def _fail(self, log_id: str, message: str, *, report: bool) -> None:
        log = await self.db.get(PromotionLog, log_id)
        if log is None:
            return
        log.status, log.error = "failed", message[:4000]
        if not report:
            log.report_status = "skipped"
        await self.db.commit()
        if report:
            await self._report(log, {"status": "failed", "decided_by": log.decided_by_email,
                                     "note": message[:2000], "result": {"error": message[:2000]}})

    async def reject(self, request_id: str, actor: User, note: str) -> dict:
        note = (note or "").strip()
        if not note:
            raise ValidationError("Say why — the requester sees this note.")
        up = await self.require_upstream()
        if await self._existing_log(up, request_id) is not None:
            raise ConflictError("This request was already decided here.")
        req = await self.client(up).get_request(request_id)
        if req.get("status") not in ("pending", "in_progress"):
            raise ConflictError(f"The request is {req.get('status')}.")
        log = PromotionLog(
            upstream_id=up.id, upstream_name=up.name, source_request_id=request_id, kind=req["kind"],
            source_org_slug=req.get("org_slug"), app_name=req.get("app_name"), lineage_id=req.get("lineage_id"),
            version_number=req.get("version_number"), model_version=req.get("model_version"),
            status="rejected", decided_by=actor.id, decided_by_email=actor.email, decision_note=note,
        )
        self.db.add(log)
        await self.db.commit()
        await self._report(log, {"status": "rejected", "decided_by": actor.email, "note": note})
        _COUNT_CACHE.clear()
        return log_dict(log)

    # ── Reporting back ───────────────────────────────────────────────────────

    async def _report(self, log: PromotionLog, payload: dict) -> None:
        """Tell the source. Never raises: the decision here stands either way,
        and an unsent report is retried later."""
        up = await self.db.get(PromotionUpstream, log.upstream_id) if log.upstream_id else None
        log.report_attempts = (log.report_attempts or 0) + 1
        if up is None:
            log.report_status, log.report_error = "failed", "The upstream is no longer configured."
            await self.db.commit()
            return
        try:
            await self.client(up).report(log.source_request_id, payload)
            log.report_status, log.report_error = "sent", None
        except PikeException as exc:
            log.report_status, log.report_error = "failed", exc.message[:2000]
            logger.warning("promotion_report_failed", log_id=log.id, error=exc.message)
        await self.db.commit()

    def _payload_for(self, log: PromotionLog) -> dict:
        if log.status == "applied":
            return {"status": "approved", "decided_by": log.decided_by_email,
                    "target_version": (log.result or {}).get("app_version"), "result": _summary(log)}
        if log.status == "rejected":
            return {"status": "rejected", "decided_by": log.decided_by_email, "note": log.decision_note}
        return {"status": "failed", "decided_by": log.decided_by_email, "note": (log.error or "")[:2000],
                "result": {"error": (log.error or "")[:2000]}}

    async def flush_reports(self, up: PromotionUpstream) -> None:
        pending = (await self.db.execute(
            select(PromotionLog).where(
                PromotionLog.upstream_name == up.name,
                PromotionLog.report_status.in_(("pending", "failed")),
                PromotionLog.status.in_(("applied", "rejected", "failed")),
                PromotionLog.report_attempts < 20,
            ).limit(20)
        )).scalars().all()
        for log in pending:
            await self._report(log, self._payload_for(log))

    async def retry_report(self, log_id: str) -> dict:
        log = await self.db.get(PromotionLog, log_id)
        if log is None:
            raise NotFoundError("Promotion not found")
        if log.status == "applying":
            raise ConflictError("Still applying.")
        await self._report(log, self._payload_for(log))
        return log_dict(log)

    async def history(self) -> list[dict]:
        rows = (await self.db.execute(
            select(PromotionLog).order_by(PromotionLog.created_at.desc()).limit(200)
        )).scalars().all()
        return [log_dict(r) for r in rows]


def _summary(log: PromotionLog) -> dict:
    """What the source keeps of the outcome — enough for the requester's
    history, nothing about this environment's internals."""
    r = log.result or {}
    return {
        "mode": log.mode,
        "app_name": r.get("app_name"),
        "app_version": r.get("app_version"),
        "data_model_action": (r.get("data_model") or {}).get("action"),
        "workflows": r.get("workflows"),
        "knowledge_bases": r.get("knowledge_bases"),
        "issues": len(r.get("issues") or []),
    }


async def reindex_promoted_knowledge(app_id: str) -> None:
    """After a promotion lands: embed the KB documents that arrived without
    usable vectors, with THIS environment's embeddings settings. Runs after the
    approve response; failures are recorded on each document (status `failed`
    with its error), where Reindex retries them."""
    from app.db.routing import control_session
    from app.services.kb_ingestion_service import KbIngestionService

    try:
        async with control_session() as db:
            outcome = await KbIngestionService(db).reindex_pending(app_id=app_id)
        logger.info("promotion_kb_reindexed", app_id=app_id, **{k: v for k, v in outcome.items() if k != "errors"})
    except Exception as exc:  # noqa: BLE001 — background work must not raise
        logger.warning("promotion_kb_reindex_failed", app_id=app_id, error=str(exc))

