"""Alembic environment for the DATA PLANE (shards). See alembic_data.ini.

Two deliberate differences from `alembic/env.py`:

* `version_table` is `alembic_version_data`, so the control history's pointer
  and this one can coexist in a database without either clobbering the other.
* `target_metadata` is None — autogenerate is OFF. `Base.metadata` describes
  *both* planes, so autogenerating here would propose creating every control
  table on the shard, which is exactly what the split exists to prevent.
  Data-plane migrations are written by hand.
"""
import os
from logging.config import fileConfig
from pathlib import Path

from sqlalchemy import engine_from_config, pool
from alembic import context

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
except ImportError:
    pass

# DATA_PLANE_URL targets one shard; without it we fall back to DATABASE_URL so
# `alembic -c alembic_data.ini history` works with no environment at all.
database_url = os.environ.get("DATA_PLANE_URL") or os.environ.get("DATABASE_URL", "")
if database_url.startswith("postgresql+asyncpg"):
    database_url = database_url.replace("postgresql+asyncpg", "postgresql+psycopg2")
    database_url = database_url.replace("?ssl=require", "?sslmode=require")
# '%%' survives ConfigParser interpolation as '%' — matters for URL-encoded
# passwords (e.g. '%40' for '@').
config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))

target_metadata = None

VERSION_TABLE = config.get_main_option("version_table", "alembic_version_data")


def run_migrations_offline() -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        version_table=VERSION_TABLE,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    # Live connection injected from the FastAPI lifespan (asyncpg), one shard
    # at a time — no psycopg2 needed on that path.
    injected = config.attributes.get("connection", None)
    if injected is not None:
        context.configure(
            connection=injected,
            target_metadata=target_metadata,
            version_table=VERSION_TABLE,
        )
        with context.begin_transaction():
            context.run_migrations()
        return

    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            version_table=VERSION_TABLE,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
