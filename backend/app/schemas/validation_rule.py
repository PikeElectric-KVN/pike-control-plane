from typing import Any, Literal
from pydantic import BaseModel


TriggerType = Literal["create", "update", "delete", "all"]
RuleType = Literal[
    "required", "min_value", "max_value", "min_length", "max_length",
    "regex", "unique", "cross_field", "custom_sql",
]


class ValidationRuleCreate(BaseModel):
    name: str
    field_name: str | None = None
    trigger: TriggerType = "all"
    rule_type: RuleType
    rule_config: dict[str, Any] | None = None
    error_message: str
    is_active: bool = True


class ValidationRuleUpdate(BaseModel):
    name: str | None = None
    field_name: str | None = None
    trigger: TriggerType | None = None
    rule_type: RuleType | None = None
    rule_config: dict[str, Any] | None = None
    error_message: str | None = None
    is_active: bool | None = None


class ValidationRuleResponse(BaseModel):
    id: str
    table_id: str
    name: str
    field_name: str | None
    trigger: str
    rule_type: str
    rule_config: dict[str, Any] | None
    error_message: str
    is_active: bool

    model_config = {"from_attributes": True}
