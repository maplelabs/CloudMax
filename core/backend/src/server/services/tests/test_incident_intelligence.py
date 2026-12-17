from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.dialects import postgresql

from src.server.models.api.enums import Status
from src.server.services.incident_intelligence import (
    _similar_incidents,
    _similar_runbooks,
    parse_structured_rca,
)
from src.server.services.runbook_generation import (
    _markdown_from_llm_response,
    create_runbook_proposal_from_incident,
)


def test_parse_structured_rca_accepts_json_fence_and_all_required_fields():
    rca = parse_structured_rca(
        """```json
{
  "root_cause_summary": "Connection pool {primary} exhaustion",
  "evidence_collected": ["Pool reached its configured limit"],
  "confidence_level": "High",
  "confidence_reasoning": "The logs directly show pool exhaustion.",
  "resolution_steps": ["Increase pool capacity"]
}
```"""
    )

    assert rca.root_cause_summary == "Connection pool {primary} exhaustion"
    assert rca.confidence_level == "High"
    assert rca.evidence_collected == ["Pool reached its configured limit"]
    assert rca.resolution_steps == ["Increase pool capacity"]


@pytest.mark.parametrize(
    "output",
    [
        '{"root_cause_summary":"unknown","evidence_collected":[],"confidence_level":"Certain","confidence_reasoning":"No evidence"}',
        '{"root_cause_summary":"unknown","evidence_collected":"none","confidence_level":"Low","confidence_reasoning":"No evidence"}',
        "not JSON",
    ],
)
def test_parse_structured_rca_rejects_invalid_contract(output):
    with pytest.raises(ValueError, match="required JSON schema"):
        parse_structured_rca(output)


@pytest.mark.asyncio
async def test_similar_incidents_require_successful_triage_and_valid_rca():
    result = MagicMock()
    result.all.return_value = []
    session = SimpleNamespace(execute=AsyncMock(return_value=result))

    await _similar_incidents(session, [0.1] * 1536)

    statement = session.execute.call_args.args[0]
    compiled = statement.compile(dialect=postgresql.dialect())
    sql = str(compiled).lower()
    assert "exists" in sql
    assert "triages.status" in sql
    assert "incidents.root_cause_summary" in sql
    assert "incidents.confidence_level" in sql
    assert "incidents.confidence_reasoning" in sql
    assert "incidents.rca_verified" not in sql
    assert any(
        getattr(value, "value", value)
        in (Status.SUCCESS.value, Status.SUCCESS.name)
        for value in compiled.params.values()
    )


def test_runbook_markdown_requires_exact_sections_in_order():
    markdown = "\n".join(
        f"## {section}\nContent"
        for section in (
            "Overview",
            "Symptoms",
            "Diagnosis Steps",
            "Resolution Steps",
            "Verification",
        )
    )

    assert _markdown_from_llm_response(markdown) == markdown
    wrong_order = markdown.replace(
        "## Symptoms\nContent\n## Diagnosis Steps\nContent",
        "## Diagnosis Steps\nContent\n## Symptoms\nContent",
    )
    with pytest.raises(ValueError, match="in order"):
        _markdown_from_llm_response(wrong_order)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("similarity", "expected_type"),
    [(0.8, "UPDATE"), (0.7999, "NEW")],
)
async def test_proposal_uses_eighty_percent_duplicate_threshold(
    monkeypatch, similarity, expected_type
):
    markdown = "\n".join(
        f"## {section}\nContent"
        for section in (
            "Overview",
            "Symptoms",
            "Diagnosis Steps",
            "Resolution Steps",
            "Verification",
        )
    )
    llm = SimpleNamespace(ainvoke=AsyncMock(return_value=SimpleNamespace(content=markdown)))
    monkeypatch.setattr(
        "src.server.utilities.llm_manager.get_llm_async",
        AsyncMock(return_value=llm),
    )
    monkeypatch.setattr(
        "src.server.services.incident_intelligence.embed_text",
        AsyncMock(return_value=[0.1] * 1536),
    )

    incident = SimpleNamespace(
        id=1,
        status="investigating",
        rca_verified=False,
        root_cause_summary="Connection pool exhausted",
        title="Database unavailable",
        service_name="orders",
        evidence_collected=["Pool at capacity"],
        resolution_steps=["Increase pool capacity"],
    )
    candidate = SimpleNamespace(
        id=7,
        title="Database recovery",
        content="Existing runbook",
    )
    result = MagicMock()
    result.first.return_value = (candidate, 1 - similarity)
    session = SimpleNamespace(
        get=AsyncMock(return_value=incident),
        scalars=AsyncMock(return_value=[]),
        execute=AsyncMock(return_value=result),
        scalar=AsyncMock(return_value=3),
        add=MagicMock(),
        flush=AsyncMock(),
    )

    await create_runbook_proposal_from_incident(session, incident.id)

    proposal = session.add.call_args.args[0]
    assert proposal.proposal_type == expected_type


@pytest.mark.asyncio
async def test_similar_runbooks_returns_only_matches_at_or_above_eighty_percent():
    rows = [
        SimpleNamespace(
            Runbook=SimpleNamespace(
                id=index,
                title=f"Runbook {index}",
                content="Runbook content",
            ),
            distance=distance,
        )
        for index, distance in enumerate((0.19, 0.20, 0.2001), start=1)
    ]
    result = MagicMock()
    result.all.return_value = rows
    session = SimpleNamespace(execute=AsyncMock(return_value=result))

    matches = await _similar_runbooks(session, [0.1] * 1536)

    assert [match["id"] for match in matches] == [1, 2]
    assert [match["similarity_score"] for match in matches] == [0.81, 0.8]
