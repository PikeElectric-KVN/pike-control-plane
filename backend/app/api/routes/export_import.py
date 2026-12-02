import json
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, Form, HTTPException, UploadFile, File
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db, is_super_admin, require_app_config_access, require_org_member
from app.core.errors import ForbiddenError, PikeException
from app.core.logger import get_logger
from app.models.app import App
from app.models.app_membership import AppMembership
from app.models.org import Org, OrgMembership
from app.models.user import User
from app.services._naming import slugify
from app.services.export_import_service import (
    _SUPPORTED_BUNDLE_VERSIONS as SUPPORTED_BUNDLE_VERSIONS,
    ExportImportService,
)
from app.services.table_transfer_service import TableTransferService

logger = get_logger(__name__)

router = APIRouter()


def _export_filename(app_name: str | None, app_id: str, ext: str) -> str:
    slug = slugify(app_name or "app", fallback="app")[:40]
    return f"pike-app-{slug}-{app_id[:8]}.{ext}"


@router.get("/apps/{app_id}/export", tags=["export-import"])
async def export_app(
    app_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_config_access)],
    include_attachments: bool = False,
    include_kb_embeddings: bool = False,
) -> Response:
    """Download an app as a v2.0 bundle (`.zip`: manifest + files).

    No rows and no tables: since 2.0 the data model travels on its own, through
    `/orgs/{org_id}/data-model/export`. What is left here are the app's own
    artifacts plus a manifest naming the tables and fields they reference.

    `include_attachments` (default off) carries files uploaded to the app
    itself; files sitting in a record's cell belong to the data model and go
    with it. Document-template files are the exception and always travel — a
    `generate_document` step without its .docx cannot run.

    `include_kb_embeddings` (default off) carries the knowledge bases' chunk
    VECTORS. The knowledge bases, their documents and the documents' text are
    always in the bundle; the vectors are optional because they are the bulk of
    the bytes and the target can rebuild them, for a price.

    The response streams — nothing is held whole in memory at either end.
    """
    from app.db.routing import data_db_for_app
    from app.services.export_bundle import iter_file

    app = (await db.execute(select(App).where(App.id == app_id))).scalar_one_or_none()
    if app is None:
        raise HTTPException(status_code=404, detail="App not found")
    # Records and attachment rows live on the org's shard, not the control DB.
    record_db = await data_db_for_app(db, app_id)
    try:
        fh = await ExportImportService(db).export_zip(
            app_id,
            data_db=record_db,
            include_attachments=include_attachments,
            include_kb_embeddings=include_kb_embeddings,
        )
    except PikeException:
        raise
    except Exception as e:
        logger.exception("export_app_failed", app_id=app_id, error=str(e))
        raise HTTPException(status_code=500, detail=f"Export failed: {str(e)}")

    return StreamingResponse(
        iter_file(fh),
        media_type="application/zip",
        headers={
            "Content-Disposition":
                f'attachment; filename="{_export_filename(app.name, app_id, "zip")}"'
        },
    )


@router.get("/apps/{app_id}/export/manifest", tags=["export-import"])
async def export_app_manifest(
    app_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_config_access)],
) -> dict:
    """What a full export would contain — counts and sizes, no rows, no files.

    This is what the Export modal shows. It exists so choosing what to include
    does not require downloading the thing you are choosing about.
    """
    from app.db.routing import data_db_for_app

    record_db = await data_db_for_app(db, app_id)
    manifest = await ExportImportService(db).export_app(
        app_id, data_db=record_db,
    )
    manifest.pop("_records_loader", None)
    return manifest


async def _require_app_creation_role(
    db: AsyncSession, org_id: str, current_user: User, membership: OrgMembership,
) -> None:
    """Mirror the create_app gate (routes/apps.py): importing in create mode
    provisions a new app + schema, so it needs the same minimum org role."""
    if is_super_admin(current_user):
        return
    # App-only invitees get a virtual "member" org role from require_org_member;
    # that's enough to read org context but not to create apps in the org.
    if getattr(membership, "id", None) == "virtual":
        raise ForbiddenError("You don't have permission to create apps in this org")
    org = (await db.execute(select(Org).where(Org.id == org_id))).scalar_one_or_none()
    if not org:
        return
    required = (getattr(org, "app_creation_role", "admin") or "admin").strip().lower()
    role = (membership.role or "").strip().lower()
    if required == "member":
        allowed = role in ("member", "admin", "owner")
    elif required == "owner":
        allowed = role == "owner"
    else:  # default to "admin" — also covers any unrecognized value
        allowed = role in ("admin", "owner")
    if not allowed:
        raise ForbiddenError("You don't have permission to create apps in this org")


@router.post("/orgs/{org_id}/apps/import", tags=["export-import"])
async def import_app(
    org_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrgMembership, Depends(require_org_member)],
    file: UploadFile = File(...),
    app_name: Optional[str] = Form(None),
    mode: Optional[str] = Form("create"),
    target_app_id: Optional[str] = Form(None),
    record_mode: Optional[str] = Form("merge"),
) -> dict:
    """Import an app bundle into `org_id`. Accepts a v1.1 `.zip` or a v1.0
    `.json` — the format is detected from the content, not the extension.

    Modes:
      - mode="create" (default): create a NEW app from the bundle. Honors the
        app_name override.
      - mode="update" with target_app_id: full-sync the EXISTING target app to
        match the bundle (wipe+recreate derived metadata). Destructive to the
        app's forms, pages and workflows; the data model is never touched.

    Optional form fields:
      - app_name (create mode): override the new app's display name. When
        provided, per-org duplicates are rejected with APP_NAME_DUPLICATE.
        Omitted → tolerant default of `<source> (imported)`.
      - record_mode (update mode): only meaningful for a 1.x bundle, which
        still carries rows. A 2.0 bundle carries none, so "replace" is refused
        rather than read as "empty every table".

    There is no schema override: tables always land in the destination org's
    schema, shared with every other app in that org.

    Returns the app plus `issues[]` — anything that could not be carried
    across. An import can succeed and still have lost something; this is where
    it says so.
    """
    from app.services.platform_settings import assert_manual_publishing_allowed
    await assert_manual_publishing_allowed(db, "import an app bundle by hand")
    from app.services.export_bundle import open_bundle

    content = await file.read()
    try:
        opened = open_bundle(content)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    if opened.version not in SUPPORTED_BUNDLE_VERSIONS:
        raise HTTPException(
            status_code=400,
            detail=(
                "Unsupported export format "
                f"({opened.version or 'unknown'}). Expected "
                f"{' or '.join(sorted(SUPPORTED_BUNDLE_VERSIONS))}."
            ),
        )
    bundle = opened.as_import_bundle()

    service = ExportImportService(db)
    try:
        # Every `*_safe` DDL statement below opens its own connection; it must
        # open it on the org's shard, where the schema and tables live.
        from app.db.routing import data_db, engine_for_org
        db_engine = await engine_for_org(db, org_id)
        # Records and attachments are data-plane; metadata is control-plane.
        record_db = await data_db(db, org_id)
        if mode == "update" and target_app_id:
            target = (await db.execute(select(App).where(App.id == target_app_id))).scalar_one_or_none()
            if target is None or target.org_id != org_id:
                raise HTTPException(status_code=404, detail="Target app not found in this organization")
            is_member = (await db.execute(
                select(AppMembership.app_id).where(
                    AppMembership.app_id == target_app_id,
                    AppMembership.user_id == current_user.id,
                ).limit(1)
            )).scalar_one_or_none()
            if not is_member:
                raise HTTPException(status_code=403, detail="You are not a member of the target app")
            app = await service.sync_app(
                target_app_id=target_app_id,
                bundle=bundle,
                actor_id=current_user.id,
                engine=db_engine,
                data_db=record_db,
                record_mode=(record_mode or "merge").strip().lower(),
            )
            return {
                "id": app.id, "name": app.name, "org_id": app.org_id,
                "updated": True, "issues": service.issues,
            }
        # Create mode provisions a brand-new app in this org — gate it exactly
        # like POST /orgs/{org_id}/apps.
        await _require_app_creation_role(db, org_id, current_user, membership)
        app = await service.import_app(
            org_id=org_id,
            bundle=bundle,
            creator_user_id=current_user.id,
            engine=db_engine,
            app_name_override=app_name,
            data_db=record_db,
        )
    except PikeException:
        # Re-raise so the global handler returns a structured `{error: {code, message}}`
        # body with the right HTTP status — the UI maps code → field-level error.
        # (pike_exception_handler already logs 5xx with traceback.)
        raise
    except HTTPException:
        # 404/403 from the update branch must surface as-is, not be swallowed
        # by the catch-all below and turned into a 500.
        raise
    except ValueError as e:
        logger.warning("import_app_validation_error", org_id=org_id, error=str(e))
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        # The catch-all conversion to HTTPException(500) drops the traceback
        # otherwise — log it here before re-raising so the failing line shows
        # up in the container's log stream.
        logger.exception("import_app_unhandled_error", org_id=org_id, error=str(e))
        raise HTTPException(status_code=500, detail=f"Import failed: {str(e)}")
    finally:
        opened.close()

    return {
        "id": app.id, "name": app.name, "org_id": app.org_id,
        "issues": service.issues,
    }


class ImportPlanRequest(BaseModel):
    """The bundle's MANIFEST — never the records or files.

    The old `/import/check` re-uploaded the entire bundle just to match a name.
    The manifest is small and the browser already has it (it reads it out of
    the head of the zip), so the preview costs one small JSON POST.
    """

    manifest: dict
    target_app_id: Optional[str] = None
    record_mode: str = "merge"


@router.post("/orgs/{org_id}/apps/import/plan", tags=["export-import"])
async def import_app_plan(
    org_id: str,
    body: ImportPlanRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[OrgMembership, Depends(require_org_member)],
) -> dict:
    """What an import of this bundle would do, before it does it.

    Without `target_app_id` it answers "is there an app this looks like", so
    the UI can offer Update vs Create new. With one, it also says what gets
    replaced wholesale and what survives.

    In both modes `data_model` is the part that can refuse the import: it names
    the tables and fields the bundle references and this org does not have. It
    is computed by the same matching the import runs, so the preview cannot
    disagree with the import.
    """
    manifest = body.manifest or {}
    if manifest.get("pike_export_version") not in SUPPORTED_BUNDLE_VERSIONS:
        raise HTTPException(
            status_code=400,
            detail="Unsupported export format. Expected "
                   f"{' or '.join(sorted(SUPPORTED_BUNDLE_VERSIONS))}.",
        )
    try:
        return await ExportImportService(db).import_plan(
            org_id, manifest, body.target_app_id,
            record_mode=(body.record_mode or "merge").strip().lower(),
        )
    except PikeException:
        raise
    except Exception as e:
        logger.exception("import_plan_failed", org_id=org_id, error=str(e))
        raise HTTPException(status_code=500, detail=f"Could not plan the import: {str(e)}")


# ── The org's data model, as its own versioned asset ──────────────────────────
# App bundles stopped carrying tables at 2.0. These are where the schema moves
# instead, and why the split is worth the extra step: one model, one version
# number, shared by every app in the org rather than re-asserted by each.


def _require_org_admin(current_user: User, membership: OrgMembership) -> None:
    """Publishing or exporting the model is an org-wide act — it speaks for
    every app in the org — so it needs an org role, not an app one.

    `require_org_member` hands app-only invitees a virtual "member" membership
    so they can read org context. That is not enough to put a version number on
    the whole org's schema.
    """
    if is_super_admin(current_user):
        return
    if (membership.role or "").strip().lower() not in ("admin", "owner"):
        raise ForbiddenError("You don't have permission to manage this org's data model")


def _model_filename(org_name: str | None, org_id: str, version: int | None) -> str:
    slug = slugify(org_name or "org", fallback="org")[:40]
    tag = f"v{version}" if version else "unversioned"
    return f"pike-data-model-{slug}-{org_id[:8]}-{tag}.zip"


@router.get("/orgs/{org_id}/data-model", tags=["export-import"])
async def get_data_model(
    org_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[OrgMembership, Depends(require_org_member)],
) -> dict:
    """Where this org's data model stands: its published version, the
    fingerprint it was published with, the fingerprint it has now, and whether
    those two have parted company (`drifted`).

    `drifted` is the reason both are reported. An org can sit at v7 and no
    longer be v7 — one hand-added column does it — and every comparison against
    another install is then a lie.
    """
    from app.services.data_model_service import DataModelService

    return await DataModelService(db).status(org_id)


class DataModelPublishRequest(BaseModel):
    release_notes: Optional[str] = None


@router.post("/orgs/{org_id}/data-model/publish", tags=["export-import"])
async def publish_data_model(
    org_id: str,
    body: DataModelPublishRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrgMembership, Depends(require_org_member)],
) -> dict:
    """Mint the next version from the model as it stands right now.

    Deliberately explicit rather than automatic on every schema edit: a version
    is a statement that this shape is meant to be shipped, and a number that
    moved on its own every time someone added a column would say nothing.
    """
    from app.services.data_model_service import DataModelService

    _require_org_admin(current_user, membership)
    row = await DataModelService(db).publish(
        org_id, actor_id=current_user.id, release_notes=body.release_notes,
    )
    await db.commit()
    return {
        "version_number": row.version_number,
        "fingerprint": row.fingerprint,
        "published_at": row.created_at.isoformat(),
        "release_notes": row.release_notes,
    }


class DataModelExportRequest(BaseModel):
    """`record_tables` is the set of table IDs whose ROWS travel.

    Opt-in per table, and empty by default, because the two things people want
    out of a model export pull opposite ways: moving a schema between
    environments wants no rows at all, and cloning an org wants the reference
    data but rarely the transactional history. Guessing gets one of them wrong.
    """

    record_tables: list[str] = []
    include_attachments: bool = False


@router.post("/orgs/{org_id}/data-model/export", tags=["export-import"])
async def export_data_model(
    org_id: str,
    body: DataModelExportRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrgMembership, Depends(require_org_member)],
) -> Response:
    """Download the org's whole data model as a `.zip` bundle.

    The whole model, not a selection: the version number on it names the org's
    schema, and a partial export carrying that number would make the number
    mean two different things.
    """
    from app.db.routing import data_db
    from app.services.data_model_service import DataModelService
    from app.services.export_bundle import iter_file

    _require_org_admin(current_user, membership)
    org = (await db.execute(select(Org).where(Org.id == org_id))).scalar_one_or_none()
    if org is None:
        raise HTTPException(status_code=404, detail="Organization not found")

    record_db = await data_db(db, org_id)
    try:
        fh = await TableTransferService(db).export_model_zip(
            org_id,
            record_tables=set(body.record_tables or []),
            data_db=record_db,
            include_attachments=body.include_attachments,
        )
    except PikeException:
        raise
    except Exception as e:
        logger.exception("export_data_model_failed", org_id=org_id, error=str(e))
        raise HTTPException(status_code=500, detail=f"Export failed: {str(e)}")

    version = (await DataModelService(db).latest_version_number(org_id)) or None
    return StreamingResponse(
        iter_file(fh),
        media_type="application/zip",
        headers={
            "Content-Disposition":
                f'attachment; filename="{_model_filename(org.name, org_id, version)}"'
        },
    )


class DataModelPlanRequest(BaseModel):
    manifest: dict


@router.post("/orgs/{org_id}/data-model/import/plan", tags=["export-import"])
async def plan_data_model_import(
    org_id: str,
    body: DataModelPlanRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[OrgMembership, Depends(require_org_member)],
) -> dict:
    """What importing this model bundle would do, before it does it.

    Takes the MANIFEST only — the browser already has it out of the head of the
    zip — so previewing a multi-gigabyte bundle costs one small JSON POST.
    """
    try:
        return await TableTransferService(db).plan_model(org_id, body.manifest or {})
    except PikeException:
        raise
    except Exception as e:
        logger.exception("plan_data_model_failed", org_id=org_id, error=str(e))
        raise HTTPException(status_code=500, detail=f"Could not plan the import: {str(e)}")


@router.post("/orgs/{org_id}/data-model/import", tags=["export-import"])
async def import_org_data_model(
    org_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[OrgMembership, Depends(require_org_member)],
    file: UploadFile = File(...),
    record_mode: Optional[str] = Form("merge"),
) -> dict:
    """Converge this org onto the data model in the bundle.

    Org-scoped, like the model itself. Gated like creating a table on the org
    Tables screen (`require_org_table_app(..., "create")`): table:create plus
    builder access in some app of the org — the rights the app-level route
    asked for — or, with no app, the org's owner/admin. Works in an org with no
    apps, which is exactly where a model arrives first.

    Converge, never drop: a table the org already has is matched by name and
    extended, a missing one is created, and nothing is removed. The thing on
    the other side of a dropped column is somebody's records.
    """
    from app.api.deps import require_org_table_app

    app_id = await require_org_table_app(db, current_user, org_id, "create")
    return await _import_data_model(db, current_user, org_id, app_id, file, record_mode)


@router.post("/apps/{app_id}/data-model/import", tags=["export-import"])
async def import_data_model(
    app_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_config_access)],
    file: UploadFile = File(...),
    record_mode: Optional[str] = Form("merge"),
) -> dict:
    """The app-scoped form of `import_org_data_model`, kept for API callers.

    Gated on the app-config permission that already gates
    `/apps/{app_id}/tables/import`; relationships it creates are stamped with
    the app.
    """
    app = (await db.execute(select(App).where(App.id == app_id))).scalar_one_or_none()
    if app is None:
        raise HTTPException(status_code=404, detail="App not found")
    # Read off the ORM object once, up front. A rollback expires `app`, so
    # touching `app.org_id` afterwards would fire a lazy refresh from inside an
    # exception handler — a `MissingGreenlet` on the async session.
    return await _import_data_model(db, current_user, app.org_id, app_id, file, record_mode)


async def _import_data_model(
    db: AsyncSession, current_user: User, org_id: str, app_id: str | None,
    file: UploadFile, record_mode: Optional[str],
) -> dict:
    from app.services.platform_settings import assert_manual_publishing_allowed
    await assert_manual_publishing_allowed(db, "import a data model bundle by hand")
    from app.db.routing import data_db, engine_for_org
    from app.services.export_bundle import open_bundle

    content = await file.read()
    try:
        opened = open_bundle(content)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    engine = await engine_for_org(db, org_id)
    service = TableTransferService(db)
    try:
        bundle = opened.as_import_bundle()
        result = await service.import_model(
            org_id,
            bundle,
            current_user.id,
            app_id=app_id,
            engine=engine,
            data_db=await data_db(db, org_id),
            record_mode=(record_mode or "merge").strip().lower(),
        )
        # The route owns the commit so the model and its version number land
        # together — see `import_model`, which deliberately does not commit.
        await db.commit()
    except PikeException:
        await db.rollback()
        # The ORM rollback is not enough on its own: the `*_safe` DDL helpers
        # commit on their own connection, so without this a half-finished
        # import leaves real tables in the org schema — and the next attempt
        # would adopt them via `CREATE TABLE IF NOT EXISTS` instead of
        # creating its own.
        await service.rollback_physical(engine)
        raise
    except Exception as e:
        await db.rollback()
        await service.rollback_physical(engine)
        logger.exception("import_data_model_unhandled_error", org_id=org_id, app_id=app_id, error=str(e))
        raise HTTPException(status_code=500, detail="Import failed — see the server log for details.")
    finally:
        opened.close()

    return {
        "org_id": org_id,
        "created": result["created"],
        "matched": result["matched"],
        "fields_added": result["fields_added"],
        "records": result["records"],
        "attachments": result["attachments"],
        "data_model_version": result["data_model_version"],
        "issues": result["issues"],
    }


class TableExportRequest(BaseModel):
    table_ids: list[str]


@router.post("/apps/{app_id}/tables/export", tags=["export-import"])
async def export_tables(
    app_id: str,
    body: TableExportRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_config_access)],
) -> Response:
    """Export one or more tables (schema + records) from `app_id` as a bundle."""
    try:
        bundle = await TableTransferService(db).export_tables(app_id, body.table_ids)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    suffix = "tables" if len(body.table_ids) > 1 else "table"
    return Response(
        content=json.dumps(bundle, indent=2, default=str),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="pike-{suffix}-{app_id[:8]}.json"'},
    )


@router.post("/apps/{app_id}/tables/import", tags=["export-import"])
async def import_tables(
    app_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_config_access)],
    file: UploadFile = File(...),
) -> dict:
    """Import a tables bundle (schema + records) into the existing app `app_id`."""
    content = await file.read()
    try:
        bundle = json.loads(content)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Invalid JSON file")

    app = (await db.execute(select(App).where(App.id == app_id))).scalar_one_or_none()
    if app is None:
        raise HTTPException(status_code=404, detail="App not found")

    try:
        created = await TableTransferService(db).import_tables(
            org_id=app.org_id, app_id=app_id, bundle=bundle, actor_id=current_user.id,
        )
    except ValueError as e:
        logger.warning("import_tables_validation_error", app_id=app_id, error=str(e))
        raise HTTPException(status_code=400, detail=str(e))
    except PikeException:
        # Already carries the status and the user-facing message — a name
        # collision the importer cannot resolve is a 409, not a server fault.
        raise
    except Exception as e:
        logger.exception("import_tables_unhandled_error", app_id=app_id, error=str(e))
        raise HTTPException(status_code=500, detail=f"Import failed: {str(e)}")

    return {"tables": created}
