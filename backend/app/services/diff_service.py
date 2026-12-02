from typing import Any

from app.core.errors import NotFoundError
from app.repositories.version_repo import AppVersionRepository
from sqlalchemy.ext.asyncio import AsyncSession


def _index_by_id(items: list[dict]) -> dict[str, dict]:
    return {item["id"]: item for item in items}


def compute_diff(snapshot_a: dict, snapshot_b: dict) -> dict[str, Any]:
    """Compare two version snapshots and return a structured diff."""
    diff: dict[str, Any] = {}

    for resource_type in ("tables", "forms", "reports", "dashboards", "data_grids", "workflows", "roles"):
        items_a = _index_by_id(snapshot_a.get(resource_type, []))
        items_b = _index_by_id(snapshot_b.get(resource_type, []))

        added = [item for id_, item in items_b.items() if id_ not in items_a]
        removed = [item for id_, item in items_a.items() if id_ not in items_b]
        modified = []

        for id_ in items_a:
            if id_ in items_b and items_a[id_] != items_b[id_]:
                modified.append({
                    "id": id_,
                    "before": items_a[id_],
                    "after": items_b[id_],
                })

        if added or removed or modified:
            diff[resource_type] = {
                "added": added,
                "removed": removed,
                "modified": modified,
            }

    return diff


class DiffService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.version_repo = AppVersionRepository(db)

    async def get_diff(self, app_id: str, from_version: int, to_version: int) -> dict[str, Any]:
        version_a = await self.version_repo.get_by_app_and_number(app_id, from_version)
        if not version_a:
            raise NotFoundError(f"Version {from_version} not found for app {app_id}")

        version_b = await self.version_repo.get_by_app_and_number(app_id, to_version)
        if not version_b:
            raise NotFoundError(f"Version {to_version} not found for app {app_id}")

        changes = compute_diff(version_a.snapshot, version_b.snapshot)
        return {
            "from_version": from_version,
            "to_version": to_version,
            "changes": changes,
        }
