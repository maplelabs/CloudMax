"""
Real Postgres+pgvector integration test for find_runbook_matches().

Every existing test of this function (test_runbook_similarity.py) uses a mocked
session/result, which is exactly the kind of test that let a real NameError bug
slip through code review undetected (see docs/designs/unify-runbook-similarity-lookup.md
Round 7) -- a mock can't catch a bad column name, bad SQL, or a wrong pgvector
operator either. This test runs find_runbook_matches() against a real pgvector
extension and real RunbookDBModel rows to close that gap, mirroring the existing
testcontainer pattern in test_similar_incidents_index.py /
test_runbook_generation_race_conditions.py.
"""
import asyncio

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from testcontainers.postgres import PostgresContainer

from src.server.models.db import Base
from src.server.services.runbook_similarity import find_runbook_matches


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
            text("TRUNCATE TABLE runbooks RESTART IDENTITY CASCADE")
        )
        await session.commit()


def _embedding_literal(fill: float) -> str:
    return "[" + ",".join([str(fill)] * 1536) + "]"


def _orthogonal_embedding_literal() -> str:
    """A vector orthogonal to an all-constant vector (cosine distance 1.0,
    similarity 0.0) -- alternating +1/-1 sums to zero against any constant
    vector, unlike a differently-scaled constant vector, which points in the
    *same* direction (cosine similarity only depends on direction, not
    magnitude, so e.g. all-0.1s vs all-0.9s are NOT "far" by this metric)."""
    values = [1.0 if i % 2 == 0 else -1.0 for i in range(1536)]
    return "[" + ",".join(str(v) for v in values) + "]"


async def _seed_runbook(
    session: AsyncSession,
    *,
    id: int,
    title: str,
    fill: float | None = None,
    embedding_literal: str | None = None,
    is_active: bool = True,
    needs_review: bool = False,
) -> None:
    content = f"Runbook {id} content"
    if embedding_literal is None:
        embedding_literal = _embedding_literal(fill)
    await session.execute(
        text(
            "INSERT INTO runbooks "
            "(id, title, content, content_size_bytes, embedding, is_active, needs_review) "
            "VALUES (:id, :title, :content, :size, :embedding, :is_active, :needs_review)"
        ),
        {
            "id": id,
            "title": title,
            "content": content,
            "size": len(content),
            "embedding": embedding_literal,
            "is_active": is_active,
            "needs_review": needs_review,
        },
    )
    await session.commit()


@pytest.mark.asyncio
async def test_find_runbook_matches_returns_nearest_rows_from_real_pgvector(db_session):
    """Query embedding is all-0.1s. A runbook embedded identically (distance 0,
    similarity 1.0) must rank before one embedded as an orthogonal vector
    (distance 1.0, similarity 0.0, genuinely "far" in cosine-distance terms)."""
    await _seed_runbook(db_session, id=1, title="Near match", fill=0.1)
    await _seed_runbook(
        db_session, id=2, title="Far match", embedding_literal=_orthogonal_embedding_literal()
    )

    matches = await find_runbook_matches(
        db_session, [0.1] * 1536, limit=2, require_approved=True
    )

    assert [m["id"] for m in matches] == [1, 2]
    assert matches[0]["title"] == "Near match"
    assert matches[0]["content"] == "Runbook 1 content"
    assert matches[0]["similarity_score"] == pytest.approx(1.0, abs=1e-6)
    assert matches[0]["distance"] == pytest.approx(0.0, abs=1e-6)
    assert matches[1]["similarity_score"] < matches[0]["similarity_score"]


@pytest.mark.asyncio
async def test_find_runbook_matches_require_approved_true_excludes_unapproved(db_session):
    await _seed_runbook(db_session, id=1, title="Approved", fill=0.1, is_active=True, needs_review=False)
    await _seed_runbook(db_session, id=2, title="Needs review", fill=0.1, is_active=True, needs_review=True)
    await _seed_runbook(db_session, id=3, title="Inactive", fill=0.1, is_active=False, needs_review=False)

    matches = await find_runbook_matches(
        db_session, [0.1] * 1536, limit=10, require_approved=True
    )

    assert [m["id"] for m in matches] == [1]


@pytest.mark.asyncio
async def test_find_runbook_matches_require_approved_false_includes_everything(db_session):
    await _seed_runbook(db_session, id=1, title="Approved", fill=0.1, is_active=True, needs_review=False)
    await _seed_runbook(db_session, id=2, title="Needs review", fill=0.1, is_active=True, needs_review=True)
    await _seed_runbook(db_session, id=3, title="Inactive", fill=0.1, is_active=False, needs_review=False)

    matches = await find_runbook_matches(
        db_session, [0.1] * 1536, limit=10, require_approved=False
    )

    assert {m["id"] for m in matches} == {1, 2, 3}


@pytest.mark.asyncio
async def test_find_runbook_matches_excludes_null_embedding_rows(db_session):
    await _seed_runbook(db_session, id=1, title="Has embedding", fill=0.1)
    await db_session.execute(
        text(
            "INSERT INTO runbooks (id, title, content, content_size_bytes, embedding) "
            "VALUES (2, 'No embedding', 'content', 7, NULL)"
        )
    )
    await db_session.commit()

    matches = await find_runbook_matches(
        db_session, [0.1] * 1536, limit=10, require_approved=True
    )

    assert [m["id"] for m in matches] == [1]


@pytest.mark.asyncio
async def test_find_runbook_matches_respects_limit_against_real_db(db_session):
    for index in range(1, 6):
        await _seed_runbook(db_session, id=index, title=f"RB {index}", fill=0.1 * index)

    matches = await find_runbook_matches(
        db_session, [0.1] * 1536, limit=2, require_approved=True
    )

    assert len(matches) == 2
