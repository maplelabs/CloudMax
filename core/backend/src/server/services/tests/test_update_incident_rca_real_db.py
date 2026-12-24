"""
Real Postgres+pgvector integration test for update_incident_rca()'s re-embedding.

Every existing test of update_incident_rca() (test_incident_intelligence.py) uses a
SimpleNamespace stand-in for the incident, not a real ORM object backed by a real
`Vector(1536)` mapped column -- so none of them actually confirm that assigning a
plain Python list[float] to `incident.embedding` and committing round-trips
correctly through pgvector (e.g. the pgvector-sqlalchemy adapter serializes it as
expected, no silent truncation/type-coercion issue, etc.). This test closes that
gap by writing a real incident row, running the real function against a real
session, committing, and re-reading the row from a *separate* session to prove the
new embedding actually persisted -- mirrors the existing testcontainer pattern
in test_similar_incidents_index.py.
"""
import asyncio

import pytest
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from testcontainers.postgres import PostgresContainer
from unittest.mock import AsyncMock

from src.server.models.db import Base, IncidentDBModel
from src.server.services.incident_intelligence import StructuredRCA, update_incident_rca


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
async def session_factory(engine):
    return async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


@pytest_asyncio.fixture
async def db_session(session_factory):
    async with session_factory() as session:
        yield session
        await session.execute(
            text("TRUNCATE TABLE incidents RESTART IDENTITY CASCADE")
        )
        await session.commit()


def _embedding_literal(fill: float) -> str:
    return "[" + ",".join([str(fill)] * 1536) + "]"


async def _seed_incident(session: AsyncSession) -> int:
    await session.execute(
        text(
            "INSERT INTO incidents (id, service_name, title, status, embedding) "
            "VALUES (1, 'orders', 'Database unavailable', 'investigating', :embedding)"
        ),
        {"embedding": _embedding_literal(0.0)},
    )
    await session.commit()
    return 1


@pytest.mark.asyncio
async def test_update_incident_rca_reembed_persists_through_real_pgvector(
    db_session, session_factory, monkeypatch
):
    incident_id = await _seed_incident(db_session)

    new_embedding = [0.42] * 1536

    async def fake_embed_text(value):
        return new_embedding

    monkeypatch.setattr(
        "src.server.services.incident_intelligence.embed_text", fake_embed_text
    )

    rca = StructuredRCA(
        root_cause_summary="Connection pool exhausted",
        evidence_collected=["Pool at capacity"],
        confidence_level="High",
        confidence_reasoning="Logs directly show pool exhaustion",
        resolution_steps=["Increase pool size"],
    )

    await update_incident_rca(db_session, incident_id, rca)
    await db_session.commit()

    # Read back from a brand-new session/connection to prove this isn't just an
    # in-memory ORM artifact of the same session/identity map.
    async with session_factory() as fresh_session:
        reloaded = await fresh_session.scalar(
            select(IncidentDBModel).where(IncidentDBModel.id == incident_id)
        )

    assert reloaded is not None
    assert reloaded.root_cause_summary == "Connection pool exhausted"
    assert [pytest.approx(v, abs=1e-5) for v in reloaded.embedding] == [
        pytest.approx(v, abs=1e-5) for v in new_embedding
    ]
    # And not left as the original all-zero placeholder embedding.
    assert reloaded.embedding[0] != pytest.approx(0.0, abs=1e-5)
