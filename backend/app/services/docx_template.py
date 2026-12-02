"""Shared .docx template validation.

Used at upload time (template bank, `DocumentTemplateService`) and at run time
(the generate_document workflow action) so a template that uploads cleanly can
never fail the same checks when a workflow renders it.
"""
from __future__ import annotations

import io
import zipfile

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

MAX_TEMPLATE_BYTES = 15 * 1024 * 1024
_MAX_ZIP_ENTRIES = 2000
_MAX_UNCOMPRESSED_BYTES = 100 * 1024 * 1024


def validate_docx_template(data: bytes, *, content_type: str | None, filename: str | None) -> None:
    """Reject anything that is not a plausible, safely-sized .docx (zip-bomb
    guards: entry count + uncompressed sum). Raises ValueError."""
    looks_docx = (content_type or "").split(";")[0].strip() == DOCX_MIME or (
        filename or ""
    ).lower().endswith(".docx")
    if not looks_docx:
        raise ValueError(
            "GEN_DOC_BAD_TEMPLATE: template must be a .docx file "
            f"(got content type '{content_type}', filename '{filename}')"
        )
    if len(data) > MAX_TEMPLATE_BYTES:
        raise ValueError("GEN_DOC_BAD_TEMPLATE: template exceeds the 15MB size limit")
    buf = io.BytesIO(data)
    if not zipfile.is_zipfile(buf):
        raise ValueError("GEN_DOC_BAD_TEMPLATE: template is not a valid .docx (zip) file")
    with zipfile.ZipFile(buf) as zf:
        infos = zf.infolist()
        if len(infos) > _MAX_ZIP_ENTRIES:
            raise ValueError("GEN_DOC_BAD_TEMPLATE: template archive has too many entries")
        if sum(i.file_size for i in infos) > _MAX_UNCOMPRESSED_BYTES:
            raise ValueError("GEN_DOC_BAD_TEMPLATE: template uncompressed size is too large")
        if "word/document.xml" not in {i.filename for i in infos}:
            raise ValueError("GEN_DOC_BAD_TEMPLATE: template is missing word/document.xml")
