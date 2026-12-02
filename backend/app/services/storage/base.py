"""Storage backend interface."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import AsyncIterator


@dataclass
class UploadResult:
    blob_key: str
    size: int
    content_type: str


class StorageBackend(ABC):
    @abstractmethod
    async def upload(self, blob_key: str, data: bytes, content_type: str) -> UploadResult: ...

    @abstractmethod
    async def download(self, blob_key: str) -> bytes: ...

    @abstractmethod
    async def open_stream(self, blob_key: str) -> AsyncIterator[bytes]: ...

    @abstractmethod
    async def delete(self, blob_key: str) -> None: ...

    @abstractmethod
    def signed_url(
        self,
        blob_key: str,
        *,
        ttl_seconds: int,
        content_type: str | None = None,
        filename: str | None = None,
        disposition: str = "inline",
    ) -> str | None:
        """Return a short-lived URL the browser can GET directly, or None if this
        backend can't sign (caller falls back to the authenticated proxy)."""
        ...
