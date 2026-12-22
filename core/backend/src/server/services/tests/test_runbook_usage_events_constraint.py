"""
Phase 6 step 2: confirm the `runbook_usage_events.event_type` CHECK constraint accepts
'investigation' (new) alongside the pre-existing 'view' and 'incident_link' values, and
still rejects anything else. Requires a real Postgres instance since CHECK constraints
are enforced by the database, not SQLAlchemy.
"""
import asyncio

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from testcontainers.postgres import PostgresContainer

from src.server.models.db import Base


@pytest.fixture(scope="session")
def event_loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest.fixture(scope="session")
def postgres_container():
    with PostgresContainer("pgvector/pgvector:pg15", driver="psycopg2") as postgres:
        yield postgres


@pytest_asyncio.fixture
async def engine(postgres_container):
    sync_url = postgres_container.get_connection_url()
    db_url = sync_url.replace("postgresql+psycopg2://", "postgresql+asyncpg://")
    db_url = db_url.replace("postgresql://", "postgresql+asyncpg://")

    engine = create_async_engine(db_url, future=True)

    async with engine.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await conn.run_sync(Base.metadata.create_all, checkfirst=True)

    yield engine

    await engine.dispose()


@pytest_asyncio.fixture
async def db_session(engine):
    async_session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with async_session() as session:
        yield session
        await session.execute(
            text("TRUNCATE TABLE runbook_usage_events, runbooks RESTART IDENTITY CASCADE")
        )
        await session.commit()


async def _seed_runbook(session: AsyncSession) -> int:
    result = await session.execute(
        text(
            "INSERT INTO runbooks "
            "(title, content, content_size_bytes, source_type, is_active, needs_review, usage_count) "
            "VALUES ('Test Runbook', 'Do the thing', 13, 'file', true, false, 0) RETURNING id"
        )
    )
    await session.commit()
    return result.scalar_one()


@pytest.mark.asyncio
@pytest.mark.parametrize("event_type", ["view", "incident_link", "investigation"])
async def test_check_constraint_accepts_all_valid_event_types(db_session, event_type):
    runbook_id = await _seed_runbook(db_session)

    await db_session.execute(
        text(
            "INSERT INTO runbook_usage_events (runbook_id, event_type) VALUES (:runbook_id, :event_type)"
        ),
        {"runbook_id": runbook_id, "event_type": event_type},
    )
    await db_session.commit()

    count = await db_session.scalar(
        text("SELECT COUNT(*) FROM runbook_usage_events WHERE event_type = :event_type"),
        {"event_type": event_type},
    )
    assert count == 1


@pytest.mark.asyncio
async def test_check_constraint_rejects_invalid_event_type(db_session):
    runbook_id = await _seed_runbook(db_session)

    with pytest.raises(IntegrityError, match="ck_runbook_usage_events_type"):
        await db_session.execute(
            text(
                "INSERT INTO runbook_usage_events (runbook_id, event_type) VALUES (:runbook_id, 'bogus')"
            ),
            {"runbook_id": runbook_id},
        )
        await db_session.commit()
    await db_session.rollback()
