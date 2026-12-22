"""
Phase 8: race-condition hardening for `append_runbook_version` and
`create_runbook_review_proposal`.

Uses a real Postgres+pgvector testcontainer (mirrors the other services/tests/ fixtures)
since this requires actually triggering the real unique-constraint/unique-partial-index
collisions these functions guard against -- a mocked session can't reproduce that.
"""
import asyncio

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from testcontainers.postgres import PostgresContainer

from src.server.models.db import Base, RunbookDBModel
from src.server.services.runbook_generation import (
    append_runbook_version,
    create_runbook_review_proposal,
)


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
            text(
                "TRUNCATE TABLE runbook_versions, runbook_proposals, runbooks, users "
                "RESTART IDENTITY CASCADE"
            )
        )
        await session.commit()


async def _seed_user(session: AsyncSession) -> int:
    result = await session.execute(
        text(
            "INSERT INTO users (username, email, hashed_password, admin) "
            "VALUES ('alice', 'alice@example.com', 'x', false) RETURNING id"
        )
    )
    await session.commit()
    return result.scalar_one()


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


class TestAppendRunbookVersionRaceCondition:

    @pytest.mark.asyncio
    async def test_sequential_calls_increment_version_number(self, db_session):
        """Baseline (no concurrency): behavior is unchanged from before the fix."""
        from datetime import datetime, timezone

        user_id = await _seed_user(db_session)
        runbook_id = await _seed_runbook(db_session)

        v1 = await append_runbook_version(
            db_session,
            runbook_id=runbook_id,
            content="v1",
            change_summary="first",
            created_by=None,
            approved_by=user_id,
            approved_at=datetime.now(timezone.utc),
        )
        await db_session.commit()

        v2 = await append_runbook_version(
            db_session,
            runbook_id=runbook_id,
            content="v2",
            change_summary="second",
            created_by=None,
            approved_by=user_id,
            approved_at=datetime.now(timezone.utc),
        )
        await db_session.commit()

        assert v1.version_number == 1
        assert v2.version_number == 2

    @pytest.mark.asyncio
    async def test_two_concurrent_calls_produce_two_versions_no_crash(
        self, session_factory, db_session
    ):
        """
        Two near-simultaneous approvals for the same runbook (two separate sessions,
        mirroring two separate concurrent HTTP requests) must both succeed with
        distinct, sequential version numbers -- not crash with an unhandled
        IntegrityError, and not silently drop one of them.

        A plain `asyncio.gather()` of two calls isn't guaranteed to actually interleave
        at the critical point (one call's SELECT+INSERT+COMMIT can simply finish before
        the other's SELECT even starts, which would "pass" this test without ever
        exercising the retry path). To deterministically force the collision this fix
        targets, both calls are released from an `asyncio.Barrier` immediately after
        their *first* `max(version_number)` read and before their insert, guaranteeing
        both compute the same next version number and race to insert it.
        """
        from datetime import datetime, timezone

        user_id = await _seed_user(db_session)
        runbook_id = await _seed_runbook(db_session)

        barrier = asyncio.Barrier(2)

        async def _append(content: str):
            async with session_factory() as session:
                real_scalar = session.scalar
                released = False

                async def _scalar_then_sync_once(*args, **kwargs):
                    nonlocal released
                    result = await real_scalar(*args, **kwargs)
                    if not released:
                        released = True
                        await barrier.wait()
                    return result

                session.scalar = _scalar_then_sync_once

                version = await append_runbook_version(
                    session,
                    runbook_id=runbook_id,
                    content=content,
                    change_summary=content,
                    created_by=None,
                    approved_by=user_id,
                    approved_at=datetime.now(timezone.utc),
                )
                await session.commit()
                return version.version_number

        results = await asyncio.gather(
            _append("from request A"),
            _append("from request B"),
        )

        # Both succeeded, and they landed on different version numbers.
        assert sorted(results) == [1, 2]

        count = await db_session.scalar(
            text("SELECT COUNT(*) FROM runbook_versions WHERE runbook_id = :rid"),
            {"rid": runbook_id},
        )
        assert count == 2


class TestCreateRunbookReviewProposalRaceCondition:

    @pytest.mark.asyncio
    async def test_single_call_creates_proposal_and_flags_runbook(self, db_session):
        runbook_id = await _seed_runbook(db_session)
        runbook = await db_session.get(RunbookDBModel, runbook_id)

        proposal = await create_runbook_review_proposal(db_session, runbook, "stale")
        await db_session.commit()

        assert proposal is not None
        assert proposal.proposal_type == "REVIEW"
        assert proposal.runbook_id == runbook_id
        assert runbook.needs_review is True
        assert runbook.review_reason == "stale"

    @pytest.mark.asyncio
    async def test_second_call_while_one_is_pending_returns_none(self, db_session):
        """Sequential (not concurrent) duplicate-prevention: a second call for the same
        runbook while a REVIEW proposal is still pending must return None instead of
        creating a second row."""
        runbook_id = await _seed_runbook(db_session)
        runbook = await db_session.get(RunbookDBModel, runbook_id)

        first = await create_runbook_review_proposal(db_session, runbook, "first reason")
        await db_session.commit()
        assert first is not None

        second = await create_runbook_review_proposal(db_session, runbook, "second reason")
        await db_session.commit()
        assert second is None

        count = await db_session.scalar(
            text(
                "SELECT COUNT(*) FROM runbook_proposals WHERE runbook_id = :rid "
                "AND proposal_type = 'REVIEW' AND status = 'pending'"
            ),
            {"rid": runbook_id},
        )
        assert count == 1

    @pytest.mark.asyncio
    async def test_two_concurrent_calls_create_exactly_one_proposal_no_crash(
        self, session_factory, db_session
    ):
        """
        Two overlapping daily review-scan runs (or any two concurrent callers) racing
        to flag the same runbook must not both succeed and must not raise an unhandled
        IntegrityError -- exactly one proposal row should survive.
        """
        runbook_id = await _seed_runbook(db_session)

        async def _propose(reason: str):
            async with session_factory() as session:
                runbook = await session.get(RunbookDBModel, runbook_id)
                proposal = await create_runbook_review_proposal(session, runbook, reason)
                await session.commit()
                return proposal

        results = await asyncio.gather(
            _propose("reason A"),
            _propose("reason B"),
        )

        non_none = [r for r in results if r is not None]
        assert len(non_none) == 1

        count = await db_session.scalar(
            text(
                "SELECT COUNT(*) FROM runbook_proposals WHERE runbook_id = :rid "
                "AND proposal_type = 'REVIEW' AND status = 'pending'"
            ),
            {"rid": runbook_id},
        )
        assert count == 1
