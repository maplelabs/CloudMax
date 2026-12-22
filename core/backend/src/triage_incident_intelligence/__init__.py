"""
Incident-intelligence sync package.

Parses the orchestrator's structured RCA JSON and syncs it onto the linked
incident (embedding + similarity search + RCA fields) as a separate
background job, run after a triage (individual alert or alert group)
completes successfully. Mirrors the triage_remediation package's
remediation_job.py / group_remediation_job.py split so incident intelligence
never blocks the triage job itself from completing, and a malformed RCA or
embedding-provider failure never fails an already-successful triage.
"""
from .group_incident_sync_job import enqueue_group_incident_sync_job
from .incident_sync_job import enqueue_incident_sync_job
from .runbook_proposal_job import enqueue_runbook_proposal_job

__all__ = [
    "enqueue_group_incident_sync_job",
    "enqueue_incident_sync_job",
    "enqueue_runbook_proposal_job",
]
