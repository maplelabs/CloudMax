import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.dialects import postgresql

from src.server.models.api.enums import Status
from src.server.services.incident_intelligence import (
    StructuredRCA,
    _similar_incidents,
    _similar_runbooks,
    format_rca_for_display,
    format_structured_rca_as_markdown,
    parse_structured_rca,
    update_incident_rca,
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


def test_format_structured_rca_as_markdown_renders_ui_parseable_conclusion():
    rca = parse_structured_rca(
        """```json
{
  "root_cause_summary": "Memory spike from traffic",
  "evidence_collected": ["Memory increased from 112MB to 146MB", "CPU increased to 2.33%"],
  "confidence_level": "High",
  "confidence_reasoning": "Multiple consistent metrics support this",
  "resolution_steps": ["Scale service horizontally"]
}
```"""
    )

    markdown = format_structured_rca_as_markdown(rca)

    # Must contain the markers core/frontend/.../RootCauseContent.tsx parses for.
    assert "## Conclusion" in markdown
    assert "**Root Cause**: Memory spike from traffic" in markdown
    assert "**Analysis**: Multiple consistent metrics support this (Confidence: High)" in markdown
    assert "- Memory increased from 112MB to 146MB" in markdown
    assert "- Scale service horizontally" in markdown


def test_format_structured_rca_as_markdown_handles_no_evidence_or_resolution_steps():
    rca = parse_structured_rca(
        '{"root_cause_summary":"unknown","evidence_collected":[],'
        '"confidence_level":"Low","confidence_reasoning":"No concrete evidence found"}'
    )

    markdown = format_structured_rca_as_markdown(rca)

    assert "- No evidence details were recorded." in markdown
    assert "**Root Cause**: unknown" in markdown
    assert "Suggested Resolution Steps" not in markdown


def test_format_rca_for_display_reformats_structured_json_rca():
    raw = (
        '```json\n{"root_cause_summary":"DB pool exhaustion","evidence_collected":'
        '["Pool at 100%"],"confidence_level":"High","confidence_reasoning":"Clear evidence",'
        '"resolution_steps":[]}\n```'
    )

    result = format_rca_for_display(raw)

    assert "```" not in result
    assert "## Conclusion" in result
    assert "**Root Cause**: DB pool exhaustion" in result


def test_format_rca_for_display_leaves_legacy_markdown_unchanged():
    legacy_markdown = (
        "# Alert Investigation Summary\n\n## Facts Collected\n\n"
        "### Application Layer\n- **Finding**: Something happened\n\n"
        "## Conclusion\n\n**Root Cause**: Something\n**Analysis**: Because of something"
    )

    assert format_rca_for_display(legacy_markdown) == legacy_markdown


@pytest.mark.parametrize("empty_value", ["", None])
def test_format_rca_for_display_passes_through_empty_values(empty_value):
    assert format_rca_for_display(empty_value) == empty_value


@pytest.mark.asyncio
async def test_similar_incidents_require_successful_triage_and_valid_rca():
    result = MagicMock()
    result.all.return_value = []
    session = SimpleNamespace(execute=AsyncMock(return_value=result))

    await _similar_incidents(session, [0.1] * 1536)

    statement = session.execute.call_args.args[0]
    compiled = statement.compile(dialect=postgresql.dialect())
    full_sql = str(compiled).lower()
    # Only inspect the WHERE clause for filter predicates -- rca_verified legitimately
    # appears in the SELECT column list (select(IncidentDBModel, ...) pulls every mapped
    # column), so asserting its absence from the *whole* compiled statement is a false
    # positive. We only care that it is never used as a *filter*.
    where_clause = full_sql.split("where ", 1)[1]
    assert "exists" in where_clause
    assert "triages.status" in where_clause
    assert "incidents.root_cause_summary" in where_clause
    assert "incidents.confidence_level" in where_clause
    assert "incidents.confidence_reasoning" in where_clause
    assert "incidents.rca_verified" not in where_clause
    # Phase 5 step 1: resolved-only filter, required for the partial HNSW index
    # (idx_incidents_embedding_hnsw is WHERE status = 'resolved' AND embedding IS NOT NULL)
    # to actually be usable by Postgres's planner.
    assert "incidents.status = %(status_2)s" in where_clause or "incidents.status = %(status_1)s" in where_clause
    assert any(
        getattr(value, "value", value)
        in (Status.SUCCESS.value, Status.SUCCESS.name)
        for value in compiled.params.values()
    )
    assert "resolved" in compiled.params.values()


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
        source_alert_group_id=None,
    )
    candidate = SimpleNamespace(
        id=7,
        title="Database recovery",
        content="Existing runbook",
    )
    result = MagicMock()
    result.all.return_value = [
        SimpleNamespace(Runbook=candidate, distance=1 - similarity)
    ]
    session = SimpleNamespace(
        get=AsyncMock(return_value=incident),
        scalars=AsyncMock(return_value=[]),
        execute=AsyncMock(return_value=result),
        scalar=AsyncMock(return_value=3),
        add=MagicMock(),
        flush=AsyncMock(),
    )

    with patch(
        "src.server.services.incident_intelligence.get_approved_remediation_steps",
        new=AsyncMock(return_value=[]),
    ):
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


def test_similar_runbooks_match_dict_is_compatible_with_api_response_model():
    """_similar_runbooks() now goes through the shared find_runbook_matches(),
    whose dicts include a 'distance' key that the pre-refactor _similar_runbooks
    never returned (see runbook_similarity.py). apis_v1/incidents.py builds
    SimilarRunbookResponse(**item) directly from these dicts -- confirms the
    extra key doesn't break that call (Pydantic v2's default `extra='ignore'`
    silently drops it), since nothing else here exercises the real API model.
    """
    from src.server.models.api.incident_intelligence import SimilarRunbookResponse

    match = {
        "id": 1,
        "title": "Runbook 1",
        "content": "Runbook content",
        "distance": 0.19,
        "similarity_score": 0.81,
    }

    response = SimilarRunbookResponse(**match)

    assert response.model_dump() == {
        "id": 1,
        "title": "Runbook 1",
        "content": "Runbook content",
        "similarity_score": 0.81,
    }


@pytest.mark.asyncio
async def test_update_incident_rca_reembeds_with_richer_rca_text(monkeypatch):
    """Fixes the 'sparse query' half of the similar-runbooks bug: once an RCA
    exists, later similarity lookups must compare against the richer RCA text
    (title + service + root cause + evidence), not the sparse pre-investigation
    alert label the embedding was originally computed from."""
    incident = SimpleNamespace(
        id=1,
        title="Database unavailable",
        service_name="orders",
        root_cause_summary=None,
        evidence_collected=None,
        confidence_level=None,
        confidence_reasoning=None,
        resolution_steps=None,
        updated_at=None,
        embedding=[0.0] * 1536,
    )
    session = SimpleNamespace(
        get=AsyncMock(return_value=incident),
        add=MagicMock(),
    )
    rca = StructuredRCA(
        root_cause_summary="Connection pool exhausted",
        evidence_collected=["Pool at capacity", "Timeouts spiked at 10:02"],
        confidence_level="High",
        confidence_reasoning="Logs directly show pool exhaustion",
        resolution_steps=["Increase pool size"],
    )

    captured_text = {}

    async def fake_embed_text(value):
        captured_text["value"] = value
        return [0.5] * 1536

    monkeypatch.setattr(
        "src.server.services.incident_intelligence.embed_text", fake_embed_text
    )

    result = await update_incident_rca(session, incident.id, rca)

    assert result.embedding == [0.5] * 1536
    assert "Database unavailable" in captured_text["value"]
    assert "orders" in captured_text["value"]
    assert "Connection pool exhausted" in captured_text["value"]
    assert "Pool at capacity" in captured_text["value"]
    assert "Timeouts spiked at 10:02" in captured_text["value"]


@pytest.mark.asyncio
async def test_update_incident_rca_keeps_pre_rca_embedding_on_embed_failure(monkeypatch):
    """Best-effort, non-blocking re-embed: an embedding-provider failure during
    the post-RCA re-embed must not fail update_incident_rca or wipe the
    incident's existing embedding."""
    original_embedding = [0.1] * 1536
    incident = SimpleNamespace(
        id=1,
        title="Database unavailable",
        service_name="orders",
        root_cause_summary=None,
        evidence_collected=None,
        confidence_level=None,
        confidence_reasoning=None,
        resolution_steps=None,
        updated_at=None,
        embedding=original_embedding,
    )
    session = SimpleNamespace(
        get=AsyncMock(return_value=incident),
        add=MagicMock(),
    )
    rca = StructuredRCA(
        root_cause_summary="Connection pool exhausted",
        evidence_collected=["Pool at capacity"],
        confidence_level="High",
        confidence_reasoning="Logs directly show pool exhaustion",
        resolution_steps=["Increase pool size"],
    )

    async def failing_embed_text(value):
        raise RuntimeError("embedding provider down")

    monkeypatch.setattr(
        "src.server.services.incident_intelligence.embed_text", failing_embed_text
    )

    result = await update_incident_rca(session, incident.id, rca)

    assert result.embedding == original_embedding
    assert result.root_cause_summary == "Connection pool exhausted"


@pytest.mark.asyncio
async def test_get_similar_resources_for_incident_uses_display_threshold_without_crashing():
    """Regression test for a real NameError this migration introduced and this
    same review caught: RUNBOOK_DISPLAY_SIMILARITY_THRESHOLD is referenced at 5
    call sites in this module but, in the first version of this change, was
    never imported from runbook_similarity -- every one of those call sites
    (including this one, which backs the Similar Approved Runbooks panel
    directly, with no try/except around it) would raise NameError at runtime.
    No existing test caught it because every other test that exercises
    ensure_incident_for_alert/group mocks those functions out entirely. This
    test calls the real function body end-to-end (only session.execute and the
    DB rows are faked) so a missing/renamed threshold import fails loudly here.
    """
    from src.server.services.incident_intelligence import get_similar_resources_for_incident

    incident = SimpleNamespace(id=1, embedding=[0.1] * 1536)

    # First execute() call is _similar_incidents' query, second is
    # _similar_runbooks' (via find_runbook_matches) -- both return no rows,
    # which is sufficient to prove the threshold constant resolves and the
    # function completes without raising.
    empty_result = MagicMock()
    empty_result.all.return_value = []
    session = SimpleNamespace(execute=AsyncMock(return_value=empty_result))

    similar_incidents, similar_runbooks = await get_similar_resources_for_incident(
        session, incident
    )

    assert similar_incidents == []
    assert similar_runbooks == []


@pytest.mark.asyncio
async def test_get_similarity_context_for_alert_uses_display_threshold_without_swallowing_error(
    monkeypatch,
):
    """Same NameError regression as above, but for the prompt-context path --
    which wraps everything in try/except and silently returns "" on failure.
    A missing-import regression here would NOT crash, it would just silently
    degrade (every alert's prompt context goes empty) -- so this test asserts
    the actual non-empty, correctly-populated JSON content, not just absence
    of an exception, to make sure it would fail if the bug came back."""
    from src.server.services.incident_intelligence import get_similarity_context_for_alert

    alert = SimpleNamespace(id=9, alert_name="High memory usage", payload={})

    async def fake_embed_text(value):
        return [0.1] * 1536

    monkeypatch.setattr(
        "src.server.services.incident_intelligence.embed_text", fake_embed_text
    )

    runbook_row = SimpleNamespace(
        Runbook=SimpleNamespace(id=3, title="Memory Runbook", content="Restart service"),
        distance=0.1,
    )
    runbook_result = MagicMock()
    runbook_result.all.return_value = [runbook_row]
    incidents_result = MagicMock()
    incidents_result.all.return_value = []

    session = SimpleNamespace(
        execute=AsyncMock(side_effect=[incidents_result, runbook_result]),
        rollback=AsyncMock(),
    )

    context = await get_similarity_context_for_alert(session, alert)

    assert context != ""
    session.rollback.assert_not_called()
    payload = json.loads(context)
    assert payload["approved_runbooks"][0]["title"] == "Memory Runbook"


@pytest.mark.asyncio
async def test_create_runbook_proposal_guard_does_not_require_resolution():
    """Phase 3 step 1 regression test: create_runbook_proposal_from_incident's guard
    must stay root_cause_summary-only -- no status == 'resolved' / rca_verified check.
    Re-introducing that check would make the Phase 3 auto-trigger permanently ValueError
    (RCA completion always happens before resolution)."""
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
    with patch(
        "src.server.utilities.llm_manager.get_llm_async",
        new=AsyncMock(return_value=llm),
    ), patch(
        "src.server.services.incident_intelligence.embed_text",
        new=AsyncMock(return_value=[0.1] * 1536),
    ):
        result = MagicMock()
        result.first.return_value = None

        # status is explicitly NOT 'resolved' and rca_verified is explicitly False --
        # the guard must still succeed on root_cause_summary alone.
        incident = SimpleNamespace(
            id=1,
            status="open",
            rca_verified=False,
            root_cause_summary="Connection pool exhausted",
            title="Database unavailable",
            service_name="orders",
            evidence_collected=["Pool at capacity"],
            resolution_steps=["Increase pool capacity"],
            source_alert_group_id=None,
        )
        session = SimpleNamespace(
            get=AsyncMock(return_value=incident),
            scalars=AsyncMock(return_value=[]),
            execute=AsyncMock(return_value=result),
            scalar=AsyncMock(return_value=None),
            add=MagicMock(),
            flush=AsyncMock(),
        )

        with patch(
            "src.server.services.incident_intelligence.get_approved_remediation_steps",
            new=AsyncMock(return_value=[]),
        ):
            proposal = await create_runbook_proposal_from_incident(session, incident.id)

    assert proposal is not None
    session.add.assert_called_once()


@pytest.mark.asyncio
async def test_create_runbook_proposal_raises_only_when_root_cause_summary_missing():
    incident = SimpleNamespace(id=1, status="resolved", rca_verified=True, root_cause_summary=None)
    session = SimpleNamespace(get=AsyncMock(return_value=incident))

    with pytest.raises(ValueError, match="root-cause summary"):
        await create_runbook_proposal_from_incident(session, incident.id)


class TestMaybeAutoProposeRunbook:
    """Phase 3: auto-trigger a runbook proposal at RCA completion, gated only on
    confidence_level == High -- no dependency on incident resolution (spec section 3.0)."""

    @staticmethod
    def _make_session(incident, pending_proposal_id=None):
        from src.server.services import incident_intelligence as module

        session = MagicMock()

        async def fake_scalar(stmt, *args, **kwargs):
            compiled = str(stmt.compile(dialect=postgresql.dialect())).lower()
            if "incidents" in compiled and "runbook_proposals" not in compiled:
                return incident
            return pending_proposal_id

        session.scalar = AsyncMock(side_effect=fake_scalar)
        return session

    @pytest.mark.asyncio
    async def test_returns_none_when_incident_not_found(self):
        from src.server.services.incident_intelligence import maybe_auto_propose_runbook

        session = self._make_session(incident=None)
        result = await maybe_auto_propose_runbook(session, incident_id=999)

        assert result is None

    @pytest.mark.asyncio
    async def test_returns_none_when_confidence_is_medium(self):
        from src.server.services.incident_intelligence import maybe_auto_propose_runbook

        incident = SimpleNamespace(
            id=1, confidence_level="Medium", root_cause_summary="db outage",
            source_alert_group_id=None,
        )
        session = self._make_session(incident)

        with patch(
            "src.server.services.runbook_generation.create_runbook_proposal_from_incident",
            new=AsyncMock(),
        ) as mock_create:
            result = await maybe_auto_propose_runbook(session, incident_id=1)

        assert result is None
        mock_create.assert_not_called()

    @pytest.mark.asyncio
    async def test_returns_none_when_no_root_cause_summary_yet(self):
        from src.server.services.incident_intelligence import maybe_auto_propose_runbook

        incident = SimpleNamespace(
            id=1, confidence_level="High", root_cause_summary=None,
            source_alert_group_id=None,
        )
        session = self._make_session(incident)

        with patch(
            "src.server.services.runbook_generation.create_runbook_proposal_from_incident",
            new=AsyncMock(),
        ) as mock_create:
            result = await maybe_auto_propose_runbook(session, incident_id=1)

        assert result is None
        mock_create.assert_not_called()

    @pytest.mark.asyncio
    async def test_returns_none_when_pending_proposal_already_exists(self):
        """Duplicate-prevention: must not create a second pending proposal for the same
        incident, mirroring the manual endpoint's own guard."""
        from src.server.services.incident_intelligence import maybe_auto_propose_runbook

        incident = SimpleNamespace(
            id=1, confidence_level="High", root_cause_summary="db outage",
            source_alert_group_id=None,
        )
        session = self._make_session(incident, pending_proposal_id=777)

        with patch(
            "src.server.services.incident_intelligence._resolve_remediation_subject_for_incident",
            new=AsyncMock(return_value=(None, None, None)),
        ), patch(
            "src.server.services.runbook_generation.create_runbook_proposal_from_incident",
            new=AsyncMock(),
        ) as mock_create:
            result = await maybe_auto_propose_runbook(session, incident_id=1)

        assert result is None
        mock_create.assert_not_called()

    @pytest.mark.asyncio
    async def test_creates_proposal_when_high_confidence_and_no_pending_proposal(self):
        from src.server.services.incident_intelligence import maybe_auto_propose_runbook

        incident = SimpleNamespace(
            id=1, confidence_level="High", root_cause_summary="db outage",
            source_alert_group_id=None,
        )
        session = self._make_session(incident, pending_proposal_id=None)

        proposal = SimpleNamespace(id=55)
        with patch(
            "src.server.services.runbook_generation.create_runbook_proposal_from_incident",
            new=AsyncMock(return_value=proposal),
        ) as mock_create:
            result = await maybe_auto_propose_runbook(session, incident_id=1)

        mock_create.assert_awaited_once_with(session, 1, created_by=None)
        assert result is proposal

    @pytest.mark.asyncio
    async def test_two_triggers_for_same_incident_create_exactly_one_proposal(self):
        """Duplicate-prevention race test (Phase 3 step 4): two separate calls to
        maybe_auto_propose_runbook for the same incident_id (e.g. the incident-sync job
        and, later, a remediation-approval endpoint both firing) must result in exactly
        one proposal -- the second call must see the first call's now-pending proposal."""
        from src.server.services.incident_intelligence import maybe_auto_propose_runbook

        incident = SimpleNamespace(
            id=1, confidence_level="High", root_cause_summary="db outage",
            source_alert_group_id=None,
        )
        state = {"pending_proposal_id": None}

        session = MagicMock()

        async def fake_scalar(stmt, *args, **kwargs):
            compiled = str(stmt.compile(dialect=postgresql.dialect())).lower()
            if "incidents" in compiled and "runbook_proposals" not in compiled:
                return incident
            return state["pending_proposal_id"]

        session.scalar = AsyncMock(side_effect=fake_scalar)

        created_proposals = []

        async def fake_create(session, incident_id, created_by=None):
            proposal = SimpleNamespace(id=len(created_proposals) + 1)
            created_proposals.append(proposal)
            state["pending_proposal_id"] = proposal.id
            return proposal

        with patch(
            "src.server.services.incident_intelligence._resolve_remediation_subject_for_incident",
            new=AsyncMock(return_value=(None, None, None)),
        ), patch(
            "src.server.services.runbook_generation.create_runbook_proposal_from_incident",
            new=fake_create,
        ):
            first_result = await maybe_auto_propose_runbook(session, incident_id=1)
            second_result = await maybe_auto_propose_runbook(session, incident_id=1)

        assert first_result is not None
        assert second_result is None
        assert len(created_proposals) == 1

    @pytest.mark.asyncio
    async def test_eligible_regardless_of_incident_status(self):
        """Unlike the pre-Phase-3 guard that required status == 'resolved', this must
        trigger purely off confidence_level -- resolution is irrelevant (spec section 3.0)."""
        from src.server.services.incident_intelligence import maybe_auto_propose_runbook

        incident = SimpleNamespace(
            id=1, confidence_level="High", root_cause_summary="db outage", status="open",
            source_alert_group_id=None,
        )
        session = self._make_session(incident, pending_proposal_id=None)

        proposal = SimpleNamespace(id=55)
        with patch(
            "src.server.services.runbook_generation.create_runbook_proposal_from_incident",
            new=AsyncMock(return_value=proposal),
        ):
            result = await maybe_auto_propose_runbook(session, incident_id=1)

        assert result is proposal


class TestGetApprovedRemediationSteps:
    """Phase 4 step 1: resolve approved remediation step text for an incident,
    regardless of whether it's sourced from an individual alert's triage or a group."""

    @pytest.mark.asyncio
    async def test_returns_empty_when_no_owning_subject(self):
        from src.server.services.incident_intelligence import get_approved_remediation_steps

        incident = SimpleNamespace(id=1)
        with patch(
            "src.server.services.incident_intelligence._resolve_remediation_subject_for_incident",
            new=AsyncMock(return_value=(None, None, None)),
        ):
            steps = await get_approved_remediation_steps(MagicMock(), incident)

        assert steps == []

    @pytest.mark.asyncio
    async def test_returns_empty_when_no_remediation_plan(self):
        from src.server.services.incident_intelligence import get_approved_remediation_steps
        from src.server.models.api.enums import RemediationSubjectType

        incident = SimpleNamespace(id=1)
        subject = SimpleNamespace(remediation_steps=None)
        with patch(
            "src.server.services.incident_intelligence._resolve_remediation_subject_for_incident",
            new=AsyncMock(return_value=(RemediationSubjectType.ALERT, 5, subject)),
        ):
            steps = await get_approved_remediation_steps(MagicMock(), incident)

        assert steps == []

    @pytest.mark.asyncio
    async def test_returns_only_approved_step_text_in_index_order(self):
        from src.server.services.incident_intelligence import get_approved_remediation_steps
        from src.server.models.api.enums import RemediationSubjectType

        incident = SimpleNamespace(id=1)
        subject = SimpleNamespace(
            remediation_steps={"steps": ["Restart pod", "Scale up replicas", "Clear cache"]}
        )
        session = MagicMock()
        session.scalars = AsyncMock(
            return_value=SimpleNamespace(all=MagicMock(return_value=[0, 2]))
        )

        with patch(
            "src.server.services.incident_intelligence._resolve_remediation_subject_for_incident",
            new=AsyncMock(return_value=(RemediationSubjectType.ALERT, 5, subject)),
        ):
            steps = await get_approved_remediation_steps(session, incident)

        assert steps == ["Restart pod", "Clear cache"]

    @pytest.mark.asyncio
    async def test_ignores_out_of_range_approved_indices(self):
        """Defensive: an approval row referencing a step index beyond the current
        (possibly since-regenerated) plan must not raise an IndexError."""
        from src.server.services.incident_intelligence import get_approved_remediation_steps
        from src.server.models.api.enums import RemediationSubjectType

        incident = SimpleNamespace(id=1)
        subject = SimpleNamespace(remediation_steps={"steps": ["Restart pod"]})
        session = MagicMock()
        session.scalars = AsyncMock(
            return_value=SimpleNamespace(all=MagicMock(return_value=[0, 7]))
        )

        with patch(
            "src.server.services.incident_intelligence._resolve_remediation_subject_for_incident",
            new=AsyncMock(return_value=(RemediationSubjectType.GROUP, 9, subject)),
        ):
            steps = await get_approved_remediation_steps(session, incident)

        assert steps == ["Restart pod"]


class TestIncidentIdForRemediationSubject:
    """Phase 4 step 4: the inverse lookup used by the approval endpoints."""

    @pytest.mark.asyncio
    async def test_group_subject_looks_up_by_source_alert_group_id(self):
        from src.server.services.incident_intelligence import incident_id_for_remediation_subject
        from src.server.models.api.enums import RemediationSubjectType

        session = MagicMock()
        session.scalar = AsyncMock(return_value=42)

        result = await incident_id_for_remediation_subject(
            session, RemediationSubjectType.GROUP, 9
        )

        assert result == 42
        session.scalar.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_alert_subject_resolves_via_triage_then_incident_alert(self):
        from src.server.services.incident_intelligence import incident_id_for_remediation_subject
        from src.server.models.api.enums import RemediationSubjectType

        session = MagicMock()
        # First call resolves triage.id -> alert_id, second resolves alert_id -> incident_id
        session.scalar = AsyncMock(side_effect=[5, 42])

        result = await incident_id_for_remediation_subject(
            session, RemediationSubjectType.ALERT, 123
        )

        assert result == 42
        assert session.scalar.await_count == 2

    @pytest.mark.asyncio
    async def test_alert_subject_returns_none_when_triage_not_found(self):
        from src.server.services.incident_intelligence import incident_id_for_remediation_subject
        from src.server.models.api.enums import RemediationSubjectType

        session = MagicMock()
        session.scalar = AsyncMock(return_value=None)

        result = await incident_id_for_remediation_subject(
            session, RemediationSubjectType.ALERT, 123
        )

        assert result is None
        session.scalar.assert_awaited_once()


class TestMaybeAutoProposeRunbookRemediationGating:
    """Phase 4 step 3: Mode A (no remediation / ERROR) vs Mode B (remediation in
    flight or done) gating."""

    @staticmethod
    def _make_session(incident, pending_proposal_id=None):
        session = MagicMock()

        async def fake_scalar(stmt, *args, **kwargs):
            compiled = str(stmt.compile(dialect=postgresql.dialect())).lower()
            if "runbook_proposals" in compiled:
                return pending_proposal_id
            return incident

        session.scalar = AsyncMock(side_effect=fake_scalar)
        return session

    @pytest.mark.parametrize("remediation_status", [None, Status.ERROR])
    @pytest.mark.asyncio
    async def test_mode_a_fires_on_confidence_alone(self, remediation_status):
        from src.server.services.incident_intelligence import maybe_auto_propose_runbook
        from src.server.models.api.enums import RemediationSubjectType

        incident = SimpleNamespace(
            id=1, confidence_level="High", root_cause_summary="db outage",
            source_alert_group_id=None,
        )
        session = self._make_session(incident)
        subject = SimpleNamespace(remediation_status=remediation_status)
        proposal = SimpleNamespace(id=55)

        with patch(
            "src.server.services.incident_intelligence._resolve_remediation_subject_for_incident",
            new=AsyncMock(return_value=(RemediationSubjectType.ALERT, 5, subject)),
        ), patch(
            "src.server.services.incident_intelligence.get_approved_remediation_steps",
            new=AsyncMock(),
        ) as mock_approved, patch(
            "src.server.services.runbook_generation.create_runbook_proposal_from_incident",
            new=AsyncMock(return_value=proposal),
        ):
            result = await maybe_auto_propose_runbook(session, incident_id=1)

        assert result is proposal
        mock_approved.assert_not_called()

    @pytest.mark.parametrize("remediation_status", [Status.QUEUED, Status.PROCESSING, Status.SUCCESS])
    @pytest.mark.asyncio
    async def test_mode_b_blocks_until_a_step_is_approved(self, remediation_status):
        from src.server.services.incident_intelligence import maybe_auto_propose_runbook
        from src.server.models.api.enums import RemediationSubjectType

        incident = SimpleNamespace(
            id=1, confidence_level="High", root_cause_summary="db outage",
            source_alert_group_id=None,
        )
        session = self._make_session(incident)
        subject = SimpleNamespace(remediation_status=remediation_status)

        with patch(
            "src.server.services.incident_intelligence._resolve_remediation_subject_for_incident",
            new=AsyncMock(return_value=(RemediationSubjectType.ALERT, 5, subject)),
        ), patch(
            "src.server.services.incident_intelligence.get_approved_remediation_steps",
            new=AsyncMock(return_value=[]),
        ), patch(
            "src.server.services.runbook_generation.create_runbook_proposal_from_incident",
            new=AsyncMock(),
        ) as mock_create:
            result = await maybe_auto_propose_runbook(session, incident_id=1)

        assert result is None
        mock_create.assert_not_called()

    @pytest.mark.parametrize("remediation_status", [Status.QUEUED, Status.PROCESSING, Status.SUCCESS])
    @pytest.mark.asyncio
    async def test_mode_b_fires_once_a_step_is_approved(self, remediation_status):
        from src.server.services.incident_intelligence import maybe_auto_propose_runbook
        from src.server.models.api.enums import RemediationSubjectType

        incident = SimpleNamespace(
            id=1, confidence_level="High", root_cause_summary="db outage",
            source_alert_group_id=None,
        )
        session = self._make_session(incident)
        subject = SimpleNamespace(remediation_status=remediation_status)
        proposal = SimpleNamespace(id=55)

        with patch(
            "src.server.services.incident_intelligence._resolve_remediation_subject_for_incident",
            new=AsyncMock(return_value=(RemediationSubjectType.ALERT, 5, subject)),
        ), patch(
            "src.server.services.incident_intelligence.get_approved_remediation_steps",
            new=AsyncMock(return_value=["Restart pod"]),
        ), patch(
            "src.server.services.runbook_generation.create_runbook_proposal_from_incident",
            new=AsyncMock(return_value=proposal),
        ):
            result = await maybe_auto_propose_runbook(session, incident_id=1)

        assert result is proposal


class TestRunbookPromptRemediationSections:
    """Phase 4 step 2/5(e): the runbook-generation prompt must separately label
    AI-suggested vs human-approved resolution steps, with a fallback for empty sides."""

    @staticmethod
    def _base_incident(**overrides):
        defaults = dict(
            id=1,
            status="investigating",
            rca_verified=False,
            root_cause_summary="Connection pool exhausted",
            title="Database unavailable",
            service_name="orders",
            evidence_collected=["Pool at capacity"],
            resolution_steps=["Increase pool capacity"],
            source_alert_group_id=None,
        )
        defaults.update(overrides)
        return SimpleNamespace(**defaults)

    @staticmethod
    def _session_for(incident):
        result = MagicMock()
        result.first.return_value = None
        return SimpleNamespace(
            get=AsyncMock(return_value=incident),
            scalars=AsyncMock(return_value=[]),
            execute=AsyncMock(return_value=result),
            scalar=AsyncMock(return_value=None),
            add=MagicMock(),
            flush=AsyncMock(),
        )

    @pytest.mark.asyncio
    async def test_prompt_includes_both_labeled_sections_when_both_present(self):
        incident = self._base_incident(resolution_steps=["Increase pool capacity"])
        session = self._session_for(incident)
        captured_prompt = {}

        async def fake_ainvoke(prompt):
            captured_prompt["value"] = prompt
            markdown = "\n".join(
                f"## {section}\nContent"
                for section in (
                    "Overview", "Symptoms", "Diagnosis Steps", "Resolution Steps", "Verification",
                )
            )
            return SimpleNamespace(content=markdown)

        llm = SimpleNamespace(ainvoke=fake_ainvoke)
        with patch(
            "src.server.utilities.llm_manager.get_llm_async", new=AsyncMock(return_value=llm)
        ), patch(
            "src.server.services.incident_intelligence.embed_text",
            new=AsyncMock(return_value=[0.1] * 1536),
        ), patch(
            "src.server.services.incident_intelligence.get_approved_remediation_steps",
            new=AsyncMock(return_value=["Restart the connection pool service"]),
        ):
            await create_runbook_proposal_from_incident(session, incident.id)

        prompt = captured_prompt["value"]
        assert "AI-suggested steps" in prompt
        assert "Increase pool capacity" in prompt
        assert "Human-approved steps" in prompt
        assert "Restart the connection pool service" in prompt
        assert "None have been approved yet." not in prompt
        assert "None suggested." not in prompt

    @pytest.mark.asyncio
    async def test_prompt_shows_fallback_text_when_no_approvals_exist(self):
        incident = self._base_incident(resolution_steps=["Increase pool capacity"])
        session = self._session_for(incident)
        captured_prompt = {}

        async def fake_ainvoke(prompt):
            captured_prompt["value"] = prompt
            markdown = "\n".join(
                f"## {section}\nContent"
                for section in (
                    "Overview", "Symptoms", "Diagnosis Steps", "Resolution Steps", "Verification",
                )
            )
            return SimpleNamespace(content=markdown)

        llm = SimpleNamespace(ainvoke=fake_ainvoke)
        with patch(
            "src.server.utilities.llm_manager.get_llm_async", new=AsyncMock(return_value=llm)
        ), patch(
            "src.server.services.incident_intelligence.embed_text",
            new=AsyncMock(return_value=[0.1] * 1536),
        ), patch(
            "src.server.services.incident_intelligence.get_approved_remediation_steps",
            new=AsyncMock(return_value=[]),
        ):
            await create_runbook_proposal_from_incident(session, incident.id)

        prompt = captured_prompt["value"]
        assert "AI-suggested steps" in prompt
        assert "Increase pool capacity" in prompt
        assert "Human-approved steps" in prompt
        assert "None have been approved yet." in prompt

    @pytest.mark.asyncio
    async def test_prompt_shows_fallback_text_for_empty_ai_suggested_side(self):
        incident = self._base_incident(resolution_steps=[])
        session = self._session_for(incident)
        captured_prompt = {}

        async def fake_ainvoke(prompt):
            captured_prompt["value"] = prompt
            markdown = "\n".join(
                f"## {section}\nContent"
                for section in (
                    "Overview", "Symptoms", "Diagnosis Steps", "Resolution Steps", "Verification",
                )
            )
            return SimpleNamespace(content=markdown)

        llm = SimpleNamespace(ainvoke=fake_ainvoke)
        with patch(
            "src.server.utilities.llm_manager.get_llm_async", new=AsyncMock(return_value=llm)
        ), patch(
            "src.server.services.incident_intelligence.embed_text",
            new=AsyncMock(return_value=[0.1] * 1536),
        ), patch(
            "src.server.services.incident_intelligence.get_approved_remediation_steps",
            new=AsyncMock(return_value=["Restart the connection pool service"]),
        ):
            await create_runbook_proposal_from_incident(session, incident.id)

        prompt = captured_prompt["value"]
        assert "None suggested." in prompt
        assert "Restart the connection pool service" in prompt


class TestModeBEndToEndOrdering:
    """Phase 4 step 5(b)/(c): exercise the real (unmocked) maybe_auto_propose_runbook +
    get_approved_remediation_steps together against a realistic fake session, covering
    both RCA-before-approval and approval-before-RCA orderings end to end."""

    class _FakeSession:
        """Minimal in-memory stand-in for AsyncSession good enough to drive the real
        incident_intelligence code paths without a live Postgres instance."""

        def __init__(self, incident, triage, approvals):
            self.incident = incident
            self.triage = triage
            self.approvals = approvals  # list of (step_index,) approved
            self.created_proposals = []

        async def scalar(self, stmt, *args, **kwargs):
            compiled = str(stmt.compile(dialect=postgresql.dialect())).lower()
            if "runbook_proposals" in compiled:
                return self.created_proposals[-1].id if self.created_proposals else None
            if "incident_alerts" in compiled:
                return self.triage.alert_id
            if "triages" in compiled:
                return self.triage
            if "incidents" in compiled:
                return self.incident
            raise AssertionError(f"Unexpected query in test fake: {compiled}")

        async def scalars(self, stmt, *args, **kwargs):
            class _Result:
                def __init__(self, values):
                    self._values = values

                def all(self):
                    return self._values

            return _Result(list(self.approvals))

        def add(self, obj):
            pass

        async def flush(self):
            pass

    @pytest.mark.asyncio
    async def test_rca_first_then_approval_triggers_exactly_one_proposal(self):
        """(b) Mode B, RCA-first: RCA completes High-confidence while remediation is
        still QUEUED (no approval yet) -> no proposal. Approving a step afterward ->
        exactly one proposal."""
        from src.server.services.incident_intelligence import maybe_auto_propose_runbook
        from src.server.models.api.enums import Status

        incident = SimpleNamespace(
            id=1, confidence_level="High", root_cause_summary="db outage",
            source_alert_group_id=None,
        )
        triage = SimpleNamespace(
            id=5, alert_id=9, remediation_status=Status.QUEUED,
            remediation_steps={"steps": ["Restart pod"]},
        )
        session = self._FakeSession(incident, triage, approvals=[])

        proposal = SimpleNamespace(id=55)
        with patch(
            "src.server.services.runbook_generation.create_runbook_proposal_from_incident",
            new=AsyncMock(return_value=proposal),
        ) as mock_create:
            # RCA-completion call site (incident-sync job): no approval yet.
            first_result = await maybe_auto_propose_runbook(session, incident_id=1)
            assert first_result is None
            mock_create.assert_not_called()

            # A step is now approved.
            session.approvals = [0]

            # Approval-endpoint call site.
            second_result = await maybe_auto_propose_runbook(session, incident_id=1)

        assert second_result is proposal
        mock_create.assert_called_once()

    @pytest.mark.asyncio
    async def test_approval_first_then_rca_completion_triggers_the_proposal(self):
        """(c) Mode B, approval-first: a step is approved before RCA finishes (RCA not
        High confidence yet) -> no proposal (confidence gate blocks it, independent of
        remediation state). RCA completion afterward -> the incident-sync job's own call
        triggers the proposal, now that an approval already exists."""
        from src.server.services.incident_intelligence import maybe_auto_propose_runbook
        from src.server.models.api.enums import Status

        incident = SimpleNamespace(
            id=1, confidence_level="Medium", root_cause_summary=None,
            source_alert_group_id=None,
        )
        triage = SimpleNamespace(
            id=5, alert_id=9, remediation_status=Status.QUEUED,
            remediation_steps={"steps": ["Restart pod"]},
        )
        session = self._FakeSession(incident, triage, approvals=[0])

        proposal = SimpleNamespace(id=55)
        with patch(
            "src.server.services.runbook_generation.create_runbook_proposal_from_incident",
            new=AsyncMock(return_value=proposal),
        ) as mock_create:
            # Approval-endpoint call site fires first, but RCA isn't High-confidence yet.
            first_result = await maybe_auto_propose_runbook(session, incident_id=1)
            assert first_result is None
            mock_create.assert_not_called()

            # RCA now completes at High confidence.
            incident.confidence_level = "High"
            incident.root_cause_summary = "db outage"

            second_result = await maybe_auto_propose_runbook(session, incident_id=1)

        assert second_result is proposal
        mock_create.assert_called_once()

    @pytest.mark.asyncio
    async def test_rejecting_or_never_approving_triggers_no_proposal(self):
        """(d) Mode B: rejecting the only step (or never deciding on it) must never
        produce a proposal, regardless of how many times this is called."""
        from src.server.services.incident_intelligence import maybe_auto_propose_runbook
        from src.server.models.api.enums import Status

        incident = SimpleNamespace(
            id=1, confidence_level="High", root_cause_summary="db outage",
            source_alert_group_id=None,
        )
        triage = SimpleNamespace(
            id=5, alert_id=9, remediation_status=Status.SUCCESS,
            remediation_steps={"steps": ["Restart pod"]},
        )
        # No approvals recorded (step was rejected, or simply never decided on).
        session = self._FakeSession(incident, triage, approvals=[])

        with patch(
            "src.server.services.runbook_generation.create_runbook_proposal_from_incident",
            new=AsyncMock(),
        ) as mock_create:
            first_result = await maybe_auto_propose_runbook(session, incident_id=1)
            second_result = await maybe_auto_propose_runbook(session, incident_id=1)

        assert first_result is None
        assert second_result is None
        mock_create.assert_not_called()
