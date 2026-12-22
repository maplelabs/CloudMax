# Incident Intelligence — Functional Workflow (AS-IS vs TO-BE)

Source: PR #118 (`feature/incident-intelligence`), branch currently open against `main`.
This document maps the 5 requested capabilities to what PR #118 actually built, what's
broken/missing per code review, and the target behavior after the fix plan in
`TECHNICAL_SPEC.md` and `IMPLEMENTATION_PLAN.md` is applied.

`main` already has the **Remediation Steps** feature (PR #119, merged as `490bf9fb`). This
plan treats remediation as a fixed architectural precedent to copy, not something to touch:
async, feature-flagged, decoupled-from-triage, fail-open-without-blocking-triage. Incident
Intelligence must follow the exact same shape so the two async post-triage jobs behave
consistently and neither can regress the other.

---

## Requirement 1 — Automatic draft runbook on a clear root cause

### AS-IS (PR #118 today)
```mermaid
sequenceDiagram
    participant TJ as triage_job.py
    participant Incident as incidents table
    participant User as Engineer (UI)
    participant API as POST /incidents/{id}/runbook-proposals
    participant Gen as runbook_generation.py

    TJ->>Incident: update_incident_rca(structured_rca)
    Note over TJ,Incident: Triage ends here. No proposal is<br/>ever generated automatically.
    User->>API: clicks "Generate runbook proposal" button
    API->>Gen: create_runbook_proposal_from_incident(incident_id)
    Gen-->>API: RunbookProposal (NEW or UPDATE)
```
**Gap:** requirement says "the system automatically writes a draft runbook" — today a human
must always remember to click a button per incident. Nothing observes RCA completion.

### TO-BE
```mermaid
sequenceDiagram
    participant TJ as triage_job.py / group_triage_job.py
    participant Incident as incidents table
    participant Hook as incident_intelligence.py<br/>maybe_auto_propose_runbook()
    participant Gen as runbook_generation.py
    participant Queue as RQ queue: triages_to_evaluate-style<br/>(new: incident_intelligence)

    TJ->>Incident: update_incident_rca(structured_rca)
    TJ->>Hook: after commit, if confidence_level == "High"
    Note over Hook,Incident: Fires immediately here — NOT gated on<br/>incident.status/resolution (see correction below)
    Hook->>Queue: enqueue_runbook_proposal_job(incident_id)
    Note over Queue: Same decoupling pattern as<br/>enqueue_remediation_job — never<br/>inline, never blocks triage job runtime
    Queue->>Gen: create_runbook_proposal_from_incident(incident_id)
    Note over Gen: Guard relaxed to require only<br/>root_cause_summary + confidence_level present<br/>(no longer requires status==resolved/rca_verified)
    Gen-->>Incident: RunbookProposal row (status=pending)
    Note over Gen: Human-triggered "Generate proposal"<br/>button now works on ANY incident with an RCA<br/>(widened, not narrowed)
```
- Trigger condition: `structured_rca.confidence_level == "High"` only (clarified with
  stakeholder — "clear root cause" = High confidence). Medium/Low confidence incidents keep
  the existing manual button as their only path, since the evidence for those is explicitly
  incomplete per the prompt's own confidence rubric.
- **Correction (caught by stakeholder question, see TECHNICAL_SPEC.md §3.0):** this trigger is
  deliberately **decoupled from incident resolution**. PR #118's `create_runbook_proposal_from_incident`
  originally required `status == "resolved" and rca_verified` (confirmed at commit `1c3325dc`)
  — which only a human action (`POST /{id}/resolve`) can ever set. Had the auto-trigger fired at
  RCA-completion time against that original guard, it would have raised `ValueError` on every
  single call, since resolution hasn't happened yet. **Re-verified against the live branch
  tip (`ebd02869`)**: this guard has already been dropped — apparently as an unreviewed
  side-effect of a later merge-conflict resolution (`c9835210`), not a deliberate fix — so no
  code change is needed here, only a regression test locking in the current (correct) shape, so
  a future rebase can't silently reintroduce the old guard the same accidental way this one was
  removed. Incident resolution now has a single, separate purpose — feeding `_similar_incidents`
  (Requirement 4) — and no longer has anything to do with runbook-proposal eligibility.
- Runs as its **own RQ job**, enqueued only after the triage/group-triage transaction that
  updated the incident has already committed — mirrors `enqueue_remediation_job`'s shape
  (see `triage_job.py:339-371` on `main`), **except** for one required correction: see
  `RUNBOOK_GENERATION_WORKFLOW.md`'s "Second race condition" note — `remediation_status` must
  be committed before *either* new job is enqueued, which the existing remediation code doesn't
  currently guarantee for a second, independent consumer. A failure to auto-propose never fails
  triage.
- Idempotent: reuses the existing "one pending proposal per incident" guard already in
  `request_runbook_proposal`/`create_runbook_review_proposal`, now made race-safe (see spec).
- The manual "Generate runbook proposal" button is **not removed** — it remains the only path
  for Medium/Low confidence incidents, and a safety-valve if auto-proposal failed/was skipped.

---

> **See `RUNBOOK_GENERATION_WORKFLOW.md` for the full end-to-end runbook generation + dedup
> diagram**, including a second dead-code path (`create_runbook_draft`/`find_similar_runbooks`)
> discovered while tracing this flow in detail — it's unreachable today and scheduled for
> deletion alongside `incident_outbox_events`, not merged into the live flow.

## Requirement 2 — Review screen (Approve / Edit & Approve / Reject)

### Verdict: already correct, no functional change needed.
`runbook-review.tsx` (`/runbooks/review`) already lists pending proposals, shows the source
incident (RCA, evidence, timeline, error logs) and a diff against the current runbook, with
all three actions wired to `approve`/`reject` endpoints. This plan only:
- Makes `approve_runbook_proposal` / `reject_runbook_proposal` race-safe (see spec §4).
- Ensures auto-generated proposals (Requirement 1) show up in the same queue with the same
  UI — no new screen needed, the existing one already generalizes over proposal source.

---

## Requirement 3 — Version history (who/when, view/restore)

### Verdict: already correct, no functional change needed.
`runbook_versions` (immutable via DB trigger, `approved_by` FK, `restored_from_version_id`)
and the frontend version list + restore action are complete and match the requirement as
written. No changes planned here beyond the general regression test pass.

---

## Requirement 4 — Usage-based + drift-based staleness flagging

### AS-IS (PR #118 today)
```mermaid
sequenceDiagram
    participant Orchestrator
    participant RAG as search_in_knowledge_base_async()
    participant UI as Runbook library (human browsing)
    participant API as GET /runbooks/{id}
    participant DB as runbooks table

    Orchestrator->>RAG: actually retrieves & uses runbook during investigation
    Note over RAG,DB: record_runbook_usage() is NEVER called here.<br/>Real investigation usage is invisible.

    UI->>API: human clicks into a runbook out of curiosity
    API->>DB: record_runbook_usage(event_type="view")
    Note over DB: usage_count++ / last_used_at=now<br/>...for a page view, not an investigation
```
**Gap:** the staleness scan (`scan_runbooks_for_review_async`, unused-90-days OR
deployment-drift) is itself correct, but it's fed a false signal: a runbook that silently
drives every investigation via RAG looks "stale" (never recorded), while one a human merely
opened in the library looks "fresh."

### TO-BE
```mermaid
sequenceDiagram
    participant Orchestrator
    participant RAG as search_in_knowledge_base_async()
    participant DB as runbooks table
    participant Scan as scan_runbooks_for_review_async()<br/>(daily job, unchanged)

    Orchestrator->>RAG: query knowledge base
    RAG->>RAG: LLM selects relevant runbooks (selected_docs)
    RAG->>DB: record_runbook_usage(event_type="investigation",<br/>runbook_id=doc.runbook_id, actor_user_id=None)
    Note over RAG,DB: Fire-and-forget per selected runbook,<br/>after the response is already built —<br/>never delays the RAG answer or fails the tool call

    Scan->>DB: read last_used_at / usage_count
    Note over Scan: Now reflects real investigation usage<br/>+ the existing human "view"/"link" signals
```
- Hook point: `search_in_knowledge_base_async` in
  `core/backend/src/triage/agent_tools/knowledge_rag.py`, right after `selected_docs` is
  finalized (post similarity/limit filtering, i.e. the runbooks actually handed to the LLM
  as context) — call `record_runbook_usage(event_type="investigation", runbook_id=..., actor_user_id=None, incident_id=None)` for each.
- Decision (clarified): silent signal only — no new UI surface for "used in N
  investigations." It only feeds `usage_count`/`last_used_at`, which `scan_runbooks_for_review_async` already reads.
- Existing `view` and `link` usage events are **kept** (they're still legitimate weaker
  signals of relevance), not replaced — `investigation` is additive.
- Must not block or fail the RAG tool: wrapped in its own try/except, logged on failure,
  never raised — a usage-tracking bug must never break alert investigation.

---

## Requirement 5 — Duplicate detection before saving a draft

### Verdict: already correct, no functional change needed.
80%-cosine-similarity threshold routing to UPDATE vs NEW is implemented and unit-tested
(`test_proposal_uses_eighty_percent_duplicate_threshold`). The fix in Requirement 4
(`_similar_incidents` resolved-only filter, see spec) tightens the *incident* similarity
search used for RCA context — it is a separate query from the *runbook* duplicate-detection
query in `runbook_generation.py`, which is unaffected and already correct.

---

## Review-driven fixes folded into this plan (not separate "nice to haves")

These were identified in code review and must ship together with the above, because several
of them are prerequisites for the requirements above to be safe to turn on at all:

0. **Missing model re-exports (blocking, more severe than every other item below — found via an
   actual Python import, not code reading)** — `models/db/__init__.py` never re-exports the 8
   model classes this feature added (`IncidentDBModel`, `IncidentAlertDBModel`, etc.). This isn't
   just a new-feature bug: `src.triage.triage_job`, the module that runs every alert triage in
   the system today, transitively imports these missing names and **cannot be imported at all**
   on this branch as it stands — verified directly with `import src.triage.triage_job` against
   the real dependency set. Fixed by adding the missing re-exports to `models/db/__init__.py`
   (see `IMPLEMENTATION_PLAN.md` Phase 0 step 0) plus a permanent plain-import smoke test, since
   this class of bug is invisible to both code review and any test that mocks the DB layer.
1. **Migration head conflict (blocking)** — `c3f8a2d71e64` must be rebased onto the real
   current `main` head after remediation's migrations, not the stale `d2f6a8b1c4e7`/`6aca1dea6791` chain.
2. **Embedding call is a hard dependency of core triage** — must become async/best-effort,
   matching remediation's decoupling, so an embedding-provider outage can never fail triage.
3. **Strict JSON RCA contract has no fallback** — a malformed LLM response must degrade to
   "unstructured RCA saved, incident intelligence skipped," not fail the whole triage.
4. **`_similar_incidents` missing `status = 'resolved'` filter** — also fixes the dead HNSW
   partial index (`idx_incidents_embedding_hnsw` is scoped `WHERE status = 'resolved'`).
5. **No UI to resolve/verify an incident** — `useResolveIncident` exists but is never
   rendered; without this, requirement 4's "resolved" filter would make `_similar_incidents`
   permanently return nothing.
6. **Dead `incident_outbox_events` schema** — remove it; it's never written to.
7. **Race conditions** in `append_runbook_version` and `create_runbook_review_proposal`.
8. **Feature flag** — `incident_intelligence_enabled`, default **OFF**, matching
   `remediation_generation_enabled`'s rollout pattern, so merging this PR causes zero
   behavior change for existing deployments until an admin opts in via Setup.
9. **Remediation integration (newly found gap)** — approving/rejecting a remediation step
   currently has zero effect on runbook content; the runbook prompt sources "resolution steps"
   from the orchestrator's own unreviewed RCA guess and mislabels it "verified." Fixed by
   pulling in `RemediationStepApproval`-approved steps as a clearly separate, labeled section,
   and by gating auto-proposal on remediation approval when remediation was generated for that
   triage (see `TECHNICAL_SPEC.md` §9 and `RUNBOOK_GENERATION_WORKFLOW.md`).
10. **Commit-ordering race between the two new async triggers and `remediation_status`
    (newly found gap)** — `triage_job.py` enqueues the remediation job *before* writing
    `remediation_status`, and this plan's own ordering (incident-sync job enqueued before that
    block) means the incident-sync job would almost always read `remediation_status` as still
    unset, permanently misclassifying every Mode B incident as Mode A (see fix #9's gating
    would silently never activate). Fixed by committing `remediation_status` as its own write
    before either async job is enqueued (`TECHNICAL_SPEC.md` §1.2, `IMPLEMENTATION_PLAN.md`
    Phase 2 step 2).
