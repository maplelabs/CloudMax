# Design & Implementation Plan: Unify Runbook Similarity Lookup (Option A)

- **Branch:** `feature/unify-runbook-similarity-lookup`
- **Status:** Design — not yet implemented
- **Author:** Investigation triggered by "Similar Approved Runbooks" showing empty
  results on `/alerts/1`, `/alerts/2`, `/alerts/3` despite directly relevant,
  approved runbooks existing.

---

## 1. Problem recap

The product has **three independent code paths** that all answer "which
runbook(s) match this text?", each with its own SQL query, its own embedding
input, and its own similarity threshold:

| # | Location | Purpose | Threshold | Approved-only filter | Embedding input |
|---|---|---|---|---|---|
| 1 | `incident_intelligence.py::_similar_runbooks()` | Feeds the "Similar Approved Runbooks" panel (`GET /v1/incidents/...`) **and** the orchestrator's pre-RCA prompt context **and** the post-triage incident-sync return value | `RUNBOOK_SIMILARITY_THRESHOLD = 0.8` (implicit default, every caller currently omits the arg) | Yes (`is_active`, `needs_review`) | `f"{title}\nService: {service}\n{error_logs}"` — frozen at incident-creation time, **before** RCA exists, and never refreshed |
| 2 | `runbook_generation.py::create_runbook_proposal_from_incident()` | Decides whether an auto-drafted runbook should be proposed as `UPDATE` (merge into an existing runbook) or `NEW` | `RUNBOOK_SIMILARITY_THRESHOLD = 0.8` (explicit) | Yes | `f"Service: {service}\nIncident: {title}\nRoot cause: {root_cause}"` |
| 3 | `knowledge_rag.py::search_in_knowledge_base_async()` | Agent tool the triage LLM calls live, mid-investigation, to pull diagnostic material into its own reasoning | `KNOWLEDGE_BASE_MIN_SIMILARITY = 0.50` | No | LLM-authored, detailed search sentence |

**Root cause of the reported bug:** path #1 is used for *two very different
jobs* (precise "approved runbook match" display **and** dedup-merge decision
sharing threshold) but is fed a query text (title + service + usually-empty
error log) that is far sparser than what it's compared against (full runbook
documents) or what path #3 uses (a rich, LLM-authored sentence). Combined
with inheriting the 0.8 dedup threshold by accident (no caller passes an
explicit value), genuinely relevant runbooks fall below the cutoff and the
panel reports nothing — even though path #3, searching the *same* embedding
column, finds them immediately.

## 2. Goals

1. Fix the "Similar Approved Runbooks panel / prompt context" lookup so it
   reliably surfaces relevant, approved runbooks for alerts like 1/2/3,
   without raising false positives.
2. Remove the accidental coupling where the panel/prompt-context and the
   dedup-merge decision share one threshold value by implicit default.
3. Eliminate duplicated SQL across the three lookup sites by introducing one
   shared query function, parameterized per use case.
4. **Zero regression** in:
   - The dedup-merge decision in `runbook_generation.py` (must keep using a
     strict 0.8 threshold — a false positive there silently corrupts an
     unrelated existing runbook's content).
   - The live-triage knowledge-base tool's behavior (recall-oriented, no
     approved-only filter, 0.50 threshold, LLM-authored query).
   - Existing pinned unit tests (`test_similar_runbooks_returns_only_matches_at_or_above_eighty_percent`,
     `test_proposal_uses_eighty_percent_duplicate_threshold`, etc.).
   - API response shape of `/v1/incidents/by-alert/{id}` and
     `/v1/incidents/by-alert-group/{id}` (`similar_runbooks: [{id, title,
     content, similarity_score}]`) — the frontend (`RemediationStepsTab.tsx`,
     `GroupRemediationStepsTab.tsx`) must need **no changes**.

## 3. Non-goals

- Changing the embedding model/provider.
- Changing the `knowledge_rag.py` agent tool's recall-oriented philosophy
  (no approved-only filter) — that's an intentional, separate design choice
  for live investigation, not something this change should "fix."
- Adding a brand-new UI surface. The panel keeps its current shape; only the
  quality/correctness of its matches changes.
- Retroactively re-embedding runbooks (no runbook-side embedding change is
  needed — the fix is entirely on the "query side": richer incident text +
  correct threshold).

## 4. Design

### 4.1 New shared module: `src/server/services/runbook_similarity.py`

Centralizes the one piece of logic that's currently duplicated three times
(cosine-distance query against `RunbookDBModel.embedding`), parameterized so
each caller states its own intent explicitly instead of relying on a shared
default.

```python
"""Shared pgvector similarity search against RunbookDBModel.embedding.

Three call sites use this with intentionally different parameters -- see
each constant's docstring below. Do not change one threshold "to fix" a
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
# content merge. Starting value; see section 6 "Threshold calibration" before launch.
RUNBOOK_DISPLAY_SIMILARITY_THRESHOLD = 0.60


async def find_similar_runbooks(
    session: AsyncSession,
    embedding: list[float],
    *,
    limit: int,
    minimum_similarity: float,
    require_approved: bool = True,
) -> list[dict]:
    """Return up to `limit` runbooks within `minimum_similarity` cosine similarity.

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
    matches = [
        {
            "id": row.Runbook.id,
            "title": row.Runbook.title,
            "content": row.Runbook.content,
            "similarity_score": max(0.0, min(1.0, 1.0 - float(row.distance))),
        }
        for row in rows
    ]
    return [m for m in matches if m["similarity_score"] >= minimum_similarity]
```

This module has no dependency on `incident_intelligence.py`, so
`knowledge_rag.py` (under `triage/agent_tools/`) can import it without
pulling in the heavier incident-intelligence service module or risking a
circular import.

### 4.2 Call-site changes

| Call site | Before | After |
|---|---|---|
| `incident_intelligence.py::_similar_runbooks()` | Own SQL, implicit `minimum_similarity=RUNBOOK_SIMILARITY_THRESHOLD` default | Thin wrapper calling `find_similar_runbooks(session, embedding, limit=limit, minimum_similarity=minimum_similarity, require_approved=True)`; **callers now pass `minimum_similarity` explicitly** (see below) instead of relying on a default |
| `get_similar_resources_for_incident()` (feeds `/v1/incidents/by-alert*` → the panel) | `_similar_runbooks(session, embedding)` (implicit 0.8) | `_similar_runbooks(session, embedding, minimum_similarity=RUNBOOK_DISPLAY_SIMILARITY_THRESHOLD)` |
| `get_similarity_context_for_alert()` / `get_similarity_context_for_group()` (pre-RCA orchestrator prompt context) | `_similar_runbooks(session, embedding)` (implicit 0.8) | `_similar_runbooks(session, embedding, minimum_similarity=RUNBOOK_DISPLAY_SIMILARITY_THRESHOLD)` |
| `ensure_incident_for_alert()` / `ensure_incident_for_group()` | `_similar_runbooks(session, embedding)` (implicit 0.8); return value is **discarded by both callers** (`_similar_incidents, _similar_runbooks = ...`) | Same call, explicit `minimum_similarity=RUNBOOK_DISPLAY_SIMILARITY_THRESHOLD` for consistency, even though unused today (documented as dead-but-harmless; flagged as a possible follow-up cleanup, out of scope here) |
| `runbook_generation.py::create_runbook_proposal_from_incident()` | Own duplicate SQL, `RUNBOOK_SIMILARITY_THRESHOLD = 0.8` imported from `incident_intelligence` | Replace the inline SQL block with `find_similar_runbooks(session, query_embedding, limit=1, minimum_similarity=RUNBOOK_DUPLICATE_MERGE_THRESHOLD, require_approved=True)` from the new module; **behavior unchanged** (same filters, same threshold, same "best single match" semantics) |
| `knowledge_rag.py::search_in_knowledge_base_async()` | Own duplicate SQL, `KNOWLEDGE_BASE_MIN_SIMILARITY = 0.50`, no approved filter | Replace the inline SQL block with `find_similar_runbooks(session, query_embedding_list, limit=KNOWLEDGE_BASE_MAX_DOCUMENTS, minimum_similarity=KNOWLEDGE_BASE_MIN_SIMILARITY, require_approved=False)`; **behavior unchanged** |

`RUNBOOK_SIMILARITY_THRESHOLD` (old name, in `incident_intelligence.py`)
is removed in favor of importing `RUNBOOK_DUPLICATE_MERGE_THRESHOLD` from
the new module (re-exported from `incident_intelligence.py` for backward
compatibility with any other importer found in step 5.1 below).

### 4.3 Richer embedding text for incidents (fixes the "sparse query" half of the bug)

Today `IncidentDBModel.embedding` is computed once, in
`ensure_incident_for_alert()` / `ensure_incident_for_group()`, **before** RCA
exists (`f"{title}\nService: {service}\n{error_logs}"`), and is never
recomputed. That same frozen embedding is later reused by
`get_similar_resources_for_incident()` to drive the panel, long after the
RCA (with root cause, evidence, resolution steps) has been written.

**Change:** `update_incident_rca()` (called once, right after RCA is parsed,
from both `incident_sync_job.py` and `group_incident_sync_job.py`) will
recompute and overwrite `incident.embedding` using the richer, now-available
RCA content:

```python
async def update_incident_rca(session, incident_id, rca):
    incident = await session.get(IncidentDBModel, incident_id)
    ...
    incident.root_cause_summary = rca.root_cause_summary
    incident.evidence_collected = rca.evidence_collected
    incident.confidence_level = rca.confidence_level
    incident.confidence_reasoning = rca.confidence_reasoning
    incident.resolution_steps = rca.resolution_steps
    incident.updated_at = datetime.now(timezone.utc)

    # NEW: re-embed with the now-available RCA text so later similarity
    # lookups (Similar Approved Runbooks panel, Similar Incidents) compare
    # like-for-like against runbook/incident content instead of a sparse
    # pre-investigation alert label.
    try:
        rca_text = (
            f"{incident.title}\nService: {incident.service_name}\n"
            f"{rca.root_cause_summary}\n"
            + "\n".join(rca.evidence_collected)
        )
        incident.embedding = await embed_text(rca_text)
    except Exception:
        logger.exception(
            f"incident_id={incident.id} -> Failed to refresh embedding after RCA; "
            "keeping pre-RCA embedding"
        )
    ...
```

This is a **best-effort, non-blocking** step (wrapped in try/except,
consistent with the existing pattern in `get_similarity_context_for_alert`)
so an embedding-provider hiccup never fails incident-sync or leaves
`incident_intelligence_status` stuck.

Why this is safe:
- `incident.embedding` is only ever read by `_similar_incidents()` (matches
  against `status == 'resolved'` rows only) and
  `get_similar_resources_for_incident()` (reads the current incident's own
  embedding to search runbooks/other incidents). Both only benefit from a
  richer vector; no other code path depends on the embedding's exact
  pre-RCA value.
- `get_similarity_context_for_alert/group` (the **pre-RCA** prompt-context
  path) computes its **own, separate, throwaway** embedding from the alert
  object directly — it does **not** read `incident.embedding` — so it is
  completely unaffected by this change (RCA doesn't exist yet at that point,
  so there is nothing richer to embed there; left as-is, confirmed non-goal).

### 4.4 Threshold calibration

`RUNBOOK_DISPLAY_SIMILARITY_THRESHOLD = 0.60` above is a **starting point**,
not a derived value — there's no existing evidence in this codebase for the
"correct" cutoff once the embedding text changes. Before merging:

1. Run the three demo alerts (`/alerts/1`, `/alerts/2`, `/alerts/3`) against
   a seeded backend with the embedding + threshold changes applied, log the
   actual `similarity_score` the three known-relevant runbooks score at
   post-fix, and set the threshold just below the lowest true positive,
   with margin — not below 0.5 (to avoid drifting into
   `KNOWLEDGE_BASE_MIN_SIMILARITY` recall territory for an "approved,
   confidently similar" panel).
2. Add a regression test (`test_incident_intelligence.py`) asserting the
   richer RCA-based embedding text format via a mocked `embed_text`, so a
   future refactor can't silently revert to the sparse text.

## 5. Implementation plan (step-by-step PRs/commits)

All on branch `feature/unify-runbook-similarity-lookup`.

### Step 0 — Branch & scaffolding (done)
- [x] Branch created off latest `main`.

### Step 1 — Add the shared module, no behavior change yet
- Add `core/backend/src/server/services/runbook_similarity.py` with
  `find_similar_runbooks()`, `RUNBOOK_DUPLICATE_MERGE_THRESHOLD`,
  `RUNBOOK_DISPLAY_SIMILARITY_THRESHOLD` as designed above.
- Unit tests for `find_similar_runbooks()` directly (mocked session/rows,
  mirroring the existing style in `test_incident_intelligence.py`):
  - returns matches at/above threshold only (boundary case, mirrors existing
    `0.80`/`0.81`/`0.8001` pinned test style).
  - `require_approved=True` adds `is_active`/`needs_review` filters;
    `require_approved=False` does not (assert on the constructed `.where()`
    clause via SQLAlchemy compiled statement, or via a fake session that
    records the statement passed to `execute`).
  - respects `limit`.
- **No existing call site touched yet** — this step is purely additive and
  cannot regress anything.

### Step 2 — Migrate `incident_intelligence.py::_similar_runbooks()` to the shared helper
- Replace its internal SQL with a call to `find_similar_runbooks(...,
  require_approved=True)`.
- Update its 4 internal callers to pass `minimum_similarity` explicitly:
  - `get_similar_resources_for_incident` → `RUNBOOK_DISPLAY_SIMILARITY_THRESHOLD`
  - `get_similarity_context_for_alert` → `RUNBOOK_DISPLAY_SIMILARITY_THRESHOLD`
  - `get_similarity_context_for_group` → `RUNBOOK_DISPLAY_SIMILARITY_THRESHOLD`
  - `ensure_incident_for_alert` / `ensure_incident_for_group` → `RUNBOOK_DISPLAY_SIMILARITY_THRESHOLD` (unused return value, but kept consistent)
- Re-run `test_similar_runbooks_returns_only_matches_at_or_above_eighty_percent`
  unmodified against `_similar_runbooks(session, embedding,
  minimum_similarity=0.80)` (explicit now instead of relying on default) to
  confirm behavior-preserving refactor.
- Remove the now-unused module-level `RUNBOOK_SIMILARITY_THRESHOLD = 0.8`
  from `incident_intelligence.py`; re-export
  `RUNBOOK_DUPLICATE_MERGE_THRESHOLD as RUNBOOK_SIMILARITY_THRESHOLD` only if
  step 5.1 below finds other importers that are out of scope to touch in
  this PR.

### Step 3 — Migrate `runbook_generation.py`'s dedup check
- Replace the inline SQL block in `create_runbook_proposal_from_incident`
  with `find_similar_runbooks(session, query_embedding, limit=1,
  minimum_similarity=RUNBOOK_DUPLICATE_MERGE_THRESHOLD,
  require_approved=True)`, then take `matches[0]` if present (preserves
  "single best match" semantics — note: `find_similar_runbooks` returns a
  list already filtered/sorted by distance ascending, so `matches[0]` is
  equivalent to the old `.limit(1)` + threshold-check pattern).
- Re-run `test_proposal_uses_eighty_percent_duplicate_threshold` and the
  other `create_runbook_proposal_*` tests unmodified to confirm no behavior
  change.

### Step 4 — Migrate `knowledge_rag.py`'s agent tool query
- Replace its inline SQL block with `find_similar_runbooks(session,
  query_embedding_list, limit=KNOWLEDGE_BASE_MAX_DOCUMENTS,
  minimum_similarity=KNOWLEDGE_BASE_MIN_SIMILARITY,
  require_approved=False)`.
- Re-run `test_knowledge_rag.py` unmodified; add one new test asserting
  `require_approved=False` still returns a runbook with `needs_review=True`
  (today's behavior) to lock in that this migration didn't silently add the
  approved-only filter.

### Step 5 — Incident re-embedding on RCA completion
- Implement the `update_incident_rca()` change from §4.3.
- New unit test: mock `embed_text`, call `update_incident_rca`, assert it
  was invoked with a string containing `root_cause_summary` and each
  `evidence_collected` entry, and that `incident.embedding` was set to the
  mocked return value.
- New unit test: mock `embed_text` to raise, assert `update_incident_rca`
  still sets all RCA fields and does not raise (best-effort re-embed must
  never break the sync job).
- Verified: `core/backend/src/triage_incident_intelligence/tests/test_incident_sync_job.py`
  and `.../tests/test_group_incident_sync_job.py` both mock out
  `update_incident_rca` entirely (`new=AsyncMock()`) rather than asserting on
  its internals, so this change requires **no edits** to either file — only
  the new unit tests described above, added directly to
  `test_incident_intelligence.py` where `update_incident_rca` is exercised
  for real.

### Step 6 — Threshold calibration against the demo environment
- Deploy the branch to a throwaway demo VM (`demo-create.yml` with a scratch
  `demo_name`), replay alerts 1/2/3 (or re-trigger the corresponding faults),
  and record actual similarity scores for the three known-good runbook
  matches.
- Adjust `RUNBOOK_DISPLAY_SIMILARITY_THRESHOLD` if needed based on real
  scores (keep a safety margin above `KNOWLEDGE_BASE_MIN_SIMILARITY`).
- Tear down the scratch demo (`demo-destroy.yml`).
- Confirmed importers of the old `RUNBOOK_SIMILARITY_THRESHOLD` name, for
  Step 2's "re-export if needed" check: only `incident_intelligence.py`
  (definition) and `runbook_generation.py` (import). No other module
  imports it, so Step 2 can remove the old name outright — no backward-compat
  re-export is needed.

### Step 7 — Full regression pass
- `pytest core/backend/src/server/services/tests/test_incident_intelligence.py`
- `pytest core/backend/src/triage/agent_tools/tests/test_knowledge_rag.py`
- `pytest core/backend/src/alert_grouping/tests/test_group_triage_service.py`
- `pytest core/backend/src/triage/tests/test_triage_job.py`
- `pytest core/backend/src/triage_incident_intelligence/tests/` (incident
  sync job tests — exact path to confirm in step 5.1)
- Full backend suite once targeted tests pass, since this touches a shared
  service module imported by multiple subsystems (triage, alert grouping,
  incident intelligence, runbook generation).
- No frontend changes are planned, so no new frontend test run is required
  beyond confirming (manually, via the demo VM in Step 6) that the panel
  renders the same way with real (non-empty) data.

## 6. Risk analysis & mitigations

| Risk | Mitigation |
|---|---|
| Lowering the panel's threshold introduces false-positive "approved runbook" suggestions shown to users | New threshold is calibrated against real embeddings (Step 6) before merging, and kept well above the no-filter recall threshold (0.50) used by the agent tool |
| Accidentally lowering the **dedup-merge** threshold, causing an auto-generated runbook proposal to silently overwrite an unrelated existing runbook | Dedup path gets its own untouched named constant (`RUNBOOK_DUPLICATE_MERGE_THRESHOLD = 0.80`) and its own explicit call site; existing pinned test `test_proposal_uses_eighty_percent_duplicate_threshold` re-run unmodified to prove behavior is unchanged |
| Re-embedding `incident.embedding` post-RCA changes `_similar_incidents` matching for *other*, future incidents querying against this one | This can only improve match quality (richer, RCA-based text vs. sparse pre-investigation text for the same is-this-incident-resolved-and-similar question); no caller depends on the embedding's specific pre-RCA value, confirmed by the investigation's call-site audit (§4.3) |
| Embedding-provider failure during the new re-embed step breaks incident sync | Wrapped in try/except, falls back to keeping the existing (pre-RCA) embedding, mirrors the existing best-effort pattern already used in `get_similarity_context_for_alert` |
| Shared `find_similar_runbooks()` introduces a subtle regression in one of the three call sites during refactor | Each migration step (2/3/4) is isolated to one call site, with its existing test suite re-run **unmodified** immediately after, specifically to catch an accidental behavior change before moving to the next call site |
| Frontend breaks because of a response-shape change | No response model changes planned; `similar_runbooks` keeps the exact same `{id, title, content, similarity_score}` shape consumed by `RemediationStepsTab.tsx` / `GroupRemediationStepsTab.tsx` |
| Existing resolved incidents created before this change keep their stale, sparse embedding forever | Out of scope for this PR (no retroactive backfill) — flagged as a follow-up; new incidents self-heal automatically at RCA time. Call out explicitly in the PR description so it isn't mistaken for "all incidents fixed" |
| Import cycle between the new module and `incident_intelligence.py` / `knowledge_rag.py` | New module only imports `RunbookDBModel` and SQLAlchemy — no imports from `incident_intelligence.py` or `triage/*`, so it can be imported by both without risk of a cycle |

## 7. Open questions for follow-up (explicitly out of scope here)

1. Should `get_similarity_context_for_alert/group`'s pre-RCA prompt context
   also move to `KNOWLEDGE_BASE_MIN_SIMILARITY` (0.50) instead of the new
   display threshold, since it's feeding an LLM (recall-friendly) rather
   than a human (precision-friendly)? Left as `RUNBOOK_DISPLAY_SIMILARITY_THRESHOLD`
   for this PR to keep the change minimal and auditable; worth revisiting
   once the display threshold is calibrated.
2. Should existing resolved incidents be backfilled with a richer embedding
   via a one-off admin script (mirroring the `runbook_maintenance_job.py`
   pattern)? Not included here; propose as a fast-follow if the demo/prod
   data shows stale incidents still under-matching.
3. `ensure_incident_for_alert/group` compute a `similar_runbooks` return
   value that both callers immediately discard — candidate for removal as a
   minor efficiency cleanup, intentionally left untouched here to keep this
   PR focused on correctness, not performance.
