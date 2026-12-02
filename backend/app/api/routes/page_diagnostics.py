"""Ingest runtime errors reported by AI-built pages running in the sandbox.

The sandboxed frame is null-origin and cannot reach the API itself, so the host
app forwards what the page reported. See `services/page_diagnostics.py` for why
these are kept and how they reach the generator.
"""
from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import get_current_user, require_app_member
from app.core.logger import get_logger
from app.models.app_membership import AppMembership
from app.models.user import User
from app.schemas.page_diagnostics import PageDiagnosticsReport, PageDiagnosticsResponse
from app.services import page_diagnostics

router = APIRouter()
logger = get_logger(__name__)


@router.post("/apps/{app_id}/page-diagnostics", response_model=PageDiagnosticsResponse,
             tags=["custom-pages"])
async def report_page_diagnostics(
    app_id: str,
    data: PageDiagnosticsReport,
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
) -> PageDiagnosticsResponse:
    """Record what a generated page reported while running.

    Deliberately cheap and forgiving: this is telemetry from code the platform
    did not write, fired on a path the user is already struggling with. It
    touches no database and never fails the caller — a dropped report costs the
    next refine some context, nothing more.
    """
    kept = page_diagnostics.record(
        app_id, data.target_id, [e.model_dump() for e in data.entries],
    )
    return PageDiagnosticsResponse(accepted=kept)
