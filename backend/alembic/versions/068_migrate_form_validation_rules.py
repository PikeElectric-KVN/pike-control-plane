"""migrate FormField.validation_rules into TableValidationRule

Form-field rules used a 5-type frontend-only contract ({type, value, message}).
Table validation rules are 9 types, backend-enforced with a richer rule_config.
This migration moves form rules into table rules so there's one source of truth.

Mapping:
  form min_length  → rule_type=min_length, rule_config={'min': int(value)}
  form max_length  → rule_type=max_length, rule_config={'max': int(value)}
  form min         → rule_type=min_value,  rule_config={'min': float(value)}
  form max         → rule_type=max_value,  rule_config={'max': float(value)}
  form regex       → rule_type=regex,      rule_config={'pattern': value}

Idempotent: skips inserting if a rule with the same
(table_id, field_name, rule_type) already exists.

Revision ID: 068
Revises: 066
"""
from __future__ import annotations
import json
import uuid as _uuid
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "068"
down_revision: Union[str, None] = "066"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_FORM_TO_TABLE = {
    "min_length": ("min_length", "min"),
    "max_length": ("max_length", "max"),
    "min": ("min_value", "min"),
    "max": ("max_value", "max"),
    "regex": ("regex", "pattern"),
}


def _coerce(value):
    """form rules store value as string; widen to int/float when sensible."""
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        try:
            return int(value)
        except (TypeError, ValueError):
            try:
                return float(value)
            except (TypeError, ValueError):
                return value
    return value


def upgrade() -> None:
    bind = op.get_bind()

    # Fetch every form field that has any validation rules
    rows = bind.execute(sa.text("""
        SELECT ff.id, ff.form_id, ff.field_id, ff.validation_rules,
               f.table_id, fld.name AS field_name
          FROM form_fields ff
          JOIN forms f ON ff.form_id = f.id
          JOIN fields fld ON ff.field_id = fld.id
         WHERE ff.validation_rules IS NOT NULL
    """)).fetchall()

    inserted = 0
    skipped = 0
    cleared_form_field_ids: list[str] = []

    for row in rows:
        ff_id = row[0]
        rules_raw = row[3]
        table_id = row[4]
        field_name = row[5]

        # validation_rules may come back as list (PG JSON) or string (SQLite)
        if isinstance(rules_raw, str):
            try:
                rules_list = json.loads(rules_raw)
            except (TypeError, ValueError):
                continue
        else:
            rules_list = rules_raw or []

        if not isinstance(rules_list, list) or not rules_list:
            continue

        for rule in rules_list:
            if not isinstance(rule, dict):
                continue
            form_type = rule.get("type")
            mapped = _FORM_TO_TABLE.get(form_type)
            if not mapped:
                continue
            new_type, cfg_key = mapped
            cfg_value = _coerce(rule.get("value"))
            rule_config = json.dumps({cfg_key: cfg_value})
            error_message = rule.get("message") or f"{field_name} failed {new_type}"

            # Idempotency: skip if a rule with the same
            # (table_id, field_name, rule_type) already exists.
            existing = bind.execute(
                sa.text("""
                    SELECT 1 FROM table_validation_rules
                     WHERE table_id = :tid
                       AND field_name = :fn
                       AND rule_type = :rt
                     LIMIT 1
                """),
                {"tid": table_id, "fn": field_name, "rt": new_type},
            ).first()
            if existing:
                skipped += 1
                continue

            bind.execute(
                sa.text("""
                    INSERT INTO table_validation_rules
                        (id, table_id, name, field_name, trigger,
                         rule_type, rule_config, error_message, is_active)
                    VALUES
                        (:id, :tid, :name, :fn, 'all',
                         :rt, CAST(:cfg AS JSON), :msg, true)
                """),
                {
                    "id": str(_uuid.uuid4()),
                    "tid": table_id,
                    "name": f"{field_name}.{new_type}",
                    "fn": field_name,
                    "rt": new_type,
                    "cfg": rule_config,
                    "msg": error_message,
                },
            )
            inserted += 1

        cleared_form_field_ids.append(ff_id)

    # Null out the JSON column on form_fields whose rules were processed,
    # so the frontend stops authoring there. The column itself is kept for
    # one release cycle for safe rollback.
    if cleared_form_field_ids:
        bind.execute(
            sa.text("UPDATE form_fields SET validation_rules = NULL WHERE id = ANY(:ids)"),
            {"ids": cleared_form_field_ids},
        )

    print(f"068_migrate_form_validation_rules: inserted={inserted} skipped={skipped} cleared_form_fields={len(cleared_form_field_ids)}")


def downgrade() -> None:
    # Cannot reliably reconstruct the original JSON shape, but we can remove
    # the rows the upgrade likely inserted. Match by name pattern '<field>.<rule>'
    # which is unique to this migration.
    bind = op.get_bind()
    bind.execute(sa.text("""
        DELETE FROM table_validation_rules
         WHERE name LIKE '%.min_length'
            OR name LIKE '%.max_length'
            OR name LIKE '%.min_value'
            OR name LIKE '%.max_value'
            OR name LIKE '%.regex'
    """))
