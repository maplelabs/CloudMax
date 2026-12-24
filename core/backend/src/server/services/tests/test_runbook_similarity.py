from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.dialects import postgresql

from src.server.services.runbook_similarity import find_runbook_matches


def _rows(*distances):
    return [
        SimpleNamespace(
            Runbook=SimpleNamespace(
                id=index,
                title=f"Runbook {index}",
                content="Runbook content",
            ),
            distance=distance,
        )
        for index, distance in enumerate(distances, start=1)
    ]


@pytest.mark.asyncio
async def test_find_runbook_matches_returns_unfiltered_nearest_rows():
    """No similarity cutoff is applied inside the function -- a very dissimilar
    row (similarity 0.1) must still come back if it's within the top `limit`
    nearest, because create_runbook_proposal_from_incident needs the raw
    nearest-match score even when it's below its own merge threshold."""
    result = MagicMock()
    result.all.return_value = _rows(0.19, 0.9)  # similarities: 0.81, 0.1
    session = SimpleNamespace(execute=AsyncMock(return_value=result))

    matches = await find_runbook_matches(session, [0.1] * 1536, limit=2)

    assert [round(m["similarity_score"], 2) for m in matches] == [0.81, 0.1]
    assert [m["distance"] for m in matches] == [0.19, 0.9]
    assert matches[0]["id"] == 1
    assert matches[0]["title"] == "Runbook 1"
    assert matches[0]["content"] == "Runbook content"


@pytest.mark.asyncio
async def test_find_runbook_matches_respects_limit():
    result = MagicMock()
    result.all.return_value = _rows(0.1, 0.2, 0.3)
    session = SimpleNamespace(execute=AsyncMock(return_value=result))

    await find_runbook_matches(session, [0.1] * 1536, limit=3)

    statement = session.execute.call_args.args[0]
    compiled = statement.compile(dialect=postgresql.dialect())
    assert compiled.params.get("param_1") == 3 or "limit" in str(compiled).lower()


@pytest.mark.asyncio
async def test_find_runbook_matches_require_approved_true_adds_filters():
    # Only inspect the WHERE clause for filter predicates -- is_active/needs_review
    # legitimately appear in the SELECT column list regardless (select(RunbookDBModel, ...)
    # pulls every mapped column), so asserting their absence from the *whole* compiled
    # statement would be a false positive. We only care that they're used as *filters*.
    result = MagicMock()
    result.all.return_value = []
    session = SimpleNamespace(execute=AsyncMock(return_value=result))

    await find_runbook_matches(session, [0.1] * 1536, limit=3, require_approved=True)

    statement = session.execute.call_args.args[0]
    compiled = str(statement.compile(dialect=postgresql.dialect())).lower()
    where_clause = compiled.split("where ", 1)[1]
    assert "is_active" in where_clause
    assert "needs_review" in where_clause


@pytest.mark.asyncio
async def test_find_runbook_matches_require_approved_false_skips_filters():
    result = MagicMock()
    result.all.return_value = []
    session = SimpleNamespace(execute=AsyncMock(return_value=result))

    await find_runbook_matches(session, [0.1] * 1536, limit=3, require_approved=False)

    statement = session.execute.call_args.args[0]
    compiled = str(statement.compile(dialect=postgresql.dialect())).lower()
    where_clause = compiled.split("where ", 1)[1]
    assert "is_active" not in where_clause
    assert "needs_review" not in where_clause
