"""Convert raw user-uploaded attachments into Anthropic message content blocks.

Hybrid base64 / Files-API path:

  • Images / PDFs whose decoded size is ≤ 5 MB stay inline as `source.type =
    "base64"` — no extra round-trip.
  • Images / PDFs in the 5–32 MB range are uploaded via the Anthropic Files
    API (beta `files-api-2025-04-14`) and referenced by `file_id`. This is the
    only way to attach images/PDFs larger than Anthropic's 5 MB base64 cap.
  • Anything > 32 MB raises ValidationError so the caller can surface a clean
    422 instead of a 400 from Anthropic.
  • CSV/XLSX still parse to a text block and ignore the size cap; "other text-ish
    files" still inline the first 20 KB as text.
  • HTML apps (when `db`/`app_id` are given) are split and staged by
    `html_app_import`; the model gets their code plus a profile of the embedded
    data, with the rows themselves kept server-side.

`build_content_with_attachments` returns a `(content, betas)` tuple. The caller
must forward `betas` to `client.messages.create(...)` so the returned content
blocks actually work — without `files-api-2025-04-14`, `source.type="file"`
blocks are rejected.

Each attachment dict has the shape: {"name": str, "type": mime, "data": base64_str}.

**Provider awareness.** Pass `llm=` (see `app/llm`) and the two Anthropic-only
capabilities above degrade explicitly rather than failing at the API:

  • Files API (> 5 MB images/PDFs) — Azure has no equivalent, so the caller gets
    a ValidationError naming Azure and the size.
  • Native PDF blocks — on Azure, PDFs are run through Azure Document
    Intelligence (when that integration is configured) and inlined as text;
    otherwise the caller gets a ValidationError saying how to enable it.
"""
from __future__ import annotations

import base64
import csv
import io
from typing import TYPE_CHECKING, Any

from app.core.errors import ValidationError
from app.core.logger import get_logger

if TYPE_CHECKING:
    from anthropic import AsyncAnthropic

    from app.llm import LLM

logger = get_logger(__name__)

# Module-load sentinel — bump this whenever the parser logic changes so you can
# verify the running process actually loaded the new code (vs. a stale import
# from a not-quite-restarted debug session). The sentinel is logged at import
# time and again on every parser call.
_PARSER_VERSION = "2026-05-20-files-api-v2"
logger.info("attachment_parser: module loaded", version=_PARSER_VERSION)


# Anthropic's hard limit on base64-encoded image/PDF sources. The API
# measures the *encoded* payload, not the decoded file — base64 inflates
# size by ~33%, so a 4 MB image becomes ~5.3 MB base64 and gets rejected.
# We compare `len(data)` (the base64 string the SDK sends) against this,
# NOT `len(raw)`, so the upgrade-to-Files-API boundary lines up with what
# the API actually enforces. The API rejects anything larger with a 400 —
# we want a clean upgrade to the Files API at this boundary.
INLINE_BASE64_LIMIT = 5 * 1024 * 1024  # 5 MB (5,242,880 bytes) of base64 payload

# Hard cap we enforce ourselves. Anthropic's Files API tolerates larger files
# (~500 MB), but 32 MB matches their PDF processing limit and is what we
# advertise to the user.
HARD_ATTACHMENT_LIMIT = 32 * 1024 * 1024  # 32 MB

FILES_API_BETA = "files-api-2025-04-14"
PDFS_BETA = "pdfs-2024-09-25"

_IMAGE_MIMES = ("image/jpeg", "image/png", "image/gif", "image/webp")
_SPREADSHEET_MIMES = (
    "text/csv", "application/csv",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.ms-excel",
)


# Data rows shown to the model across ALL sheets of one file, so a workbook
# with many sheets costs about what one large sheet used to.
SPREADSHEET_ROW_BUDGET = 2000


def read_workbook_sheets(raw_bytes: bytes) -> list[dict]:
    """Every non-empty worksheet of an .xlsx: [{name, hidden, rows}], in workbook
    order. Blank rows are dropped and trailing blank cells trimmed.

    Reading `wb.active` (the sheet selected when the file was saved) used to be
    the whole story, so every other sheet of a workbook was silently ignored.
    """
    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), read_only=True, data_only=True)
    sheets: list[dict] = []
    try:
        for ws in wb.worksheets:
            rows: list[list[str]] = []
            for row in ws.iter_rows(values_only=True):
                cells = ["" if c is None else str(c) for c in row]
                while cells and not cells[-1].strip():
                    cells.pop()
                if any(c.strip() for c in cells):
                    rows.append(cells)
            if rows:
                sheets.append({
                    "name": ws.title,
                    "hidden": getattr(ws, "sheet_state", "visible") != "visible",
                    "rows": rows,
                })
    finally:
        wb.close()
    return sheets


def _sheet_block(label: str, rows: list[list[str]], limit: int) -> str:
    headers = rows[0]
    data_rows = rows[1:]
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(headers)
    for r in data_rows[:limit]:
        writer.writerow(r)
    shown = min(len(data_rows), limit)
    more = f" — first {shown} of {len(data_rows)} rows shown" if shown < len(data_rows) else ""
    return (
        f"{label} — {len(data_rows)} rows, {len(headers)} columns{more}\n"
        f"Column headers: {', '.join(headers)}\n\n{out.getvalue()}"
    )


def parse_spreadsheet(name: str, mime: str, raw_bytes: bytes) -> str:
    """Parse CSV or XLSX bytes into a structured text block for Claude — every
    sheet of a workbook, each labelled with its name.

    At most SPREADSHEET_ROW_BUDGET data rows in total, shared across sheets.
    """
    if mime == "text/csv" or name.lower().endswith(".csv"):
        decoded = raw_bytes.decode("utf-8", errors="replace")
        rows = [[str(c) for c in row] for row in csv.reader(io.StringIO(decoded))]
        rows = [r for r in rows if any(c.strip() for c in r)]
        if not rows:
            return f"[Uploaded spreadsheet: {name} — empty file]"
        return "[Uploaded data file: " + _sheet_block(f"{name}]", rows, SPREADSHEET_ROW_BUDGET)

    sheets = read_workbook_sheets(raw_bytes)
    if not sheets:
        return f"[Uploaded spreadsheet: {name} — empty file]"
    if len(sheets) == 1:
        return "[Uploaded data file: " + _sheet_block(
            f"{name}, sheet '{sheets[0]['name']}']", sheets[0]["rows"], SPREADSHEET_ROW_BUDGET,
        )
    per_sheet = max(50, SPREADSHEET_ROW_BUDGET // len(sheets))
    listing = ", ".join(
        f"'{sh['name']}' ({len(sh['rows']) - 1} rows{', hidden' if sh['hidden'] else ''})" for sh in sheets
    )
    parts = [
        f"[Uploaded workbook: {name} — {len(sheets)} sheets: {listing}]\n"
        "Each sheet is a separate data set. To import, call import_records_from_csv "
        "once per sheet with `sheet_name`."
    ]
    for sh in sheets:
        hidden = " (hidden sheet)" if sh["hidden"] else ""
        parts.append(f"=== Sheet '{sh['name']}'{hidden} ===\n" + _sheet_block(f"Sheet '{sh['name']}'", sh["rows"], per_sheet))
    return "\n\n".join(parts)


async def _upload_to_files_api(
    client: "AsyncAnthropic",
    *,
    name: str,
    mime: str,
    raw: bytes,
) -> str:
    """Upload bytes to the Anthropic Files API, return the file_id.

    Wrapping in a helper so the only place we name the beta header lives next
    to the only place we depend on the SDK's `client.beta.files.upload` API.
    """
    logger.info(
        "attachment_parser: uploading large attachment to Anthropic Files API",
        name=name, mime=mime, size_bytes=len(raw),
    )
    metadata = await client.beta.files.upload(
        file=(name, io.BytesIO(raw), mime),
        betas=[FILES_API_BETA],
    )
    logger.info(
        "attachment_parser: Files API upload complete",
        name=name, file_id=metadata.id, size_bytes=len(raw),
    )
    return metadata.id


async def _stage_html_app(db: Any, app_id: str, name: str, raw: bytes) -> str | None:
    """Stage an attached HTML app and return the summary the model reads in
    place of the raw file (code + dataset profiles, data rows held server-side
    — see `html_app_import`). None if it can't be staged, so the caller falls
    back to inlining the file as plain text."""
    from app.services import html_app_import
    try:
        imp, _ = await html_app_import.stage(db, app_id=app_id, name=name, raw=raw)
    except Exception as exc:
        logger.warning("attachment_parser: html app staging failed", name=name, error=str(exc))
        try:
            await db.rollback()
        except Exception:
            pass
        return None
    return html_app_import.summarize_for_model(imp)


async def build_content_with_attachments(
    text: str,
    attachments: list[dict[str, Any]] | None,
    *,
    anthropic_client: "AsyncAnthropic | None" = None,
    llm: "LLM | None" = None,
    db: Any = None,
    app_id: str | None = None,
) -> tuple[list[dict] | str, list[str]]:
    """Return `(content, betas)` — Anthropic message content + required beta tokens.

    `content` is the raw string when there are no attachments (simple-message
    case), otherwise a list of content blocks with the user prompt appended.

    `betas` is the list of Anthropic beta tokens the caller must pass to
    `client.messages.create(betas=...)` for the returned content to work
    (e.g. `["files-api-2025-04-14"]` whenever an attachment exceeded the
    inline 5 MB cap and was uploaded via the Files API). The Azure facade
    accepts and ignores them.

    Pass `llm` (plus `db`/`app_id` to enable the Document Intelligence fallback
    for PDFs) so provider limits are enforced here, with an actionable message,
    instead of surfacing as a 400 from the provider. When `llm` is omitted the
    behaviour is exactly the historical Anthropic one.

    Raises:
        ValidationError: any attachment exceeds HARD_ATTACHMENT_LIMIT (32 MB),
            or an image/PDF exceeded the inline cap and the active provider has
            no way to carry it.
    """
    if llm is not None:
        # The Files API belongs to Anthropic; on Azure there is no client to
        # upload with, which makes the >5 MB branch raise below.
        anthropic_client = llm.client if llm.supports_files_api else None
    supports_pdf = llm.supports_pdf if llm is not None else True
    provider_label = llm.label if llm is not None else "Anthropic"

    logger.info(
        "attachment_parser: build_content_with_attachments called",
        version=_PARSER_VERSION,
        count=len(attachments) if attachments else 0,
        has_client=anthropic_client is not None,
        provider=provider_label,
    )

    if not attachments:
        return text, []

    content: list[dict] = []
    betas: set[str] = set()

    for att in attachments:
        mime = (att.get("type") or "").lower()
        data = att.get("data", "")
        name = att.get("name", "file")
        name_lower = name.lower()
        try:
            raw = base64.b64decode(data)
        except Exception:
            continue

        # Anthropic's 5 MB cap is on the BASE64-ENCODED payload, not the
        # decoded file — base64 inflates by ~33%, so a 4 MB file becomes
        # ~5.3 MB on the wire and gets rejected. Compare `len(data)` (the
        # base64 string we'll actually send) against the inline limit.
        base64_bytes = len(data)

        # Per-attachment routing decision — surfaces in logs so you can see
        # exactly which branch fired (inline base64 vs Files API upload).
        logger.info(
            "attachment_parser: examining attachment",
            name=name, mime=mime, size_bytes=len(raw), base64_bytes=base64_bytes,
            over_inline_limit=base64_bytes > INLINE_BASE64_LIMIT,
        )

        if len(raw) > HARD_ATTACHMENT_LIMIT:
            raise ValidationError(
                f"Attachment '{name}' is {len(raw) / 1024 / 1024:.1f} MB — "
                f"exceeds the {HARD_ATTACHMENT_LIMIT // 1024 // 1024} MB per-file limit."
            )

        is_image = mime.startswith("image/") and mime in _IMAGE_MIMES
        is_pdf = mime == "application/pdf"

        if is_pdf and not supports_pdf:
            # No native `document` block on this provider. Azure Document
            # Intelligence can turn the PDF into text; if it isn't configured,
            # say so rather than sending a block the deployment will reject.
            extracted = None
            if db is not None and app_id:
                from app.services import document_intelligence
                extracted = await document_intelligence.try_extract(db, app_id, name, mime, raw)
            if not extracted:
                raise ValidationError(
                    f"'{name}' is a PDF, and {provider_label} chat deployments cannot read PDFs "
                    "directly. Enable Azure Document Intelligence on the 'Azure OpenAI "
                    "(embeddings)' integration so PDF text is extracted first, or attach the "
                    "content as text/CSV."
                )
            content.append({
                "type": "text",
                "text": f"[Extracted text from PDF: {name}]\n{extracted}",
            })
        elif is_image or is_pdf:
            block_type = "image" if is_image else "document"
            if base64_bytes > INLINE_BASE64_LIMIT:
                # Too big for inline base64 — must go through Files API.
                if anthropic_client is None:
                    size_mb = f"{len(raw) / 1024 / 1024:.1f}"
                    if llm is not None and not llm.supports_files_api:
                        raise ValidationError(
                            f"Attachment '{name}' is {size_mb} MB. Files larger than 5 MB need "
                            f"the Anthropic Files API, which {provider_label} does not "
                            "provide — attach a smaller file."
                        )
                    raise ValidationError(
                        f"Attachment '{name}' is {size_mb} MB; "
                        "files larger than 5 MB require the Files API but no "
                        "Anthropic client was provided to upload them."
                    )
                file_id = await _upload_to_files_api(
                    anthropic_client, name=name, mime=mime, raw=raw,
                )
                content.append({
                    "type": block_type,
                    "source": {"type": "file", "file_id": file_id},
                })
                betas.add(FILES_API_BETA)
                if is_pdf:
                    # PDFs go through the same beta gate as inline-base64 PDFs.
                    betas.add(PDFS_BETA)
            else:
                media_type = mime if is_image else "application/pdf"
                content.append({
                    "type": block_type,
                    "source": {"type": "base64", "media_type": media_type, "data": data},
                })
                if is_pdf:
                    betas.add(PDFS_BETA)
        elif (
            (mime == "text/html" or name_lower.endswith((".html", ".htm")))
            and db is not None and app_id
            and (block := await _stage_html_app(db, app_id, name, raw))
        ):
            content.append({"type": "text", "text": block})
        elif (
            mime in _SPREADSHEET_MIMES
            or name_lower.endswith(".csv")
            or name_lower.endswith(".xlsx")
            or name_lower.endswith(".xls")
        ):
            try:
                block = parse_spreadsheet(name, mime, raw)
                content.append({"type": "text", "text": block})
            except Exception as exc:
                content.append({"type": "text", "text": f"[Could not parse spreadsheet {name}: {exc}]"})
        else:
            try:
                file_text = raw.decode("utf-8", errors="replace")
                content.append({
                    "type": "text",
                    "text": f"[Reference file: {name}]\n{file_text[:20000]}",
                })
            except Exception:
                pass

    # Anthropic rejects empty text content blocks ("messages: text content
    # blocks must be non-empty"). When the user dropped a file with no
    # message, suppress the trailing text block — the attachment-derived
    # blocks already carry their intent. If nothing else ended up in the
    # content list either, fall back to a generic prompt so the request is
    # still well-formed.
    stripped = (text or "").strip()
    if stripped:
        content.append({"type": "text", "text": text})
    elif not content:
        content.append({
            "type": "text",
            "text": "Please review the attached file.",
        })
    return content, sorted(betas)
