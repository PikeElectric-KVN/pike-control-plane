"""reconcile_schema -- one-time DB drift repair.

Compares every SQLAlchemy ORM model against the live database and ADDS any
columns the model declares but the table is missing. This fixes the class of
bug where a broken Alembic history (the duplicate-revision-158 episode) left the
DB stamped as migrated while some ADD COLUMN steps never actually ran -- e.g.
`app_memberships.portal_only`, which 500'd every /apps/{id}/... request.

SAFE: only ever ADDs missing columns. Never drops, renames, or retypes anything.
Adds nullable columns, or NOT NULL columns WITH the model's server_default so
existing rows are valid. Idempotent -- re-running is a no-op once in sync.

Usage:
    uv run python scripts/reconcile_schema.py            # report only (dry run)
    uv run python scripts/reconcile_schema.py --apply    # actually add columns

Targets the database in settings.DATABASE_URL. To run against prod, point
DATABASE_URL at the prod DB (or run it where that env is set).
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

# Allow running as `python scripts/reconcile_schema.py` -- put the backend root
# (parent of this scripts/ dir) on the path so `import app...` resolves.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.schema import CreateColumn

from app.core.config import settings
from app.db.base import Base

# Importing every model module registers it on Base.metadata. models/__init__ is
# empty, so we import the package's modules explicitly. pkgutil walks them all so
# this never goes stale as models are added.
import importlib
import pkgutil
import app.models as models_pkg

for _m in pkgutil.iter_modules(models_pkg.__path__):
    importlib.import_module(f"app.models.{_m.name}")


def _column_ddl(dialect, table: sa.Table, column: sa.Column) -> str:
    """Render `<name> <type> [NOT NULL] [DEFAULT ...]` for an ADD COLUMN."""
    ddl = str(CreateColumn(column).compile(dialect=dialect))
    return ddl.strip()


async def main(apply: bool) -> int:
    engine = create_async_engine(settings.DATABASE_URL)
    dialect = engine.dialect

    missing: list[tuple[str, sa.Column]] = []

    async with engine.connect() as conn:
        for table in Base.metadata.sorted_tables:
            # Reflect the live columns for this table; skip tables that don't
            # exist yet (those are a migration problem, not a drift problem).
            def _inspect(sync_conn, table_name=table.name):
                insp = sa.inspect(sync_conn)
                if not insp.has_table(table_name):
                    return None
                return {c["name"] for c in insp.get_columns(table_name)}

            live_cols = await conn.run_sync(_inspect)
            if live_cols is None:
                print(f"  ! table missing entirely: {table.name} (needs a migration, skipping)")
                continue

            for column in table.columns:
                if column.name not in live_cols:
                    missing.append((table.name, column))

        if not missing:
            print("[ok] schema in sync -- no missing columns.")
            await engine.dispose()
            return 0

        print(f"Found {len(missing)} missing column(s):\n")
        for table_name, column in missing:
            ddl = _column_ddl(dialect, column.table, column)
            print(f"  {table_name}.{column.name}  ->  ALTER TABLE {table_name} ADD COLUMN {ddl}")

        if not apply:
            print("\n(dry run -- re-run with --apply to add them)")
            await engine.dispose()
            return 0

        print("\nApplying...")
        async with engine.begin() as conn:
            for table_name, column in missing:
                ddl = _column_ddl(dialect, column.table, column)
                stmt = f'ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS {ddl}'
                print(f"  + {table_name}.{column.name}")
                await conn.execute(sa.text(stmt))
        print("\n[ok] done.")

    await engine.dispose()
    return 0


if __name__ == "__main__":
    apply_flag = "--apply" in sys.argv
    raise SystemExit(asyncio.run(main(apply_flag)))
