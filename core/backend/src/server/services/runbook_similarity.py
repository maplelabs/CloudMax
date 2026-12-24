"""Shared pgvector similarity search against RunbookDBModel.embedding.

find_runbook_matches() is intentionally a *raw* nearest-neighbor lookup: it
does NOT apply a similarity cutoff. Each caller decides its own threshold and
what to do with a below-threshold result -- in particular,
runbook_generation.create_runbook_proposal_from_incident needs the raw
similarity score of the single nearest approved runbook even when it is
*below* the merge threshold (to record "closest known runbook" on a NEW
proposal for audit purposes), so baking a cutoff into this function would
silently drop that value. Three call sites use this with intentionally
different `limit` / `require_approved` parameters and their own threshold --
see each constant's docstring below. Do not change one threshold "to fix" a
caller without checking the other two callers first.
"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.server.models.db import RunbookDBModel

# Used only by runbook_generation.create_runbook_proposal_from_incident to decide
# UPDATE-vs-NEW for an auto-drafted runbook proposal. Deliberately strict: a false
# positive here silently merges unrelated content into an existing approved runbook.
RUNBOOK_DUPLICATE_MERGE_THRESHOLD = 0.80

# Used by the "Similar Approved Runbooks" panel and the pre-RCA orchestrator prompt
# context. Lower than the merge threshold on purpose -- these are advisory citations
# a human (panel) or the LLM (prompt context) can judge/discard, not an automatic
# content merge.
RUNBOOK_DISPLAY_SIMILARITY_THRESHOLD = 0.60


async def find_runbook_matches(
    session: AsyncSession,
    embedding: list[float],
    *,
    limit: int,
    require_approved: bool = True,
) -> list[dict]:
    """Return up to `limit` nearest runbooks by cosine similarity, UNFILTERED by
    any similarity cutoff -- ordered nearest (most similar) first. Each dict has
    {id, title, content, distance, similarity_score}. Callers apply their own
    minimum-similarity decision on top of this; see module docstring.

    require_approved=True restricts to is_active=True, needs_review=False
    (the "approved" set shown to users / used for auto-merge). Set to False
    only for the live-investigation recall tool, which intentionally also
    considers drafts/flagged runbooks as context for the LLM to judge.
    """
    distance = RunbookDBModel.embedding.cosine_distance(embedding)
    filters = [RunbookDBModel.embedding.is_not(None)]
    if require_approved:
        filters += [
            RunbookDBModel.is_active.is_(True),
            RunbookDBModel.needs_review.is_(False),
        ]
    stmt = (
        select(RunbookDBModel, distance.label("distance"))
        .where(*filters)
        .order_by(distance)
        .limit(limit)
    )
    rows = (await session.execute(stmt)).all()
    return [
        {
            "id": row.Runbook.id,
            "title": row.Runbook.title,
            "content": row.Runbook.content,
            "distance": float(row.distance),
            "similarity_score": max(0.0, min(1.0, 1.0 - float(row.distance))),
        }
        for row in rows
    ]
