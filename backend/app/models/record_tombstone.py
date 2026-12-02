import uuid
from datetime import datetime

from sqlalchemy import DateTime, Index, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class RecordTombstone(Base):
    """Append-only marker that a record was deleted, for incremental/offline sync.

    Physical user tables use a hard DELETE (unchanged), so a timestamp-based
    delta pull ("give me rows changed since T") can't see deletions. This
    control-plane table records each delete with its table_id + record_id +
    deleted_at, so offline clients syncing incrementally can drop the row from
    their cached corpus. It intentionally lives in the control plane (managed by
    Alembic) rather than adding a `deleted_at` column to every dynamically
    provisioned physical table, which would force every record read across the
    app to filter tombstones.
    """

    __tablename__ = "record_tombstones"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    table_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    record_id: Mapped[str] = mapped_column(String(36), nullable=False)
    deleted_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), default=datetime.utcnow, index=True
    )

    __table_args__ = (
        # Fast "deletions for table X since T" lookups — the exact sync query.
        Index("ix_record_tombstones_table_deleted", "table_id", "deleted_at"),
    )
