"""Migration 218's decision logic — `app.services.link_promotion.plan_promotions`.

Per-grid / per-form fill maps move onto their field only when every place that
maps the column agrees; anything ambiguous stays where it is for a person to
resolve. Pure function, so these run without a database.
"""
from __future__ import annotations

from app.services.link_promotion import FieldInfo, plan_promotions

T, C, L = "tbl-orders", "tbl-customers", "lk-status"


def _fields(**overrides) -> dict[str, FieldInfo]:
    base = {
        "f-cust": FieldInfo("f-cust", T, "customer_id", "uuid", related_table_id=C),
        "f-phone": FieldInfo("f-phone", T, "customer_phone", "text"),
        "f-email": FieldInfo("f-email", T, "customer_email", "text"),
        "f-status": FieldInfo("f-status", T, "status", "text"),
        "f-label": FieldInfo("f-label", T, "status_label", "text"),
    }
    base.update(overrides)
    return base


COLS = {T: {"customer_id", "customer_phone", "customer_email", "status", "status_label"},
        C: {"name", "phone", "email"}}


def _grid(gid: str, **cols) -> dict:
    return {"id": gid, "table_id": T, "column_overrides": cols}


def test_agreeing_grid_and_form_maps_move_onto_the_field():
    fields = _fields()
    plan = plan_promotions(
        fields=fields,
        grids=[_grid("g1", customer_id={
            "relation_field_map": [{"source": "phone", "target": "customer_phone"}],
            "relation_display_field": "name",
        })],
        form_fields=[{"id": "ff1", "field_id": "f-cust", "relation_field_map": [
            {"source": "email", "target": "f-email"},  # forms key targets by field id
        ]}],
        relationships=[], table_columns=COLS,
    )

    assert not plan.skipped
    (p,) = plan.promotions
    assert p.field_id == "f-cust"
    assert {(e["source_column"], e["target_field_name"]) for e in p.auto_populate} == {
        ("phone", "customer_phone"), ("email", "customer_email"),
    }
    assert p.link_config == {"display_field": "name"}  # native FK already says "table"
    assert plan.clear[("grid", "g1", "customer_id")] == ["relation_field_map"]
    assert plan.clear[("form_field", "ff1")] == ["relation_field_map"]


def test_a_text_column_with_a_lookup_override_becomes_a_lookup_link():
    plan = plan_promotions(
        fields=_fields(),
        grids=[_grid("g1", status={
            "field_type_override": "lookup", "lookup_id": L,
            "lookup_field_map": [{"source": "label", "target": "status_label"}],
        })],
        form_fields=[], relationships=[], table_columns=COLS,
    )
    (p,) = plan.promotions
    assert p.link_config == {"kind": "lookup", "lookup_id": L}


def test_two_grids_filling_one_column_from_different_sources_are_left_alone():
    plan = plan_promotions(
        fields=_fields(),
        grids=[
            _grid("g1", customer_id={"relation_field_map": [{"source": "phone", "target": "customer_phone"}]}),
            _grid("g2", customer_id={"relation_field_map": [{"source": "email", "target": "customer_phone"}]}),
        ],
        form_fields=[], relationships=[], table_columns=COLS,
    )
    assert not plan.promotions and not plan.clear
    assert plan.skipped[0][0] == "f-cust"


def test_grids_disagreeing_on_the_lookup_list_are_left_alone():
    plan = plan_promotions(
        fields=_fields(),
        grids=[
            _grid("g1", status={"lookup_id": "lk-a", "lookup_field_map": [{"source": "label", "target": "status_label"}]}),
            _grid("g2", status={"lookup_id": "lk-b", "lookup_field_map": [{"source": "label", "target": "status_label"}]}),
        ],
        form_fields=[], relationships=[], table_columns=COLS,
    )
    assert not plan.promotions
    assert "disagree" in plan.skipped[0][1]


def test_a_map_naming_a_missing_linked_column_is_not_promoted():
    plan = plan_promotions(
        fields=_fields(),
        grids=[_grid("g1", customer_id={"relation_field_map": [{"source": "fax", "target": "customer_phone"}]})],
        form_fields=[], relationships=[], table_columns=COLS,
    )
    assert not plan.promotions and plan.skipped


def test_hidden_map_rows_are_ignored_and_relationships_supply_the_linked_table():
    fields = _fields(**{"f-cust": FieldInfo("f-cust", T, "customer_id", "uuid")})
    plan = plan_promotions(
        fields=fields,
        grids=[_grid("g1", customer_id={"relation_field_map": [
            {"source": "phone", "target": "customer_phone"},
            {"source": "email", "target": "customer_email", "hidden": True},
        ]})],
        form_fields=[],
        relationships=[{"from_table_id": T, "to_table_id": C, "from_field_id": "f-cust", "to_field_id": None}],
        table_columns=COLS,
    )
    (p,) = plan.promotions
    assert p.link_config == {"kind": "table", "table_id": C}
    assert [e["target_field_name"] for e in p.auto_populate] == ["customer_phone"]
