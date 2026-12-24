"""
End-to-end real-DB regression test for the original bug this whole design
exists to fix: the "Similar Approved Runbooks" panel (apis_v1/incidents.py ->
get_similar_resources_for_incident()) returning empty for alerts 1, 2, 3 even
though matching approved runbooks existed.

Every other test added across this review (test_runbook_similarity_real_db.py,
test_update_incident_rca_real_db.py, test_below_min_similarity_match_is_excluded...)
verifies one piece of the fix in isolation. None of them reproduce the actual
reported symptom end-to-end: a sparse pre-RCA embedding that fails to match a
runbook, followed by the Step 5 re-embed, followed by the exact function the
panel API calls, against a real pgvector-backed Postgres. This test does that,
mirroring the existing testcontainer pattern in test_similar_incidents_index.py.
"""
import asyncio

import pytest
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession

from src.server.models.db import Base, IncidentDBModel
from src.server.services.incident_intelligence import (
    StructuredRCA,
    get_similar_resources_for_incident,
    update_incident_rca,
)


@pytest.fixture(scope="session")
def event_loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest_asyncio.fixture
async def engine():
    from testcontainers.postgres import PostgresContainer

    with PostgresContainer("pgvector/pgvector:pg15", driver="psycopg2") as postgres:
        sync_url = postgres.get_connection_url()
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
            text("TRUNCATE TABLE runbooks, incidents RESTART IDENTITY CASCADE")
        )
        await session.commit()


def _alternating_embedding_literal() -> str:
    """Direction A: used for both the runbook and the post-RCA re-embed, so
    they end up identical in direction (cosine similarity 1.0) after the fix."""
    values = [1.0 if i % 2 == 0 else -1.0 for i in range(1536)]
    return "[" + ",".join(str(v) for v in values) + "]"


def _block_pattern_embedding_literal() -> str:
    """Direction B: a stand-in for the sparse pre-RCA alert-label embedding.
    Mathematically orthogonal (cosine similarity 0.0, verified by hand) to
    direction A -- i.e. genuinely "far" from the runbook, not just a
    differently-scaled copy of the same direction (see Round 9's note on why
    that distinction matters for pgvector cosine distance)."""
    values = [1.0 if (i // 2) % 2 == 0 else -1.0 for i in range(1536)]
    return "[" + ",".join(str(v) for v in values) + "]"


async def _seed_incident_with_sparse_embedding(session: AsyncSession) -> int:
    await session.execute(
        text(
            "INSERT INTO incidents (id, service_name, title, status, embedding) "
            "VALUES (1, 'orders', 'Database unavailable', 'investigating', :embedding)"
        ),
        {"embedding": _block_pattern_embedding_literal()},
    )
    await session.commit()
    return 1


async def _seed_approved_runbook(session: AsyncSession) -> None:
    content = "Investigate connection pool exhaustion: check pool metrics, scale pool size."
    await session.execute(
        text(
            "INSERT INTO runbooks "
            "(id, title, content, content_size_bytes, embedding, is_active, needs_review) "
            "VALUES (1, 'Connection Pool Exhaustion Runbook', :content, :size, :embedding, true, false)"
        ),
        {
            "content": content,
            "size": len(content),
            "embedding": _alternating_embedding_literal(),
        },
    )
    await session.commit()


@pytest.mark.asyncio
async def test_panel_finds_nothing_before_rca_reembed_but_finds_runbook_after(
    db_session, session_factory, monkeypatch
):
    """Reproduces the exact reported bug and proves the fix:

    1. BEFORE the fix's Step 5 re-embed runs, the incident only has its sparse
       pre-RCA embedding. Calling the exact panel function the API uses
       (get_similar_resources_for_incident) against the real approved runbook
       finds NOTHING, because the sparse embedding and the runbook's
       RCA-like embedding are far apart in vector space -- this is the
       original "could not find similar approved runbooks" symptom.
    2. AFTER update_incident_rca() re-embeds the incident using richer RCA
       text (Step 5 of this design), calling the same panel function again
       NOW finds the approved runbook, because the incident's embedding has
       moved to be close to the runbook's.
    """
    incident_id = await _seed_incident_with_sparse_embedding(db_session)
    await _seed_approved_runbook(db_session)

    # Step A: before re-embed, confirm the panel finds nothing (the bug).
    incident_before = await db_session.scalar(
        select(IncidentDBModel).where(IncidentDBModel.id == incident_id)
    )
    _similar_incidents_before, similar_runbooks_before = (
        await get_similar_resources_for_incident(db_session, incident_before)
    )
    assert similar_runbooks_before == []

    # Step B: run the real re-embed with only the embedding provider mocked
    # (no network/API call needed to prove persistence + lookup correctness).
    async def fake_embed_text(value):
        return [1.0 if i % 2 == 0 else -1.0 for i in range(1536)]  # direction A, matches the runbook

    monkeypatch.setattr(
        "src.server.services.incident_intelligence.embed_text", fake_embed_text
    )

    rca = StructuredRCA(
        root_cause_summary="Connection pool exhausted under load",
        evidence_collected=["Pool utilization at 100% in logs"],
        confidence_level="High",
        confidence_reasoning="Direct log evidence of pool exhaustion",
        resolution_steps=["Scale connection pool size"],
    )
    await update_incident_rca(db_session, incident_id, rca)
    await db_session.commit()

    # Step C: after re-embed, re-read the incident from a FRESH session (not
    # the same identity map) -- exactly as a fresh API request would -- and
    # confirm the panel now finds the approved runbook.
    async with session_factory() as fresh_session:
        incident_after = await fresh_session.scalar(
            select(IncidentDBModel).where(IncidentDBModel.id == incident_id)
        )
        _similar_incidents_after, similar_runbooks_after = (
            await get_similar_resources_for_incident(fresh_session, incident_after)
        )

    assert len(similar_runbooks_after) == 1
    assert similar_runbooks_after[0]["id"] == 1
    assert similar_runbooks_after[0]["title"] == "Connection Pool Exhaustion Runbook"
    assert similar_runbooks_after[0]["similarity_score"] >= 0.60  # RUNBOOK_DISPLAY_SIMILARITY_THRESHOLD
