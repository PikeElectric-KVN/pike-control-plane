import os
from logging.config import fileConfig
from pathlib import Path

from sqlalchemy import engine_from_config, pool
from alembic import context

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# Interpret the config file for Python logging.
# This line sets up loggers basically.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Load .env file so DATABASE_URL is available when running alembic from the terminal
try:
    from dotenv import load_dotenv
    env_path = Path(__file__).resolve().parent.parent / ".env"
    load_dotenv(env_path)
except ImportError:
    pass

# Convert async PostgreSQL URL to sync for Alembic CLI (psycopg2)
database_url = os.environ["DATABASE_URL"]
if database_url.startswith("postgresql+asyncpg"):
    database_url = database_url.replace("postgresql+asyncpg", "postgresql+psycopg2")
    database_url = database_url.replace("?ssl=require", "?sslmode=require")

# Escape '%' as '%%' so ConfigParser interpolation doesn't choke on
# percent-encoded characters in the URL (e.g. a URL-encoded password like %40).
# ConfigParser converts '%%' back to '%' on read, so SQLAlchemy still receives
# the correctly-encoded URL.
config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))

# Import Base and all models so Alembic can detect them
from app.db.base import Base  # noqa: F401, E402
import app.db.all_models  # noqa: F401, E402 — registers all ORM models with Base.metadata

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.

    """
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    # If a live connection was injected from the FastAPI lifespan (asyncpg),
    # use it directly — no psycopg2 needed.
    injected = config.attributes.get("connection", None)
    if injected is not None:
        context.configure(connection=injected, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()
        return

    # CLI path: build a sync engine (requires psycopg2 for PostgreSQL)
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
