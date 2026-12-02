"""Pluggable blob storage for file/SVG attachments.

`StorageBackend` is the interface; `AzureBlobBackend` is the only implementation
today (S3 etc. can be added later). `factory.get_storage_backend(db, app_id)`
resolves the per-app `azure_blob` integration (or platform fallback) into a
backend instance. `refs` defines the `pikeblob:` cell-reference scheme.
"""
from app.services.storage.base import StorageBackend, UploadResult
from app.services.storage.factory import get_storage_backend
from app.services.storage.refs import BLOB_PREFIX, is_blob_ref, make_blob_ref, parse_blob_ref

__all__ = [
    "StorageBackend",
    "UploadResult",
    "get_storage_backend",
    "BLOB_PREFIX",
    "is_blob_ref",
    "make_blob_ref",
    "parse_blob_ref",
]
