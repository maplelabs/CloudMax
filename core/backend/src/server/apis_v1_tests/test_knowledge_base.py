"""
Unit tests for the Knowledge Base info endpoint (src.server.apis_v1.knowledge_base).

Uses the real test-container-backed DB session (via `client`/`db_session` fixtures)
so SQL aggregate behavior (COUNT/SUM) is exercised directly, with no external
network/service dependencies.
"""
from unittest.mock import AsyncMock

import pytest

from src.server.models.db import RunbookDBModel

pytestmark = pytest.mark.asyncio


async def _add_runbook(db_session, title, content_size_bytes):
    runbook = RunbookDBModel(
        title=title,
        content="dummy content",
        content_size_bytes=content_size_bytes,
        source_type="file",
        source_metadata={},
    )
    db_session.add(runbook)
    await db_session.commit()
    return runbook


class TestGetKnowledgeBaseInfo:
    async def test_returns_zero_counts_when_no_documents(self, client):
        response = await client.get("/v1/knowledge-base/info")

        assert response.status_code == 200
        data = response.json()
        assert data["total_documents"] == 0
        assert data["size_bytes"] == 0

    async def test_returns_counts_and_total_size_for_single_document(self, client, db_session):
        await _add_runbook(db_session, "Runbook A", 1234)

        response = await client.get("/v1/knowledge-base/info")

        assert response.status_code == 200
        data = response.json()
        assert data["total_documents"] == 1
        assert data["size_bytes"] == 1234

    async def test_sums_sizes_across_multiple_documents(self, client, db_session):
        await _add_runbook(db_session, "Runbook A", 1000)
        await _add_runbook(db_session, "Runbook B", 2500)
        await _add_runbook(db_session, "Runbook C", 500)

        response = await client.get("/v1/knowledge-base/info")

        assert response.status_code == 200
        data = response.json()
        assert data["total_documents"] == 3
        assert data["size_bytes"] == 4000

    async def test_returns_500_when_db_query_raises(self, client, db_session):
        original_execute = db_session.execute
        db_session.execute = AsyncMock(side_effect=Exception("db exploded"))
        try:
            response = await client.get("/v1/knowledge-base/info")
        finally:
            db_session.execute = original_execute

        # The global HTTP exception handler replaces the specific detail with
        # a generic message for all 5xx responses to avoid leaking internals.
        assert response.status_code == 500
        assert response.json()["detail"] == "Internal server error"

    async def test_requires_authentication(self, client):
        from src.server.web import app
        from src.server.apis_v1 import dependencies

        app.dependency_overrides.pop(dependencies.get_current_user, None)

        response = await client.get(
            "/v1/knowledge-base/info",
            headers={"Authorization": "Basic aW52YWxpZDppbnZhbGlk"},
        )

        assert response.status_code == 401
