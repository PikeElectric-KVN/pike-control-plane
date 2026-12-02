"""DataGrid — a configurable record-viewing surface for tables.

A DataGrid pairs a Table with optional SavedView (filters / sort / hidden
cols) and adds per-grid column overrides — display label, field-type
override (checkbox in grid, dropdown in form), width, hide, and a
"linked form" affordance that opens a specific Form when a cell is
clicked. DataGrids can be visited directly, added as widgets on a Page,
or referenced from agents/workflows that want a curated view of a table.

The Table page itself remains the schema-management surface; DataGrids
are the data-management surface.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy import JSON
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class DataGrid(Base):
    __tablename__ = "data_grids"
    __table_args__ = (
        UniqueConstraint("app_id", "name", name="uq_data_grids_app_name"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    app_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("apps.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    table_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("tables.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    # Optional default SavedView used when the grid is opened with no
    # explicit view override. NULL = use the table's `is_default` saved
    # view (Phase 1 default-view-in-published behavior).
    default_view_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("table_saved_views.id", ondelete="SET NULL"),
        nullable=True,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Per-column overrides keyed by physical field name. Shape:
    #   {
    #     "quantity": {
    #       "display_label": "Qty",
    #       "field_type_override": "checkbox",   # render as different widget
    #       "width": 120,                         # pixels
    #       "hidden": false,                      # hide regardless of saved view
    #       "linked_form_id": "<form-uuid>",      # Phase 4: open this form on cell click
    #       "sort_order": 3,                      # column position (lower = left)
    #       # PITAI-306 column mappings (lists of {source, target} column names):
    #       "lookup_field_map": [{"source": "name", "target": "emp_name"}],  # lookup col → grid col on pick
    #       "form_field_map":   [{"source": "qty",  "target": "quantity"}],  # linked-form col → grid col on save
    #     }
    #   }
    # Opaque JSON — new override keys (like the maps above) need no migration.
    column_overrides: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    # Whether the grid is editable inline (true) or read-only listing (false).
    is_editable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # How cell edits propagate to the server. Three modes:
    #   "cell"  – every cell edit commits immediately (legacy default,
    #             one PATCH per cell change).
    #   "row"   – edits within a row stage locally; the whole row commits
    #             in a single PATCH when the user moves out of it or
    #             explicitly clicks Save row.
    #   "batch" – edits never auto-commit; user clicks Save all to commit
    #             everything together. Useful for bulk-style entry.
    save_mode: Mapped[str] = mapped_column(String(16), nullable=False, default="batch")
    # Pin the leading column (and the gutters ahead of it) so a row keeps its
    # identity while the grid scrolls sideways. Off by default: it only earns
    # its keep on a grid wide enough to scroll, and it costs an opaque
    # background on the pinned cells, which mutes the row tints there.
    freeze_first_column: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
    )
    # Render the totals band under the rows — the footer where each numeric
    # column can carry a sum / average / count. Off by default: the figures
    # cover the page in memory, not the whole table, so they belong on grids
    # the author has decided they make sense for.
    show_totals_row: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow,
    )
