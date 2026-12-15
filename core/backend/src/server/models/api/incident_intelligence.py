from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class IncidentCreateRequest(BaseModel):
    service_name: str = Field(min_length=1, max_length=255)
    title: str = Field(min_length=1, max_length=500)
    error_logs: str = Field(default="", max_length=100_000)


class IncidentResolveRequest(BaseModel):
    verified: bool


class IncidentRCAResponse(BaseModel):
    root_cause_summary: str | None
    evidence_collected: list[str]
    confidence_level: Literal["High", "Medium", "Low"] | None
    confidence_reasoning: str | None
    resolution_steps: list[str]


class SimilarIncidentResponse(BaseModel):
    id: int
    title: str
    service_name: str
    root_cause_summary: str | None
    resolution_steps: list[str]
    similarity_score: float


class SimilarRunbookResponse(BaseModel):
    id: int
    title: str
    content: str
    similarity_score: float


class IncidentTimelineEventResponse(BaseModel):
    id: int
    event_type: str
    description: str
    details: dict
    occurred_at: datetime


class IncidentResponse(BaseModel):
    id: int
    source_alert_group_id: int | None
    service_name: str
    title: str
    status: str
    error_logs: str
    rca: IncidentRCAResponse
    rca_verified: bool
    created_at: datetime
    updated_at: datetime
    resolved_at: datetime | None
    similar_incidents: list[SimilarIncidentResponse]
    similar_runbooks: list[SimilarRunbookResponse]
    timeline: list[IncidentTimelineEventResponse]


class RunbookProposalResponse(BaseModel):
    id: int
    proposal_type: Literal["NEW", "UPDATE", "REVIEW"]
    status: Literal["pending", "approved", "rejected"]
    runbook_id: int | None
    source_incident_id: int | None
    incident_title: str | None
    proposed_title: str
    problem_summary: str
    proposed_content: str
    previous_content: str | None
    content_diff: str | None
    similarity_score: float | None
    change_summary: str | None
    review_reason: str | None
    base_version_number: int | None
    created_at: datetime


class RunbookProposalDecisionRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    content: str | None = Field(default=None, min_length=1)
    change_summary: str | None = None
    rejection_reason: str | None = None


class ServiceDeploymentCreateRequest(BaseModel):
    deployment_id: str = Field(min_length=1, max_length=255)
    service_version: str = Field(min_length=1, max_length=255)
    deployed_at: datetime | None = None


class RunbookVersionResponse(BaseModel):
    id: int
    runbook_id: int
    version_number: int
    content: str
    change_summary: str
    created_by: int | None
    approved_by: int
    approved_at: datetime
    restored_from_version_id: int | None


class RunbookRestoreRequest(BaseModel):
    change_summary: str | None = None
