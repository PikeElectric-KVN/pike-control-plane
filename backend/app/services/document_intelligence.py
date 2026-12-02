"""Azure AI Document Intelligence text extraction for the Knowledge Base.

Per-app opt-in bypass of the local parsers (pypdf / python-docx / openpyxl) for
file types DI supports — scanned PDFs and images become real text instead of
garbage. The flag rides on the app's existing "azure_openai" (embeddings)
integration metadata: `document_intelligence: true`, reusing the same endpoint
and key. Called over httpx like embedding_service — no provider SDK. REST v4.0
GA flow: POST base64 to prebuilt-layout `:analyze` → 202 + Operation-Location →
poll until succeeded → `analyzeResult.content` (markdown, so tables survive
chunking).
"""
from __future__ import annotations

import asyncio
import base64
import re

import httpx

from app.core.errors import PikeException
from app.models.app_integration import AZURE_OPENAI
from app.services.integration_service import IntegrationService

API_VERSION = "2024-11-30"
_POLL_INTERVAL_S = 2.0
_POLL_TIMEOUT_S = 180.0

# File types prebuilt-layout accepts. Everything else (csv/txt/md/…) always
# uses the local extractors, flag or no flag.
_DI_EXTENSIONS = {
    "pdf", "png", "jpg", "jpeg", "tif", "tiff", "bmp", "heif",
    "docx", "xlsx", "pptx", "html",
}
_DI_MIMES = {
    "application/pdf",
    "image/png", "image/jpeg", "image/tiff", "image/bmp", "image/heif",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "text/html",
}


# prebuilt-layout markdown interleaves layout markers with the content:
# `<!-- PageBreak -->` between every page, plus `<!-- PageHeader="…" -->` /
# `<!-- PageFooter="…" -->` / `<!-- PageNumber="…" -->` per page. Running
# headers repeated on every page homogenize chunk embeddings (every chunk of a
# doc shares the same boilerplate) and can land mid-sentence across a page
# break, so chunking strips them — raw_text keeps them so page positions stay
# recoverable on reindex.
_PAGE_MARKER_RE = re.compile(
    r"[ \t]*<!--\s*Page(Break|Header|Footer|Number)\b.*?-->[ \t]*\r?\n?",
    re.DOTALL,
)


def strip_page_markers(text: str) -> tuple[str, list[int]]:
    """Remove prebuilt-layout page markers from `text`.

    Returns `(clean_text, page_starts)` where `page_starts[i]` is the offset in
    `clean_text` at which page i+2 begins (page 1 begins at offset 0), derived
    from the PageBreak markers. `page_starts` is empty for text with no page
    markers (local extractors, plain text) — callers then skip page metadata.
    """
    out: list[str] = []
    page_starts: list[int] = []
    pos = clean_len = 0
    for m in _PAGE_MARKER_RE.finditer(text or ""):
        seg = text[pos:m.start()]
        out.append(seg)
        clean_len += len(seg)
        if m.group(1) == "Break":
            page_starts.append(clean_len)
        pos = m.end()
    out.append((text or "")[pos:])
    return "".join(out), page_starts


def _di_supported(filename: str, mime: str | None) -> bool:
    ext = (filename or "").rsplit(".", 1)[-1].lower() if "." in (filename or "") else ""
    return ext in _DI_EXTENSIONS or (mime or "").lower().split(";")[0].strip() in _DI_MIMES


async def try_extract(db, app_id: str, filename: str, mime: str | None, raw_bytes: bytes) -> str | None:
    """Extract text via Document Intelligence, or return None to use local parsers.

    None means "not applicable": the app has no azure_openai integration, the
    `document_intelligence` metadata flag is off, or DI doesn't support the file
    type. Once the flag applies, any DI failure raises — an app that opted in
    must not silently fall back to worse local extraction.
    """
    if not _di_supported(filename, mime):
        return None
    integration = await IntegrationService(db).get_integration(app_id, AZURE_OPENAI)
    if not integration:
        return None
    md = integration.metadata or {}
    if not md.get("document_intelligence"):
        return None
    # Backend-only escape hatch for resources whose embeddings endpoint form
    # (…openai.azure.com) doesn't serve the /documentintelligence/ path.
    endpoint = str(md.get("document_intelligence_endpoint") or md.get("endpoint") or "").rstrip("/")
    if not endpoint:
        raise PikeException(
            code="DOCUMENT_INTELLIGENCE_NOT_CONFIGURED",
            message="Document Intelligence is enabled but the azure_openai integration has no endpoint.",
            status_code=400,
        )
    return await _analyze(endpoint, integration.key, raw_bytes)


async def _analyze(endpoint: str, api_key: str, raw_bytes: bytes) -> str:
    url = (
        f"{endpoint}/documentintelligence/documentModels/prebuilt-layout:analyze"
        f"?api-version={API_VERSION}&outputContentFormat=markdown"
    )
    headers = {"Ocp-Apim-Subscription-Key": api_key}
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(
            url, headers=headers,
            json={"base64Source": base64.b64encode(raw_bytes).decode("ascii")},
        )
        if resp.status_code != 202:
            raise PikeException(
                code="DOCUMENT_INTELLIGENCE_FAILED",
                message=f"Azure Document Intelligence error ({resp.status_code}): {resp.text[:300]}",
                status_code=502,
            )
        op_url = resp.headers.get("operation-location")
        if not op_url:
            raise PikeException(
                code="DOCUMENT_INTELLIGENCE_FAILED",
                message="Azure Document Intelligence returned 202 without an Operation-Location header.",
                status_code=502,
            )
        elapsed = 0.0
        while elapsed < _POLL_TIMEOUT_S:
            await asyncio.sleep(_POLL_INTERVAL_S)
            elapsed += _POLL_INTERVAL_S
            poll = await client.get(op_url, headers=headers)
            if poll.status_code != 200:
                raise PikeException(
                    code="DOCUMENT_INTELLIGENCE_FAILED",
                    message=f"Azure Document Intelligence poll error ({poll.status_code}): {poll.text[:300]}",
                    status_code=502,
                )
            data = poll.json()
            status = data.get("status")
            if status == "succeeded":
                return str((data.get("analyzeResult") or {}).get("content") or "")
            if status not in ("running", "notStarted"):
                error = data.get("error") or {}
                raise PikeException(
                    code="DOCUMENT_INTELLIGENCE_FAILED",
                    message=f"Azure Document Intelligence analysis {status}: "
                            f"{error.get('code', '')} {error.get('message', '')}"[:400],
                    status_code=502,
                )
    raise PikeException(
        code="DOCUMENT_INTELLIGENCE_TIMEOUT",
        message=f"Azure Document Intelligence did not finish within {int(_POLL_TIMEOUT_S)}s.",
        status_code=502,
    )
