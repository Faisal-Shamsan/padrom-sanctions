"""
Shared pytest fixtures.

Design notes:
- `database_url` is session-scoped. If TEST_DATABASE_URL is set (an asyncpg DSN
  to a throwaway database), it is used directly; otherwise a Postgres 16
  testcontainer is started (needs Docker). CI uses the container.
- `db_engine` creates the schema once per session; `db_session` wraps each test
  in a transaction that is rolled back, so tests never see each other's data.
- `client` here is DB-free (health check). Packages that need the DB override
  `client` in their own conftest to inject `db_session`.
"""

import os
from collections.abc import AsyncGenerator, Iterator

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import ENUM as PgENUM
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

import src.batch.models  # noqa: F401 — registers models in metadata
import src.ingestion.models  # noqa: F401
import src.review.models  # noqa: F401
import src.screening.models  # noqa: F401
from src.base import Base
from src.main import app


@pytest.fixture(scope="session")
def database_url() -> Iterator[str]:
    """asyncpg DSN for the test database (env override or testcontainer)."""
    override = os.environ.get("TEST_DATABASE_URL")
    if override:
        yield override
        return

    from testcontainers.postgres import PostgresContainer

    with PostgresContainer("postgres:16-alpine") as pg:
        yield pg.get_connection_url().replace(
            "postgresql+psycopg2://", "postgresql+asyncpg://"
        )


@pytest_asyncio.fixture(scope="session")
async def db_engine(database_url: str) -> AsyncGenerator[AsyncEngine, None]:
    engine = create_async_engine(database_url, echo=False, poolclass=NullPool)
    async with engine.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
        await conn.run_sync(
            lambda c: PgENUM("POTENTIAL_MATCH", "NO_MATCH", name="matchresult").create(
                c, checkfirst=True
            )
        )
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def db_session(db_engine: AsyncEngine) -> AsyncGenerator[AsyncSession, None]:
    async with db_engine.connect() as conn:
        await conn.begin()
        session = AsyncSession(
            bind=conn,
            join_transaction_mode="create_savepoint",
            expire_on_commit=False,
        )
        yield session
        await session.close()
        await conn.rollback()


@pytest.fixture
async def client() -> AsyncGenerator[AsyncClient, None]:
    """Async HTTP client wired directly to the FastAPI ASGI app (no network)."""
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as ac:
        yield ac
