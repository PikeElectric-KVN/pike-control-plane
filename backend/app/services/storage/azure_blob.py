"""Azure Blob Storage backend.

Uses the async SDK (`azure.storage.blob.aio`) for I/O and the sync
`generate_blob_sas` helper to mint short-lived read SAS URLs so the browser can
load attachments directly (the JWT can't ride on an <img> request). All azure
imports are lazy so the rest of the app imports fine even if the SDK isn't
installed.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import AsyncIterator

from app.core.logger import get_logger
from app.services.storage.base import StorageBackend, UploadResult

logger = get_logger(__name__)


def _parse_connection_string(conn: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in conn.split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip()] = v.strip()
    return out


class AzureBlobBackend(StorageBackend):
    def __init__(self, connection_string: str, container: str):
        self._conn = connection_string
        self._container = container
        parts = _parse_connection_string(connection_string)
        self._account_name = parts.get("AccountName", "")
        self._account_key = parts.get("AccountKey", "")
        suffix = parts.get("EndpointSuffix", "core.windows.net")
        proto = parts.get("DefaultEndpointsProtocol", "https")
        self._account_url = parts.get(
            "BlobEndpoint", f"{proto}://{self._account_name}.blob.{suffix}"
        ).rstrip("/")

    def _service(self):
        from azure.storage.blob.aio import BlobServiceClient
        return BlobServiceClient.from_connection_string(self._conn)

    async def upload(self, blob_key: str, data: bytes, content_type: str) -> UploadResult:
        from azure.storage.blob import ContentSettings
        from azure.core.exceptions import ResourceExistsError, ResourceNotFoundError
        settings = ContentSettings(content_type=content_type)
        async with self._service() as svc:
            container = svc.get_container_client(self._container)
            bc = container.get_blob_client(blob_key)
            try:
                await bc.upload_blob(data, overwrite=True, content_settings=settings)
            except ResourceNotFoundError:
                # First write to a not-yet-created container — create it (private,
                # no public access) and retry once. Lets an app point at a fresh
                # container name without a manual pre-create step.
                try:
                    await container.create_container()
                except ResourceExistsError:
                    pass
                await bc.upload_blob(data, overwrite=True, content_settings=settings)
        return UploadResult(blob_key=blob_key, size=len(data), content_type=content_type)

    async def download(self, blob_key: str) -> bytes:
        async with self._service() as svc:
            bc = svc.get_blob_client(self._container, blob_key)
            stream = await bc.download_blob()
            return await stream.readall()

    async def open_stream(self, blob_key: str) -> AsyncIterator[bytes]:
        # Sizes are capped on upload; a single read keeps client lifetime simple.
        data = await self.download(blob_key)
        yield data

    async def delete(self, blob_key: str) -> None:
        from azure.core.exceptions import ResourceNotFoundError
        async with self._service() as svc:
            bc = svc.get_blob_client(self._container, blob_key)
            try:
                await bc.delete_blob()
            except ResourceNotFoundError:
                pass

    def signed_url(
        self,
        blob_key: str,
        *,
        ttl_seconds: int,
        content_type: str | None = None,
        filename: str | None = None,
        disposition: str = "inline",
    ) -> str | None:
        if not self._account_key or not self._account_name:
            return None  # identity-only setups can't sign → caller proxies
        from azure.storage.blob import BlobSasPermissions, generate_blob_sas

        content_disposition = None
        if filename:
            content_disposition = f'{disposition}; filename="{filename}"'
        sas = generate_blob_sas(
            account_name=self._account_name,
            container_name=self._container,
            blob_name=blob_key,
            account_key=self._account_key,
            permission=BlobSasPermissions(read=True),
            expiry=datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds),
            content_type=content_type,
            content_disposition=content_disposition,
        )
        # blob_key may contain '/', which is valid unencoded in a path.
        return f"{self._account_url}/{self._container}/{blob_key}?{sas}"
