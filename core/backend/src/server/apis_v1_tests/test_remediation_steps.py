"""
Unit tests for remediation steps helpers and the approve/reject endpoint logic
(alert_remediation / helpers.py / alerts.py / alert_groups.py).

All DB sessions are mocked so these tests run fully offline and
deterministically, without needing a live Postgres instance.
"""
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError

from src.server.apis_v1 import alert_groups, alerts, helpers
from src.server.models.api.enums import RemediationApprovalStatus, RemediationSubjectType, Status


def make_approval_row(subject_type, subject_id, step_index, status_value, approved_by="alice", reason=None):
    row = MagicMock()
    row.subject_type = subject_type.value
    row.subject_id = subject_id
    row.step_index = step_index
    row.status = status_value
    row.approved_by = approved_by
    row.reason = reason
    row.updated_at = "2026-12-21T00:00:00Z"
    return row


# ---------------------------------------------------------------------------
# format_remediation_steps_response
# ---------------------------------------------------------------------------

def _sample_plan():
    return {
        "summary": "Restart the service",
        "requires_human_approval": True,
        "steps": [
            {"title": "Restart pod", "description": "...", "action_type": "restart"},
            {"title": "Scale up", "description": "...", "action_type": "scale"},
        ],
    }


def test_format_response_with_no_plan_and_no_status_defaults_to_pending():
    response = helpers.format_remediation_steps_response(None, None)

    assert response.status == "pending"
    assert response.steps == []
    assert response.message is not None


def test_format_response_processing_status_message():
    response = helpers.format_remediation_steps_response(None, Status.PROCESSING)

    assert response.status == "processing"
    assert "being generated" in response.message


def test_format_response_error_status_message():
    response = helpers.format_remediation_steps_response(None, Status.ERROR)

    assert response.status == "error"
    assert "Failed" in response.message


def test_format_response_with_plan_and_no_approvals_returns_unreviewed_steps():
    response = helpers.format_remediation_steps_response(_sample_plan(), Status.SUCCESS)

    assert response.status == "success"
    assert len(response.steps) == 2
    assert response.steps[0].approval_status is None
    assert response.steps[0].approved_by is None


def test_format_response_merges_approvals_onto_matching_steps():
    approvals = {
        0: make_approval_row(RemediationSubjectType.ALERT, 1, 0, "approved", approved_by="alice"),
        1: make_approval_row(RemediationSubjectType.ALERT, 1, 1, "rejected", approved_by="bob", reason="too risky"),
    }

    response = helpers.format_remediation_steps_response(_sample_plan(), Status.SUCCESS, approvals)

    assert response.steps[0].approval_status == RemediationApprovalStatus.APPROVED
    assert response.steps[0].approved_by == "alice"
    assert response.steps[1].approval_status == RemediationApprovalStatus.REJECTED
    assert response.steps[1].rejected_reason == "too risky"


def test_format_response_works_with_plain_string_group_status():
    # Alert groups store remediation_status as a plain string, not a Status enum.
    response = helpers.format_remediation_steps_response(_sample_plan(), "success")

    assert response.status == "success"
    assert len(response.steps) == 2


# ---------------------------------------------------------------------------
# get_remediation_step_approvals
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_get_remediation_step_approvals_keys_by_step_index():
    rows = [
        make_approval_row(RemediationSubjectType.ALERT, 1, 0, "approved"),
        make_approval_row(RemediationSubjectType.ALERT, 1, 2, "rejected"),
    ]
    session = MagicMock()
    session.scalars = AsyncMock(return_value=MagicMock(all=MagicMock(return_value=rows)))

    result = await helpers.get_remediation_step_approvals(session, RemediationSubjectType.ALERT, 1)

    assert set(result.keys()) == {0, 2}
    assert result[0].status == "approved"
    assert result[2].status == "rejected"


# ---------------------------------------------------------------------------
# upsert_remediation_step_approval
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_upsert_creates_new_row_when_none_exists():
    session = MagicMock()
    session.scalar = AsyncMock(return_value=None)
    session.commit = AsyncMock()
    session.refresh = AsyncMock()
    added = {}
    session.add = MagicMock(side_effect=lambda obj: added.setdefault("obj", obj))

    await helpers.upsert_remediation_step_approval(
        session, RemediationSubjectType.ALERT, 1, 0, RemediationApprovalStatus.APPROVED, "alice"
    )

    session.add.assert_called_once()
    created = added["obj"]
    assert created.subject_type == RemediationSubjectType.ALERT.value
    assert created.subject_id == 1
    assert created.step_index == 0
    assert created.status == RemediationApprovalStatus.APPROVED.value
    assert created.approved_by == "alice"
    session.commit.assert_awaited()


@pytest.mark.asyncio
async def test_upsert_updates_existing_row_instead_of_creating_new_one():
    existing = MagicMock(status="approved", approved_by="alice", reason=None)
    session = MagicMock()
    session.scalar = AsyncMock(return_value=existing)
    session.commit = AsyncMock()
    session.refresh = AsyncMock()
    session.add = MagicMock()

    result = await helpers.upsert_remediation_step_approval(
        session, RemediationSubjectType.ALERT, 1, 0, RemediationApprovalStatus.REJECTED, "bob", "too risky"
    )

    session.add.assert_not_called()
    assert result is existing
    assert existing.status == RemediationApprovalStatus.REJECTED.value
    assert existing.approved_by == "bob"
    assert existing.reason == "too risky"


# ---------------------------------------------------------------------------
# Endpoint-level approve/reject decision logic (alert)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_record_alert_remediation_step_decision_404_when_no_plan(monkeypatch):
    async def fake_resolve(id, session):
        return RemediationSubjectType.ALERT, None, None, None, None

    monkeypatch.setattr(alerts, "_resolve_alert_remediation_subject", fake_resolve)

    with pytest.raises(HTTPException) as exc_info:
        await alerts._record_alert_remediation_step_decision(
            "1", 0, RemediationApprovalStatus.APPROVED, None, MagicMock(username="alice"), MagicMock()
        )

    assert exc_info.value.status_code == 404


@pytest.mark.asyncio
async def test_record_alert_remediation_step_decision_404_for_out_of_range_step(monkeypatch):
    async def fake_resolve(id, session):
        return RemediationSubjectType.ALERT, 1, _sample_plan(), Status.SUCCESS, None

    monkeypatch.setattr(alerts, "_resolve_alert_remediation_subject", fake_resolve)

    with pytest.raises(HTTPException) as exc_info:
        await alerts._record_alert_remediation_step_decision(
            "1", 99, RemediationApprovalStatus.APPROVED, None, MagicMock(username="alice"), MagicMock()
        )

    assert exc_info.value.status_code == 404


@pytest.mark.asyncio
async def test_record_alert_remediation_step_decision_success(monkeypatch):
    async def fake_resolve(id, session):
        return RemediationSubjectType.ALERT, 1, _sample_plan(), Status.SUCCESS, None

    approval_row = make_approval_row(RemediationSubjectType.ALERT, 1, 0, "approved", approved_by="alice")

    async def fake_upsert(session, subject_type, subject_id, step_index, decision, approver, reason):
        return approval_row

    monkeypatch.setattr(alerts, "_resolve_alert_remediation_subject", fake_resolve)
    monkeypatch.setattr(alerts, "upsert_remediation_step_approval", fake_upsert)

    result = await alerts._record_alert_remediation_step_decision(
        "1", 0, RemediationApprovalStatus.APPROVED, None, MagicMock(username="alice"), MagicMock()
    )

    assert result.step_index == 0
    assert result.status == RemediationApprovalStatus.APPROVED
    assert result.approved_by == "alice"


# ---------------------------------------------------------------------------
# Endpoint-level approve/reject decision logic (alert group)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_record_group_remediation_step_decision_404_for_out_of_range_step(monkeypatch):
    group = MagicMock(id=1, remediation_steps=_sample_plan())

    async def fake_get_group(id, session):
        return group

    monkeypatch.setattr(alert_groups, "_get_alert_group_or_404", fake_get_group)

    with pytest.raises(HTTPException) as exc_info:
        await alert_groups._record_group_remediation_step_decision(
            "1", 5, RemediationApprovalStatus.REJECTED, "nope", MagicMock(username="bob"), MagicMock()
        )

    assert exc_info.value.status_code == 404


@pytest.mark.asyncio
async def test_record_group_remediation_step_decision_success(monkeypatch):
    group = MagicMock(id=1, remediation_steps=_sample_plan())
    approval_row = make_approval_row(RemediationSubjectType.GROUP, 1, 1, "rejected", approved_by="bob", reason="nope")

    async def fake_get_group(id, session):
        return group

    async def fake_upsert(session, subject_type, subject_id, step_index, decision, approver, reason):
        assert subject_type == RemediationSubjectType.GROUP
        assert subject_id == 1
        return approval_row

    monkeypatch.setattr(alert_groups, "_get_alert_group_or_404", fake_get_group)
    monkeypatch.setattr(alert_groups, "upsert_remediation_step_approval", fake_upsert)

    result = await alert_groups._record_group_remediation_step_decision(
        "1", 1, RemediationApprovalStatus.REJECTED, "nope", MagicMock(username="bob"), MagicMock()
    )

    assert result.step_index == 1
    assert result.status == RemediationApprovalStatus.REJECTED
    assert result.reason == "nope"


# ---------------------------------------------------------------------------
# Phase 3 - regenerate endpoints
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_regenerate_alert_remediation_400_when_generation_disabled(monkeypatch):
    monkeypatch.setattr(alerts, "is_remediation_generation_enabled", AsyncMock(return_value=False))

    with pytest.raises(HTTPException) as exc_info:
        await alerts.regenerate_alert_remediation_steps("1", MagicMock(username="alice"), MagicMock())

    assert exc_info.value.status_code == 400


@pytest.mark.asyncio
async def test_regenerate_alert_remediation_400_when_no_root_cause_summary(monkeypatch):
    alert = MagicMock(group_id=None, id=1)
    latest_triage = MagicMock(root_cause_summary=None)
    session = MagicMock()
    session.scalar = AsyncMock(return_value=latest_triage)

    monkeypatch.setattr(alerts, "is_remediation_generation_enabled", AsyncMock(return_value=True))
    monkeypatch.setattr(alerts, "get_alert_by_id", AsyncMock(return_value=alert))

    with pytest.raises(HTTPException) as exc_info:
        await alerts.regenerate_alert_remediation_steps("1", MagicMock(username="alice"), session)

    assert exc_info.value.status_code == 400


@pytest.mark.asyncio
async def test_regenerate_alert_remediation_409_when_already_processing(monkeypatch):
    alert = MagicMock(group_id=None, id=1)
    latest_triage = MagicMock(root_cause_summary="RCA text", remediation_status=Status.PROCESSING)
    session = MagicMock()
    session.scalar = AsyncMock(return_value=latest_triage)

    monkeypatch.setattr(alerts, "is_remediation_generation_enabled", AsyncMock(return_value=True))
    monkeypatch.setattr(alerts, "get_alert_by_id", AsyncMock(return_value=alert))

    with pytest.raises(HTTPException) as exc_info:
        await alerts.regenerate_alert_remediation_steps("1", MagicMock(username="alice"), session)

    assert exc_info.value.status_code == 409


@pytest.mark.asyncio
async def test_regenerate_alert_remediation_409_when_already_queued(monkeypatch):
    """
    A plan can sit at remediation_status=QUEUED for a while if the RQ worker hasn't
    picked up the job yet (it only flips to PROCESSING once the job actually starts
    running). A second regenerate call in that window must still 409, not slip
    through and enqueue a duplicate job.
    """
    alert = MagicMock(group_id=None, id=1)
    latest_triage = MagicMock(root_cause_summary="RCA text", remediation_status=Status.QUEUED)
    session = MagicMock()
    session.scalar = AsyncMock(return_value=latest_triage)

    monkeypatch.setattr(alerts, "is_remediation_generation_enabled", AsyncMock(return_value=True))
    monkeypatch.setattr(alerts, "get_alert_by_id", AsyncMock(return_value=alert))

    with pytest.raises(HTTPException) as exc_info:
        await alerts.regenerate_alert_remediation_steps("1", MagicMock(username="alice"), session)

    assert exc_info.value.status_code == 409


@pytest.mark.asyncio
async def test_regenerate_alert_remediation_success_enqueues_job(monkeypatch):
    alert = MagicMock(group_id=None, id=1)
    latest_triage = MagicMock(id=42, root_cause_summary="RCA text", remediation_status=Status.SUCCESS)
    session = MagicMock()
    session.scalar = AsyncMock(return_value=latest_triage)
    session.commit = AsyncMock()

    monkeypatch.setattr(alerts, "is_remediation_generation_enabled", AsyncMock(return_value=True))
    monkeypatch.setattr(alerts, "get_alert_by_id", AsyncMock(return_value=alert))
    monkeypatch.setattr(alerts, "enqueue_remediation_job", MagicMock(return_value="job-123"))

    result = await alerts.regenerate_alert_remediation_steps("1", MagicMock(username="alice"), session)

    assert result.job_id == "job-123"
    assert result.status == Status.QUEUED.value
    assert latest_triage.remediation_status == Status.QUEUED
    session.commit.assert_awaited()


@pytest.mark.asyncio
async def test_regenerate_group_remediation_400_when_no_root_cause_summary(monkeypatch):
    group = MagicMock(root_cause_summary=None)
    session = MagicMock()
    session.scalar = AsyncMock(return_value=group)

    monkeypatch.setattr(alert_groups, "is_remediation_generation_enabled", AsyncMock(return_value=True))

    with pytest.raises(HTTPException) as exc_info:
        await alert_groups.regenerate_alert_group_remediation_steps("1", MagicMock(username="bob"), session)

    assert exc_info.value.status_code == 400


@pytest.mark.asyncio
async def test_regenerate_group_remediation_409_when_already_processing(monkeypatch):
    group = MagicMock(root_cause_summary="RCA text", remediation_status=Status.PROCESSING.value)
    session = MagicMock()
    session.scalar = AsyncMock(return_value=group)

    monkeypatch.setattr(alert_groups, "is_remediation_generation_enabled", AsyncMock(return_value=True))

    with pytest.raises(HTTPException) as exc_info:
        await alert_groups.regenerate_alert_group_remediation_steps("1", MagicMock(username="bob"), session)

    assert exc_info.value.status_code == 409


@pytest.mark.asyncio
async def test_regenerate_group_remediation_409_when_already_queued(monkeypatch):
    """Same QUEUED-window race as the individual-alert path, for the group endpoint."""
    group = MagicMock(root_cause_summary="RCA text", remediation_status=Status.QUEUED.value)
    session = MagicMock()
    session.scalar = AsyncMock(return_value=group)

    monkeypatch.setattr(alert_groups, "is_remediation_generation_enabled", AsyncMock(return_value=True))

    with pytest.raises(HTTPException) as exc_info:
        await alert_groups.regenerate_alert_group_remediation_steps("1", MagicMock(username="bob"), session)

    assert exc_info.value.status_code == 409


@pytest.mark.asyncio
async def test_regenerate_group_remediation_success_enqueues_job(monkeypatch):
    group = MagicMock(id=7, root_cause_summary="RCA text", remediation_status=Status.SUCCESS.value)
    session = MagicMock()
    session.scalar = AsyncMock(return_value=group)
    session.commit = AsyncMock()

    monkeypatch.setattr(alert_groups, "is_remediation_generation_enabled", AsyncMock(return_value=True))
    monkeypatch.setattr(alert_groups, "enqueue_group_remediation_job", MagicMock(return_value="job-456"))

    result = await alert_groups.regenerate_alert_group_remediation_steps("1", MagicMock(username="bob"), session)

    assert result.job_id == "job-456"
    assert result.status == Status.QUEUED.value
    assert group.remediation_status == Status.QUEUED.value
    session.commit.assert_awaited()


# ---------------------------------------------------------------------------
# Regenerate TOCTOU fix: row is locked (FOR UPDATE) before the in-progress check
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_regenerate_group_remediation_locks_row_for_update(monkeypatch):
    group = MagicMock(id=7, root_cause_summary="RCA text", remediation_status=Status.SUCCESS.value)
    session = MagicMock()
    session.scalar = AsyncMock(return_value=group)
    session.commit = AsyncMock()

    monkeypatch.setattr(alert_groups, "is_remediation_generation_enabled", AsyncMock(return_value=True))
    monkeypatch.setattr(alert_groups, "enqueue_group_remediation_job", MagicMock(return_value="job-456"))

    await alert_groups.regenerate_alert_group_remediation_steps("1", MagicMock(username="bob"), session)

    (stmt,), _ = session.scalar.call_args
    assert stmt._for_update_arg is not None, "regenerate must SELECT ... FOR UPDATE to avoid a check-then-set race"


@pytest.mark.asyncio
async def test_regenerate_alert_remediation_locks_triage_row_for_update(monkeypatch):
    alert = MagicMock(group_id=None, id=1)
    latest_triage = MagicMock(id=42, root_cause_summary="RCA text", remediation_status=Status.SUCCESS)
    session = MagicMock()
    session.scalar = AsyncMock(return_value=latest_triage)
    session.commit = AsyncMock()

    monkeypatch.setattr(alerts, "is_remediation_generation_enabled", AsyncMock(return_value=True))
    monkeypatch.setattr(alerts, "get_alert_by_id", AsyncMock(return_value=alert))
    monkeypatch.setattr(alerts, "enqueue_remediation_job", MagicMock(return_value="job-123"))

    await alerts.regenerate_alert_remediation_steps("1", MagicMock(username="alice"), session)

    (stmt,), _ = session.scalar.call_args
    assert stmt._for_update_arg is not None, "regenerate must SELECT ... FOR UPDATE to avoid a check-then-set race"


# ---------------------------------------------------------------------------
# upsert_remediation_step_approval: double-submit race recovers instead of 500ing
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_upsert_recovers_from_integrity_error_on_concurrent_first_insert():
    """
    Two near-simultaneous first-time approvals for the same step can both see
    `existing is None` and both attempt an INSERT; the loser's commit raises
    IntegrityError on the unique constraint. upsert should recover by updating
    the row the winner just created, not propagate a raw 500.
    """
    winner_row = MagicMock(status="approved", approved_by="alice", reason=None)

    session = MagicMock()
    # First lookup (this call): no existing row yet.
    # Second lookup (after IntegrityError recovery): the winner's row.
    session.scalar = AsyncMock(side_effect=[None, winner_row])
    session.add = MagicMock()
    session.commit = AsyncMock(side_effect=[IntegrityError("insert", {}, Exception("dup")), None])
    session.rollback = AsyncMock()
    session.refresh = AsyncMock()

    result = await helpers.upsert_remediation_step_approval(
        session, RemediationSubjectType.ALERT, 1, 0, RemediationApprovalStatus.REJECTED, "bob", "too risky"
    )

    session.rollback.assert_awaited_once()
    assert result is winner_row
    assert winner_row.status == RemediationApprovalStatus.REJECTED.value
    assert winner_row.approved_by == "bob"
    assert winner_row.reason == "too risky"


# ---------------------------------------------------------------------------
# Stale plan_version protection: approve/reject against a regenerated plan 409s
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_record_alert_remediation_step_decision_409_on_stale_plan_version(monkeypatch):
    current_version = datetime(2026, 12, 21, 1, 0, tzinfo=timezone.utc)
    stale_version = datetime(2026, 12, 20, 0, 0, tzinfo=timezone.utc)

    async def fake_resolve(id, session):
        return RemediationSubjectType.ALERT, 1, _sample_plan(), Status.SUCCESS, current_version

    monkeypatch.setattr(alerts, "_resolve_alert_remediation_subject", fake_resolve)

    with pytest.raises(HTTPException) as exc_info:
        await alerts._record_alert_remediation_step_decision(
            "1", 0, RemediationApprovalStatus.APPROVED, None, MagicMock(username="alice"), MagicMock(),
            stale_version,
        )

    assert exc_info.value.status_code == 409


@pytest.mark.asyncio
async def test_record_alert_remediation_step_decision_succeeds_with_matching_plan_version(monkeypatch):
    current_version = datetime(2026, 12, 21, 1, 0, tzinfo=timezone.utc)

    async def fake_resolve(id, session):
        return RemediationSubjectType.ALERT, 1, _sample_plan(), Status.SUCCESS, current_version

    approval_row = make_approval_row(RemediationSubjectType.ALERT, 1, 0, "approved", approved_by="alice")

    async def fake_upsert(session, subject_type, subject_id, step_index, decision, approver, reason):
        return approval_row

    monkeypatch.setattr(alerts, "_resolve_alert_remediation_subject", fake_resolve)
    monkeypatch.setattr(alerts, "upsert_remediation_step_approval", fake_upsert)

    result = await alerts._record_alert_remediation_step_decision(
        "1", 0, RemediationApprovalStatus.APPROVED, None, MagicMock(username="alice"), MagicMock(),
        current_version,
    )

    assert result.step_index == 0


@pytest.mark.asyncio
async def test_record_group_remediation_step_decision_409_on_stale_plan_version(monkeypatch):
    current_version = datetime(2026, 12, 21, 1, 0, tzinfo=timezone.utc)
    stale_version = datetime(2026, 12, 20, 0, 0, tzinfo=timezone.utc)
    group = MagicMock(id=1, remediation_steps=_sample_plan(), remediation_generated_at=current_version)

    async def fake_get_group(id, session):
        return group

    monkeypatch.setattr(alert_groups, "_get_alert_group_or_404", fake_get_group)

    with pytest.raises(HTTPException) as exc_info:
        await alert_groups._record_group_remediation_step_decision(
            "1", 0, RemediationApprovalStatus.APPROVED, None, MagicMock(username="bob"), MagicMock(),
            stale_version,
        )

    assert exc_info.value.status_code == 409


# ---------------------------------------------------------------------------
# Phase 4 step 4: runbook auto-proposal hook on APPROVED decisions
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_approve_alert_step_skips_auto_propose_when_flag_disabled(monkeypatch):
    """Default/off state: incident_intelligence_enabled is False, so the new hook must
    not even attempt to resolve an incident -- zero behavioral drift from pre-Phase-4."""

    async def fake_resolve(id, session):
        return RemediationSubjectType.ALERT, 1, _sample_plan(), Status.SUCCESS, None

    approval_row = make_approval_row(RemediationSubjectType.ALERT, 1, 0, "approved", approved_by="alice")

    async def fake_upsert(session, subject_type, subject_id, step_index, decision, approver, reason):
        return approval_row

    monkeypatch.setattr(alerts, "_resolve_alert_remediation_subject", fake_resolve)
    monkeypatch.setattr(alerts, "upsert_remediation_step_approval", fake_upsert)
    monkeypatch.setattr(
        "src.server.utilities.config.is_incident_intelligence_enabled",
        AsyncMock(return_value=False),
    )
    incident_lookup = AsyncMock()
    monkeypatch.setattr(
        "src.server.services.incident_intelligence.incident_id_for_remediation_subject",
        incident_lookup,
    )

    session = MagicMock()
    result = await alerts._record_alert_remediation_step_decision(
        "1", 0, RemediationApprovalStatus.APPROVED, None, MagicMock(username="alice"), session
    )

    assert result.step_index == 0
    incident_lookup.assert_not_called()
    session.commit.assert_not_called()


@pytest.mark.asyncio
async def test_approve_alert_step_triggers_auto_propose_when_eligible(monkeypatch):
    async def fake_resolve(id, session):
        return RemediationSubjectType.ALERT, 1, _sample_plan(), Status.SUCCESS, None

    approval_row = make_approval_row(RemediationSubjectType.ALERT, 1, 0, "approved", approved_by="alice")

    async def fake_upsert(session, subject_type, subject_id, step_index, decision, approver, reason):
        return approval_row

    monkeypatch.setattr(alerts, "_resolve_alert_remediation_subject", fake_resolve)
    monkeypatch.setattr(alerts, "upsert_remediation_step_approval", fake_upsert)
    monkeypatch.setattr(
        "src.server.utilities.config.is_incident_intelligence_enabled",
        AsyncMock(return_value=True),
    )
    incident_lookup = AsyncMock(return_value=42)
    maybe_propose = AsyncMock(return_value=MagicMock(id=99))
    monkeypatch.setattr(
        "src.server.services.incident_intelligence.incident_id_for_remediation_subject",
        incident_lookup,
    )
    monkeypatch.setattr(
        "src.server.services.incident_intelligence.maybe_auto_propose_runbook",
        maybe_propose,
    )

    session = MagicMock()
    session.commit = AsyncMock()
    result = await alerts._record_alert_remediation_step_decision(
        "1", 0, RemediationApprovalStatus.APPROVED, None, MagicMock(username="alice"), session
    )

    assert result.step_index == 0
    incident_lookup.assert_awaited_once_with(session, RemediationSubjectType.ALERT, 1)
    maybe_propose.assert_awaited_once_with(session, 42)
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_approve_alert_step_does_not_touch_auto_propose_on_rejection(monkeypatch):
    async def fake_resolve(id, session):
        return RemediationSubjectType.ALERT, 1, _sample_plan(), Status.SUCCESS, None

    approval_row = make_approval_row(RemediationSubjectType.ALERT, 1, 0, "rejected", approved_by="alice")

    async def fake_upsert(session, subject_type, subject_id, step_index, decision, approver, reason):
        return approval_row

    monkeypatch.setattr(alerts, "_resolve_alert_remediation_subject", fake_resolve)
    monkeypatch.setattr(alerts, "upsert_remediation_step_approval", fake_upsert)
    is_enabled = AsyncMock(return_value=True)
    monkeypatch.setattr("src.server.utilities.config.is_incident_intelligence_enabled", is_enabled)

    session = MagicMock()
    result = await alerts._record_alert_remediation_step_decision(
        "1", 0, RemediationApprovalStatus.REJECTED, "nope", MagicMock(username="alice"), session
    )

    assert result.step_index == 0
    is_enabled.assert_not_called()
    session.commit.assert_not_called()


@pytest.mark.asyncio
async def test_approve_alert_step_swallows_auto_propose_failure_and_still_returns_200(monkeypatch):
    """Phase 4 step 4 regression test (plan item 5f): a failure in the new auto-propose
    hook must never turn an already-successful approval into a 500/exception -- the
    approval response must still be returned normally."""

    async def fake_resolve(id, session):
        return RemediationSubjectType.ALERT, 1, _sample_plan(), Status.SUCCESS, None

    approval_row = make_approval_row(RemediationSubjectType.ALERT, 1, 0, "approved", approved_by="alice")

    async def fake_upsert(session, subject_type, subject_id, step_index, decision, approver, reason):
        return approval_row

    monkeypatch.setattr(alerts, "_resolve_alert_remediation_subject", fake_resolve)
    monkeypatch.setattr(alerts, "upsert_remediation_step_approval", fake_upsert)
    monkeypatch.setattr(
        "src.server.utilities.config.is_incident_intelligence_enabled",
        AsyncMock(return_value=True),
    )
    monkeypatch.setattr(
        "src.server.services.incident_intelligence.incident_id_for_remediation_subject",
        AsyncMock(side_effect=RuntimeError("DB connection lost")),
    )

    session = MagicMock()
    session.rollback = AsyncMock()
    result = await alerts._record_alert_remediation_step_decision(
        "1", 0, RemediationApprovalStatus.APPROVED, None, MagicMock(username="alice"), session
    )

    assert result.step_index == 0
    assert result.status == RemediationApprovalStatus.APPROVED
    session.rollback.assert_awaited_once()
    session.commit.assert_not_called()


@pytest.mark.asyncio
async def test_approve_group_step_triggers_auto_propose_when_eligible(monkeypatch):
    group = MagicMock(id=1, remediation_steps=_sample_plan())
    approval_row = make_approval_row(RemediationSubjectType.GROUP, 1, 0, "approved", approved_by="bob")

    async def fake_get_group(id, session):
        return group

    async def fake_upsert(session, subject_type, subject_id, step_index, decision, approver, reason):
        return approval_row

    monkeypatch.setattr(alert_groups, "_get_alert_group_or_404", fake_get_group)
    monkeypatch.setattr(alert_groups, "upsert_remediation_step_approval", fake_upsert)
    monkeypatch.setattr(
        "src.server.utilities.config.is_incident_intelligence_enabled",
        AsyncMock(return_value=True),
    )
    incident_lookup = AsyncMock(return_value=77)
    maybe_propose = AsyncMock(return_value=MagicMock(id=100))
    monkeypatch.setattr(
        "src.server.services.incident_intelligence.incident_id_for_remediation_subject",
        incident_lookup,
    )
    monkeypatch.setattr(
        "src.server.services.incident_intelligence.maybe_auto_propose_runbook",
        maybe_propose,
    )

    session = MagicMock()
    session.commit = AsyncMock()
    result = await alert_groups._record_group_remediation_step_decision(
        "1", 0, RemediationApprovalStatus.APPROVED, None, MagicMock(username="bob"), session
    )

    assert result.step_index == 0
    incident_lookup.assert_awaited_once_with(session, RemediationSubjectType.GROUP, 1)
    maybe_propose.assert_awaited_once_with(session, 77)
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_approve_group_step_swallows_auto_propose_failure_and_still_returns_200(monkeypatch):
    group = MagicMock(id=1, remediation_steps=_sample_plan())
    approval_row = make_approval_row(RemediationSubjectType.GROUP, 1, 0, "approved", approved_by="bob")

    async def fake_get_group(id, session):
        return group

    async def fake_upsert(session, subject_type, subject_id, step_index, decision, approver, reason):
        return approval_row

    monkeypatch.setattr(alert_groups, "_get_alert_group_or_404", fake_get_group)
    monkeypatch.setattr(alert_groups, "upsert_remediation_step_approval", fake_upsert)
    monkeypatch.setattr(
        "src.server.utilities.config.is_incident_intelligence_enabled",
        AsyncMock(return_value=True),
    )
    monkeypatch.setattr(
        "src.server.services.incident_intelligence.incident_id_for_remediation_subject",
        AsyncMock(side_effect=RuntimeError("boom")),
    )

    session = MagicMock()
    session.rollback = AsyncMock()
    result = await alert_groups._record_group_remediation_step_decision(
        "1", 0, RemediationApprovalStatus.APPROVED, None, MagicMock(username="bob"), session
    )

    assert result.step_index == 0
    session.rollback.assert_awaited_once()
    session.commit.assert_not_called()
