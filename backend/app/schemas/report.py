from datetime import datetime
from typing import Any, Optional
from pydantic import BaseModel, field_validator

# Bound the AI/hand-authored page payload so a single page can't bloat the row
# or the publish snapshot. ~256 KB across html+css+js is plenty for a page.
_CUSTOM_CONTENT_MAX_CHARS = 256 * 1024
# The chat transcript (prompts + small image thumbnails) is stored alongside the
# page. Cap it separately and trim oldest turns so it can't grow unbounded.
_CHAT_HISTORY_MAX_CHARS = 512 * 1024
_CHAT_HISTORY_MAX_MESSAGES = 100


def _validate_custom_content(v: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    if v is None:
        return v
    total = 0
    for key in ("html", "css", "js"):
        val = v.get(key)
        if val is not None and not isinstance(val, str):
            raise ValueError(f"custom_content.{key} must be a string")
        total += len(val or "")
    if total > _CUSTOM_CONTENT_MAX_CHARS:
        raise ValueError(f"custom_content exceeds {_CUSTOM_CONTENT_MAX_CHARS} characters")

    history = v.get("chat_history")
    if history is not None:
        if not isinstance(history, list):
            raise ValueError("custom_content.chat_history must be a list")
        # Keep only the most recent turns, then trim by total size — oldest first
        # — so a long conversation with image thumbnails can't bloat the row.
        history = history[-_CHAT_HISTORY_MAX_MESSAGES:]
        while history and len(str(history)) > _CHAT_HISTORY_MAX_CHARS:
            history.pop(0)
        v["chat_history"] = history
    return v


class ReportCreate(BaseModel):
    name: str
    report_type: str
    config: dict[str, Any] = {}
    table_id: Optional[str] = None
    view_id: Optional[str] = None


class ReportUpdate(BaseModel):
    name: Optional[str] = None
    report_type: Optional[str] = None
    config: Optional[dict[str, Any]] = None
    table_id: Optional[str] = None
    view_id: Optional[str] = None


class ReportResponse(BaseModel):
    id: str
    app_id: str
    table_id: Optional[str] = None
    view_id: Optional[str] = None
    name: str
    report_type: str
    config: dict[str, Any]
    published_config: Optional[dict[str, Any]] = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class ReportDataResponse(BaseModel):
    columns: list[str]
    rows: list[dict[str, Any]]
    total: int


class DashboardCreate(BaseModel):
    name: str
    description: Optional[str] = None
    layout: dict[str, Any] = {}
    display_order: int = 0
    page_kind: str = "standard"  # "standard" | "custom"
    custom_content: Optional[dict[str, Any]] = None

    _check_content = field_validator("custom_content")(_validate_custom_content)


class DashboardUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    layout: Optional[dict[str, Any]] = None
    display_order: Optional[int] = None
    page_kind: Optional[str] = None
    custom_content: Optional[dict[str, Any]] = None

    _check_content = field_validator("custom_content")(_validate_custom_content)


class DashboardReorderRequest(BaseModel):
    ordered_ids: list[str]


class CustomPageAttachment(BaseModel):
    """An image (or other file) attached to a custom-page AI prompt as context.
    Mirrors the AI-chat attachment shape: base64 data with NO `data:` prefix."""
    name: str
    type: str   # MIME type, e.g. "image/png"
    data: str   # base64-encoded content (no data: prefix)


class CustomPageGenerateRequest(BaseModel):
    prompt: str
    refine: bool = False
    # Optional images/files attached to the prompt — passed to the model as
    # extra content blocks (e.g. a screenshot/mockup of the page to build).
    attachments: list[CustomPageAttachment] = []
    # Per-request output-token cap (0 = use the service default).
    max_tokens: int = 0
    # When True, return a plain-text plan of what would be built instead of
    # generating code. The frontend shows this as a consent card.
    plan_only: bool = False


class DashboardResponse(BaseModel):
    id: str
    app_id: str
    name: str
    description: Optional[str] = None
    layout: dict[str, Any]
    published_layout: Optional[dict[str, Any]] = None
    display_order: int = 0
    page_kind: str = "standard"
    custom_content: Optional[dict[str, Any]] = None
    published_custom_content: Optional[dict[str, Any]] = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}
