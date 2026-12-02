import uuid
from sqlalchemy import Boolean, Column, ForeignKey, String, Text
from sqlalchemy.dialects.sqlite import JSON
from app.db.base import Base


class TableValidationRule(Base):
    __tablename__ = "table_validation_rules"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    table_id = Column(String, ForeignKey("tables.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String, nullable=False)
    field_name = Column(String, nullable=True)  # None = row-level rule
    # trigger: "create" | "update" | "delete" | "all"
    trigger = Column(String, nullable=False, default="all")
    # rule_type: "required" | "min_value" | "max_value" | "min_length" | "max_length" | "regex" | "unique" | "cross_field"
    rule_type = Column(String, nullable=False)
    rule_config = Column(JSON, nullable=True)
    error_message = Column(Text, nullable=False)
    is_active = Column(Boolean, nullable=False, default=True)
