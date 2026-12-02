from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import BaseModel


class DocumentTemplateResponse(BaseModel):
    """A .docx template in the app's template bank (the 'templates' KB).

    `id` is the kb_document id; `ref` is the pikeblob:{attachment_id} value a
    generate_document step stores as `template_ref`.
    """

    id: str
    title: str
    filename: Optional[str] = None
    ref: str
    attachment_id: str
    created_at: datetime
