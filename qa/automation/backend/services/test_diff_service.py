import pytest
from app.services.diff_service import compute_diff


SNAPSHOT_V1 = {
    "tables": [
        {
            "id": "table-1",
            "name": "Customers",
            "physical_table_name": "tbl_table_1",
            "description": None,
            "fields": [
                {
                    "id": "field-1",
                    "name": "Name",
                    "field_type": "text",
                    "is_required": True,
                    "is_unique": False,
                    "is_indexed": False,
                    "formula": None,
                    "display_order": 0,
                },
            ],
        }
    ],
    "forms": [
        {
            "id": "form-1",
            "name": "Customer Form",
            "table_id": "table-1",
            "description": None,
            "is_public": False,
            "fields": [],
        }
    ],
    "reports": [],
    "dashboards": [],
    "workflows": [],
    "roles": [],
}

SNAPSHOT_V2 = {
    "tables": [
        {
            "id": "table-1",
            "name": "Customers",
            "physical_table_name": "tbl_table_1",
            "description": "Updated description",  # Changed
            "fields": [
                {
                    "id": "field-1",
                    "name": "Full Name",  # Renamed
                    "field_type": "text",
                    "is_required": True,
                    "is_unique": False,
                    "is_indexed": False,
                    "formula": None,
                    "display_order": 0,
                },
                {
                    "id": "field-2",  # New field
                    "name": "Email",
                    "field_type": "text",
                    "is_required": False,
                    "is_unique": True,
                    "is_indexed": True,
                    "formula": None,
                    "display_order": 1,
                },
            ],
        },
        {
            "id": "table-2",  # New table
            "name": "Orders",
            "physical_table_name": "tbl_table_2",
            "description": None,
            "fields": [],
        },
    ],
    "forms": [],  # Form removed
    "reports": [
        {
            "id": "report-1",  # New report
            "name": "Customer Report",
            "table_id": "table-1",
            "report_type": "table",
            "config": {},
        }
    ],
    "dashboards": [],
    "workflows": [],
    "roles": [],
}


class TestComputeDiff:
    def test_diff_identifies_added_table(self):
        diff = compute_diff(SNAPSHOT_V1, SNAPSHOT_V2)
        assert "tables" in diff
        added_ids = [t["id"] for t in diff["tables"]["added"]]
        assert "table-2" in added_ids

    def test_diff_identifies_modified_table(self):
        diff = compute_diff(SNAPSHOT_V1, SNAPSHOT_V2)
        assert "tables" in diff
        modified_ids = [m["id"] for m in diff["tables"]["modified"]]
        assert "table-1" in modified_ids

    def test_diff_shows_before_and_after_for_modified(self):
        diff = compute_diff(SNAPSHOT_V1, SNAPSHOT_V2)
        modified = {m["id"]: m for m in diff["tables"]["modified"]}
        assert "table-1" in modified
        assert modified["table-1"]["before"]["description"] is None
        assert modified["table-1"]["after"]["description"] == "Updated description"

    def test_diff_identifies_removed_form(self):
        diff = compute_diff(SNAPSHOT_V1, SNAPSHOT_V2)
        assert "forms" in diff
        removed_ids = [f["id"] for f in diff["forms"]["removed"]]
        assert "form-1" in removed_ids

    def test_diff_identifies_added_report(self):
        diff = compute_diff(SNAPSHOT_V1, SNAPSHOT_V2)
        assert "reports" in diff
        added_ids = [r["id"] for r in diff["reports"]["added"]]
        assert "report-1" in added_ids

    def test_diff_no_changes_returns_empty(self):
        diff = compute_diff(SNAPSHOT_V1, SNAPSHOT_V1)
        assert diff == {}

    def test_diff_empty_snapshots(self):
        empty = {"tables": [], "forms": [], "reports": [], "dashboards": [], "workflows": [], "roles": []}
        diff = compute_diff(empty, empty)
        assert diff == {}

    def test_diff_all_added(self):
        empty = {"tables": [], "forms": [], "reports": [], "dashboards": [], "workflows": [], "roles": []}
        diff = compute_diff(empty, SNAPSHOT_V1)
        assert "tables" in diff
        assert len(diff["tables"]["added"]) == 1
        assert diff["tables"]["added"][0]["id"] == "table-1"

    def test_diff_all_removed(self):
        empty = {"tables": [], "forms": [], "reports": [], "dashboards": [], "workflows": [], "roles": []}
        diff = compute_diff(SNAPSHOT_V1, empty)
        assert "tables" in diff
        removed_ids = [t["id"] for t in diff["tables"]["removed"]]
        assert "table-1" in removed_ids
