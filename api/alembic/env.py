"""
Alembic environment — async edition.

Uses asyncio.run() so migrations run through the same async engine as the app,
avoiding the need for a separate sync connection string.
"""

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.ext.asyncio import async_engine_from_config

from src.base import Base
from src.config import settings
import src.batch.models  # noqa: F401 — registers batch tables in metadata
import src.review.models  # noqa: F401 — registers hit_decision in metadata
import src.ingestion.models  # noqa: F401 — registers SanctionEntry in metadata
import src.screening.models  # noqa: F401 — registers ScreeningLog in metadata

config = context.config

# Inject the real DB URL from pydantic-settings (overrides alembic.ini placeholder)
# "%" must be doubled: alembic.ini values go through ConfigParser interpolation,
# and a password may contain it
config.set_main_option(
    "sqlalchemy.url", settings.database_url.get_secret_value().replace("%", "%%")
)

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """Run migrations without a live DB connection (generates SQL script)."""
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: object) -> None:
    context.configure(connection=connection, target_metadata=target_metadata)  # type: ignore[arg-type]
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,  # NullPool: no connection reuse during migrations
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


def run_migrations_online() -> None:
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
