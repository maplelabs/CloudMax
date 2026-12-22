"""
Phase 5 step 2: confirm the partial HNSW index (`idx_incidents_embedding_hnsw`, defined
`WHERE status = 'resolved' AND embedding IS NOT NULL`) is actually usable by Postgres's
planner for the exact statement `_similar_incidents` builds, now that the function
filters on `status == "resolved"` (step 1).

Uses a real Postgres+pgvector testcontainer (mirrors apis_v1_tests/conftest.py's setup)
since this requires the real query planner, not a mocked session.
"""
import asyncio

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from testcontainers.postgres import PostgresContainer

from src.server.models.api.enums import Status
from src.server.models.db import Base
from src.server.services.incident_intelligence import _similar_incidents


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
            text("TRUNCATE TABLE incident_alerts, incidents, triages, alerts RESTART IDENTITY CASCADE")
        )
        await session.commit()


async def _seed_one_resolved_incident_with_successful_triage(session: AsyncSession) -> None:
    """Minimal rows to satisfy every predicate in _similar_incidents' WHERE clause."""
    embedding_literal = "[" + ",".join(["0.1"] * 1536) + "]"

    await session.execute(
        text(
            "INSERT INTO alerts (id, external_id, payload, alert_name) "
            "VALUES (1, 'ext-1', '{}'::jsonb, 'Test Alert')"
        )
    )
    await session.execute(
        text(
            "INSERT INTO triages (id, alert_id, status) VALUES (1, 1, :status)"
        ),
        {"status": Status.SUCCESS.name},
    )
    await session.execute(
        text(
            "INSERT INTO incidents "
            "(id, service_name, title, status, root_cause_summary, confidence_level, "
            " confidence_reasoning, embedding, resolved_at) "
            "VALUES (1, 'orders', 'Database unavailable', 'resolved', "
            " 'Connection pool exhausted', 'High', 'Logs show pool exhaustion', "
            " :embedding, now())"
        ),
        {"embedding": embedding_literal},
    )
    await session.execute(
        text("INSERT INTO incident_alerts (incident_id, alert_id) VALUES (1, 1)")
    )
    await session.commit()


@pytest.mark.asyncio
async def test_similar_incidents_query_uses_partial_hnsw_index(db_session):
    await _seed_one_resolved_incident_with_successful_triage(db_session)

    # Build the exact statement _similar_incidents issues, then EXPLAIN it directly so we
    # can inspect the chosen plan (session.execute inside _similar_incidents only returns
    # rows, not a plan).
    from sqlalchemy import select, func
    from src.server.models.db import IncidentDBModel, TriageDBModel, IncidentAlertDBModel

    embedding = [0.1] * 1536
    distance = IncidentDBModel.embedding.cosine_distance(embedding)
    successful_triage = (
        select(TriageDBModel.id)
        .join(IncidentAlertDBModel, IncidentAlertDBModel.alert_id == TriageDBModel.alert_id)
        .where(
            IncidentAlertDBModel.incident_id == IncidentDBModel.id,
            TriageDBModel.status == Status.SUCCESS,
        )
        .exists()
    )
    stmt = (
        select(IncidentDBModel, distance.label("distance"))
        .where(
            successful_triage,
            IncidentDBModel.status == "resolved",
            func.length(func.trim(IncidentDBModel.root_cause_summary)) > 0,
            IncidentDBModel.confidence_level.in_(("High", "Medium", "Low")),
            func.length(func.trim(IncidentDBModel.confidence_reasoning)) > 0,
            IncidentDBModel.embedding.is_not(None),
        )
        .order_by(distance)
        .limit(3)
    )

    # Force the planner to prefer any applicable index over a sequential scan so the test
    # is deterministic regardless of the (tiny) seeded table's row count / cost estimates.
    await db_session.execute(text("SET LOCAL enable_seqscan = off"))
    compiled = stmt.compile(
        dialect=db_session.bind.dialect, compile_kwargs={"literal_binds": True}
    )
    explain_result = await db_session.execute(text(f"EXPLAIN {compiled}"))
    plan_lines = [row[0] for row in explain_result.all()]
    plan_text = "\n".join(plan_lines)

    assert "idx_incidents_embedding_hnsw" in plan_text, (
        f"Expected the partial HNSW index to be used, got plan:\n{plan_text}"
    )

    # Sanity check: the function itself still returns the seeded resolved incident.
    matches = await _similar_incidents(db_session, embedding)
    assert [match["id"] for match in matches] == [1]


@pytest.mark.asyncio
async def test_similar_incidents_excludes_unresolved_incident(db_session):
    """End-to-end confirmation of Phase 5 step 1: an otherwise-matching but unresolved
    incident is never returned."""
    await _seed_one_resolved_incident_with_successful_triage(db_session)
    await db_session.execute(
        text("UPDATE incidents SET status = 'investigating', resolved_at = NULL WHERE id = 1")
    )
    await db_session.commit()

    matches = await _similar_incidents(db_session, [0.1] * 1536)

    assert matches == []


@pytest.mark.asyncio
async def test_resolving_an_incident_makes_it_the_only_eligible_similar_match(db_session):
    """Phase 5 step 4: seed two incidents with near-identical embeddings (one resolved,
    one not) and confirm resolving one is what makes it eligible -- the unresolved twin,
    despite an equally good embedding match, must never be suggested."""
    embedding_a = "[" + ",".join(["0.1"] * 1536) + "]"
    embedding_b = "[" + "0.1001," + ",".join(["0.1"] * 1535) + "]"  # near-identical, not equal

    await db_session.execute(
        text(
            "INSERT INTO alerts (id, external_id, payload, alert_name) VALUES "
            "(1, 'ext-1', '{}'::jsonb, 'Test Alert 1'), "
            "(2, 'ext-2', '{}'::jsonb, 'Test Alert 2')"
        )
    )
    await db_session.execute(
        text(
            "INSERT INTO triages (id, alert_id, status) VALUES "
            "(1, 1, :status), (2, 2, :status)"
        ),
        {"status": Status.SUCCESS.name},
    )
    await db_session.execute(
        text(
            "INSERT INTO incidents "
            "(id, service_name, title, status, root_cause_summary, confidence_level, "
            " confidence_reasoning, embedding, resolved_at) "
            "VALUES "
            "(1, 'orders', 'Resolved incident', 'resolved', 'Connection pool exhausted', "
            " 'High', 'Logs show pool exhaustion', :embedding_a, now()), "
            "(2, 'orders', 'Unresolved twin incident', 'investigating', "
            " 'Connection pool exhausted', 'High', 'Logs show pool exhaustion', "
            " :embedding_b, NULL)"
        ),
        {"embedding_a": embedding_a, "embedding_b": embedding_b},
    )
    await db_session.execute(
        text(
            "INSERT INTO incident_alerts (incident_id, alert_id) VALUES (1, 1), (2, 2)"
        )
    )
    await db_session.commit()

    matches = await _similar_incidents(db_session, [0.1] * 1536)

    assert [match["id"] for match in matches] == [1]
    assert matches[0]["title"] == "Resolved incident"
