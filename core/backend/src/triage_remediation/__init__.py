"""
Remediation generation package.

Generates post-triage remediation suggestions (via the RemedyAgent) as a
separate background job, run after a triage (individual alert or alert
group) completes successfully. Mirrors the triage_evaluation package's
evaluation_job.py / group_evaluation_job.py split so remedy generation
never blocks the triage job itself from completing.
"""
from .group_remediation_job import enqueue_group_remediation_job
from .remediation_job import enqueue_remediation_job

__all__ = [
    "enqueue_group_remediation_job",
    "enqueue_remediation_job",
]
