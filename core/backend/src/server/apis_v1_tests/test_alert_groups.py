"""
Unit tests for Alert Groups API endpoints (src.server.apis_v1.alert_groups).

Uses the real test-container-backed DB session so filtering/pagination SQL is
exercised directly. External dependencies (RQ queue) are mocked.
"""
from unittest.mock import MagicMock, patch

import pytest

from src.server.models.db import AlertGroupDBModel, AlertDBModel, EvaluationDBModel
from src.server.models.api.enums import Severity, Status

pytestmark = pytest.mark.asyncio


async def _make_group(db_session, **overrides):
    defaults = dict(
        group_name="Group A",
        severity=Severity.P2,
        status="active",
        triage_status="pending",
        retry_count=0,
    )
    defaults.update(overrides)
    group = AlertGroupDBModel(**defaults)
    db_session.add(group)
    await db_session.commit()
    await db_session.refresh(group)
    return group


async def _make_alert(db_session, group_id=None, **overrides):
    defaults = dict(
        external_id=f"ext-{overrides.get('alert_name', 'alert')}",
        payload={"labels": {}, "annotations": {}},
        alert_source="prometheus",
        alert_status="firing",
        severity=Severity.P2,
        alert_name="SomeAlert",
        group_id=group_id,
    )
    defaults.update(overrides)
    alert = AlertDBModel(**defaults)
    db_session.add(alert)
    await db_session.commit()
    await db_session.refresh(alert)
    return alert


@pytest.fixture(autouse=True)
def mock_queue():
    mock_q = MagicMock()
    mock_q.enqueue.return_value = MagicMock(id="job-1")
    with patch("src.server.apis_v1.alert_groups.get_queue", return_value=mock_q):
        yield mock_q


class TestListAlertGroups:
    async def test_empty_list_returns_zero_pagination(self, client):
        response = await client.get("/v1/alert-groups")
        assert response.status_code == 200
        data = response.json()
        assert data["groups"] == []
        assert data["pagination"]["total_items"] == 0

    async def test_filters_by_severity(self, client, db_session):
        await _make_group(db_session, group_name="High", severity=Severity.P1)
        await _make_group(db_session, group_name="Low", severity=Severity.P3)

        response = await client.get("/v1/alert-groups", params={"severity": "P1"})
        assert response.status_code == 200
        groups = response.json()["groups"]
        assert len(groups) == 1
        assert groups[0]["group_name"] == "High"

    async def test_filters_by_name_contains(self, client, db_session):
        await _make_group(db_session, group_name="Database Outage")
        await _make_group(db_session, group_name="Network Issue")

        response = await client.get("/v1/alert-groups", params={"name_contains": "Outage"})
        groups = response.json()["groups"]
        assert len(groups) == 1
        assert groups[0]["group_name"] == "Database Outage"

    async def test_alert_count_reflects_related_alerts(self, client, db_session):
        group = await _make_group(db_session)
        await _make_alert(db_session, group_id=group.id)
        await _make_alert(db_session, group_id=group.id)

        response = await client.get("/v1/alert-groups")
        groups = response.json()["groups"]
        assert groups[0]["alert_count"] == 2


class TestGetAlertGroup:
    async def test_returns_404_for_missing_group(self, client):
        response = await client.get("/v1/alert-groups/999")
        assert response.status_code == 404

    async def test_returns_group_details(self, client, db_session):
        group = await _make_group(db_session, group_name="Detail Group")
        await _make_alert(db_session, group_id=group.id, alert_name="A1")

        response = await client.get(f"/v1/alert-groups/{group.id}")
        assert response.status_code == 200
        data = response.json()
        assert data["group_name"] == "Detail Group"
        assert data["alert_count"] == 1
        assert data["alerts"][0]["alert_name"] == "A1"


class TestGetAlertGroupRootCause:
    async def test_returns_404_for_missing_group(self, client):
        response = await client.get("/v1/alert-groups/999/root-cause")
        assert response.status_code == 404

    async def test_returns_completed_summary(self, client, db_session):
        group = await _make_group(
            db_session, triage_status="completed", root_cause_summary="RCA text"
        )
        response = await client.get(f"/v1/alert-groups/{group.id}/root-cause")
        assert response.status_code == 200
        assert response.json()["content"] == "RCA text"


class TestTriggerManualGroupTriage:
    async def test_returns_404_for_missing_group(self, client):
        response = await client.post("/v1/alert-groups/999/triage")
        assert response.status_code == 404

    async def test_returns_409_when_already_in_progress(self, client, db_session):
        group = await _make_group(db_session, triage_status="in_progress")
        response = await client.post(f"/v1/alert-groups/{group.id}/triage")
        assert response.status_code == 409

    # NOTE: A test for the success path (enqueue job + status -> "queued") was
    # intentionally omitted here. The /triage endpoint sets triage_status="queued",
    # but the AlertGroupDBModel CheckConstraint ("chk_alert_group_triage_status")
    # only allows pending/in_progress/completed/failed, so persisting "queued"
    # violates the DB constraint used when building the test schema from models.
    # This is a production code mismatch (model out of sync with migration
    # a1b2c3d4e5f6_add_queued_to_alert_group_triage_status.py) and requires a
    # production fix, not a test-only change.


class TestGetAlertGroupEvaluation:
    async def test_returns_default_when_no_evaluation(self, client, db_session):
        group = await _make_group(db_session)
        response = await client.get(f"/v1/alert-groups/{group.id}/evaluation")
        assert response.status_code == 200
        data = response.json()
        assert data["average_score_percent"] == 0.0
        assert data["score_criteria_cards"] == []

    async def test_returns_scores_for_successful_evaluation(self, client, db_session):
        group = await _make_group(db_session)
        evaluation = EvaluationDBModel(
            group_id=group.id,
            status=Status.SUCCESS,
            root_cause_similarity_percent=80,
            orch_agent_util_score_percent=90,
            reason="Looks good",
        )
        db_session.add(evaluation)
        await db_session.commit()

        response = await client.get(f"/v1/alert-groups/{group.id}/evaluation")
        data = response.json()
        assert data["status"] == "success"
        assert len(data["score_criteria_cards"]) == 2
        assert data["average_score_percent"] == 85.0


class TestTriggerManualGroupEvaluation:
    async def test_returns_400_when_triage_not_completed(self, client, db_session):
        group = await _make_group(db_session, triage_status="pending")
        response = await client.post(f"/v1/alert-groups/{group.id}/evaluation")
        assert response.status_code == 400

    async def test_enqueues_evaluation_job(self, client, db_session, mock_queue):
        group = await _make_group(db_session, triage_status="completed")
        with patch(
            "src.triage_evaluation.group_evaluation_job.execute_group_evaluation_job"
        ):
            response = await client.post(f"/v1/alert-groups/{group.id}/evaluation")
        assert response.status_code == 202
        assert response.json()["job_id"] == "job-1"
        mock_queue.enqueue.assert_called_once()


class TestAddAlertsToGroup:
    async def test_returns_404_for_missing_group(self, client):
        response = await client.post("/v1/alert-groups/999/alerts", json={"alert_ids": ["1"]})
        assert response.status_code == 404

    async def test_adds_ungrouped_alerts(self, client, db_session):
        group = await _make_group(db_session, severity=Severity.P3)
        alert = await _make_alert(db_session, severity=Severity.P1)

        response = await client.post(
            f"/v1/alert-groups/{group.id}/alerts", json={"alert_ids": [str(alert.id)]}
        )
        assert response.status_code == 200
        data = response.json()
        assert data["alerts_added"] == 1
        assert data["total_alerts"] == 1

        await db_session.refresh(group)
        assert group.severity == Severity.P1  # upgraded to higher severity

    async def test_rejects_already_grouped_alerts(self, client, db_session):
        group1 = await _make_group(db_session, group_name="G1")
        group2 = await _make_group(db_session, group_name="G2")
        alert = await _make_alert(db_session, group_id=group1.id)

        response = await client.post(
            f"/v1/alert-groups/{group2.id}/alerts", json={"alert_ids": [str(alert.id)]}
        )
        assert response.status_code == 400
        assert "already in a group" in response.json()["detail"]

    async def test_rejects_when_triage_in_progress(self, client, db_session):
        group = await _make_group(db_session, triage_status="in_progress")
        alert = await _make_alert(db_session)

        response = await client.post(
            f"/v1/alert-groups/{group.id}/alerts", json={"alert_ids": [str(alert.id)]}
        )
        assert response.status_code == 400
        assert "in progress" in response.json()["detail"]


class TestRemoveAlertsFromGroup:
    async def test_returns_404_for_missing_group(self, client):
        response = await client.request(
            "DELETE", "/v1/alert-groups/999/alerts", json={"alert_ids": ["1"]}
        )
        assert response.status_code == 404

    async def test_rejects_when_remaining_below_two(self, client, db_session):
        group = await _make_group(db_session)
        alert1 = await _make_alert(db_session, group_id=group.id, alert_name="A1")
        alert2 = await _make_alert(db_session, group_id=group.id, alert_name="A2")

        response = await client.request(
            "DELETE",
            f"/v1/alert-groups/{group.id}/alerts",
            json={"alert_ids": [str(alert1.id)]},
        )
        assert response.status_code == 400
        assert "at least 2 alerts" in response.json()["detail"]

    async def test_removes_alerts_successfully(self, client, db_session):
        group = await _make_group(db_session)
        alert1 = await _make_alert(db_session, group_id=group.id, alert_name="A1")
        alert2 = await _make_alert(db_session, group_id=group.id, alert_name="A2")
        alert3 = await _make_alert(db_session, group_id=group.id, alert_name="A3")

        response = await client.request(
            "DELETE",
            f"/v1/alert-groups/{group.id}/alerts",
            json={"alert_ids": [str(alert1.id)]},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["alerts_removed"] == 1
        assert data["remaining_alerts"] == 2

        await db_session.refresh(alert1)
        assert alert1.group_id is None


class TestDeleteAlertGroup:
    async def test_returns_404_for_missing_group(self, client):
        response = await client.delete("/v1/alert-groups/999")
        assert response.status_code == 404

    # NOTE: A test for the "reject delete while processing" branch was intentionally
    # omitted here. "processing" is not a persistable triage_status value (the
    # AlertGroupDBModel CheckConstraint only allows pending/in_progress/completed/
    # failed), and even patching the fetched ORM object's attribute in-session still
    # triggers a DB-level re-validation (IntegrityError) via SQLAlchemy's
    # autoflush/refresh behavior on commit. Exercising this branch would require a
    # production code change (either allowing "processing" in the constraint or
    # restructuring the check), which is out of scope here.

    async def test_deletes_group_and_ungroups_alerts(self, client, db_session):
        group = await _make_group(db_session)
        alert = await _make_alert(db_session, group_id=group.id)

        response = await client.delete(f"/v1/alert-groups/{group.id}")
        assert response.status_code == 200
        data = response.json()
        assert data["alerts_ungrouped"] == 1

        await db_session.refresh(alert)
        assert alert.group_id is None
