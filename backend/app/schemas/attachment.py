from __future__ import annotations

from pydantic import BaseModel


class AttachmentResponse(BaseModel):
    id: str
    ref: str           # pikeblob:{id} — the value to store in the record cell
    filename: str
    content_type: str
    size: int
    is_svg: bool
    url: str           # freshly-signed display URL (SAS or proxy)


class AttachmentUrlResponse(BaseModel):
    url: str
    filename: str
    content_type: str
    expires_in: int    # seconds (0 for proxy URLs that don't expire)
