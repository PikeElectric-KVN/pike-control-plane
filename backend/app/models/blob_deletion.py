import uuid
from datetime import datetime

from sqlalchemy import DateTime, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class BlobDeletionJob(Base):
    """Outbox row for deleting an Azure blob after its attachments row is gone.

    Inserted in the same transaction that deletes the attachment row, so a
    rollback cancels the blob delete and a commit guarantees it eventually
    happens (the sweeper in blob_cleanup_service retries with backoff). This is
    the only safe ordering: deleting the blob inline would run inside an
    uncommitted transaction — a later rollback restores rows whose bytes are
    already gone.

    Backend resolution is SNAPSHOTTED at enqueue time because the storing
    app's azure_blob integration row dies with the app (FK CASCADE): resolving
    lazily after an app delete would silently fall back to the platform
    container and "successfully" delete nothing.
    """

    __tablename__ = "blob_deletion_queue"
    __table_args__ = (
        # Drives the sweeper's claim query.
        Index("ix_blob_deletion_queue_claim", "status", "next_attempt_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    # The STORING app (blob lives in its container). No FK — rows enqueued by
    # an app delete must survive the apps CASCADE. Observability only.
    app_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    blob_key: Mapped[str] = mapped_column(String(512), nullable=False)
    # 'integration' = delete via the snapshotted per-app azure_blob config;
    # 'platform'    = resolve PLATFORM_AZURE_STORAGE_* from settings at sweep
    #                 time (stays valid across platform credential rotation).
    backend_source: Mapped[str] = mapped_column(String(16), nullable=False, default="platform")
    # Verbatim ciphertext copy of app_integrations.encrypted_value — same key,
    # same store, so no security regression; decrypted only at sweep time.
    encrypted_connection_string: Mapped[str | None] = mapped_column(Text, nullable=True)
    container: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # 'pending' | 'failed'. Terminal 'failed' rows are kept — they are the only
    # remaining pointer to the orphaned blob; re-arm by resetting to 'pending'.
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow)
