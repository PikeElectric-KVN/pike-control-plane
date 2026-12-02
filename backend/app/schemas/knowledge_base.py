from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class KnowledgeBaseCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    description: Optional[str] = None


class KnowledgeBaseResponse(BaseModel):
    id: str
    app_id: str
    name: str
    description: Optional[str] = None
    purpose: Optional[str] = None
    embedding_provider: str
    embedding_model: str
    embedding_dim: int
    document_count: int = 0
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class KbDocumentResponse(BaseModel):
    id: str
    knowledge_base_id: str
    title: str
    source_type: str
    source_filename: Optional[str] = None
    mime_type: Optional[str] = None
    status: str
    error: Optional[str] = None
    char_count: int
    chunk_count: int
    source_attachment_id: Optional[str] = None
    chunking: str = "auto"
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class AddTextRequest(BaseModel):
    title: str = Field(min_length=1, max_length=512)
    body: str = Field(min_length=1)


class KbSearchRequest(BaseModel):
    query: str = Field(min_length=1)
    top_k: int = Field(default=5, ge=1, le=20)


class KbSearchResult(BaseModel):
    content: str
    score: float
    source_title: str
    document_id: str
    knowledge_base_id: str
    chunk_index: int = 0
    # Docling chunk meta (headings, doc_items with page provenance) for
    # externally-chunked docs; None for legacy char-chunked rows.
    metadata: Optional[dict] = None
