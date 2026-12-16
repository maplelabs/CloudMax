"""Helpers for creating human-reviewed runbook drafts from triage results."""

import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.server.models.db import RunbookDBModel


_ROOT_CAUSE_MARKER = re.compile(
    r"(?im)^\s*(?:#{1,6}\s*)?(?:\*\*)?Root Cause(?:\*\*)?\s*:\s*(?P<detail>\S.*)$"
)
_UNRESOLVED_MARKERS = (
    "unable to determine root cause",
    "unable to identify root cause",
    "could not determine root cause",
    "could not identify root cause",
    "cannot determine root cause",
    "root cause not determined",
    "no clear root cause",
    "no root cause found",
    "root cause is unknown",
    "root cause: unknown",
    "inconclusive",
    "insufficient evidence",
)


def has_clear_root_cause(summary: str | None) -> bool:
    """Only generate a draft when triage explicitly reports a root cause."""
    if not summary:
        return False

    match = _ROOT_CAUSE_MARKER.search(summary)
    if not match or match.group("detail").strip().casefold() in {
        "unknown",
        "none",
        "n/a",
        "not identified",
        "not determined",
        "unable to determine",
    }:
        return False

    normalized_summary = summary.casefold()
    return not any(marker in normalized_summary for marker in _UNRESOLVED_MARKERS)


async def create_runbook_draft(
    session: AsyncSession,
    *,
    title: str,
    root_cause_summary: str,
    trigger_context: str,
    generated_from_type: str,
    generated_from_id: int,
) -> RunbookDBModel | None:
    """Create one idempotent draft for a clear alert or group root cause."""
    if not has_clear_root_cause(root_cause_summary):
        return None

    existing = await session.scalar(
        select(RunbookDBModel.id).where(
            RunbookDBModel.source_type == "ai_generated",
            RunbookDBModel.source_metadata["generated_from_type"].astext
            == generated_from_type,
            RunbookDBModel.source_metadata["generated_from_id"].astext
            == str(generated_from_id),
        )
    )
    if existing is not None:
        return None

    runbook_title = f"{title.strip()[:210].rstrip()} - Response Runbook"
    content = (
        f"# {runbook_title}\n\n"
        "> AI-generated draft from incident triage. Review and complete the "
        "operator procedure before approval.\n\n"
        f"## Trigger\n\n{trigger_context.strip() or 'Not provided.'}\n\n"
        f"## Root cause and investigation\n\n{root_cause_summary.strip()}\n\n"
        "## Operator procedure\n\n"
        "Add and validate the specific investigation and remediation steps "
        "before approving this runbook.\n\n"
        "## Verification\n\n"
        "- Confirm the affected service has recovered.\n"
        "- Confirm the triggering alert has cleared.\n"
    )
    runbook = RunbookDBModel(
        title=runbook_title,
        content=content,
        content_size_bytes=len(content.encode("utf-8")),
        source_type="ai_generated",
        source_metadata={
            "generated_from_type": generated_from_type,
            "generated_from_id": str(generated_from_id),
        },
        is_draft=True,
    )
    session.add(runbook)
    await session.flush()
    return runbook
