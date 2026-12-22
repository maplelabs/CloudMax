# Incident Intelligence — Technical Spec (Fix Plan for PR #118)

Branch: amend `feature/incident-intelligence` in place (PR #118 stays open, same PR).
Baseline: rebase onto current `main` (which already includes remediation, PR #119/#490bf9fb,
and the `d2`→`6aca1dea6791` migration-chain fix).

## -1. Blocking prerequisite, found via a real import, not code reading

**The branch cannot be imported at all today.** `core/backend/src/server/models/db/__init__.py`
re-exports 12 model classes but was never updated for the 8 classes PR #118 added in
`models/db/incident_intelligence.py` (`Incident`, `IncidentAlert`, `IncidentTimelineEvent`,
`RunbookProposal`, `RunbookVersion`, `RunbookUsageEvent`, `ServiceDeployment`,
`TrackedService`). Verified directly: with the real dependency set installed,
`import src.triage.triage_job` — the module that runs every alert triage in the system, not
just the new feature — raises `ImportError: cannot import name 'IncidentAlertDBModel' from
'src.server.models.db'`, because it transitively imports `server/services/incident_intelligence.py`,
which imports the missing aliases directly from the package. `server/apis_v1/incidents.py` and
`server/apis_v1/runbook_proposals.py` are broken the same way — **confirmed, not presumed**:
`server/web.py` (the actual FastAPI app module) imports both of their routers at module level
(`from src.server.apis_v1.incidents import router as v1_incidents_router`, line 23, and an
analogous line 25 for `runbook_proposals`) and registers them with `app.include_router(...)`.
So `import src.server.web` also fails today. **The blast radius is the entire backend — both
the API server process and every worker process (via `triage_job.py`) — not an isolated code
path.** See `IMPLEMENTATION_PLAN.md` Phase 0 step 0 for the exact fix (add the missing
re-exports to `models/db/__init__.py`) — this must land before the Phase 0 rebase, since
there's no point testing a rebase against a branch that can't import in the first place.

## 0. Guiding architecture decision

**Incident Intelligence must be structurally identical in risk profile to Remediation:**
an optional, feature-flagged, best-effort enhancement that runs *after* triage commits,
never inside the triage transaction, and can fail without the engineer ever noticing anything
except "incident intelligence wasn't generated for this one." Every fix below exists to make
that true — PR #118 as submitted violates it twice (hard embedding dependency, hard JSON
parse dependency). **The JSON-parse dependency's blast radius is worse for groups than alerts**
(verified against live code): for an alert, an unguarded `parse_structured_rca` failure leaves
that one triage as `ERROR`. For a group, the same failure is called *inside*
`group_triage_service.py:277`, unguarded, before the orchestration function even returns — so
it propagates into `group_triage_job.py`'s generic failure handler, which resets the group to
`"pending"` and retries the **entire** (10–30+ minute) orchestrator run up to 3 times before
permanently failing the group and every alert in it. See §1.2 and `IMPLEMENTATION_PLAN.md`
Phase 2 steps 4–7 for the fix and its dedicated group-level regression test.

```
triage_job.py (alerts)  /  group_triage_service.py + server/async_workers/group_triage_job.py (groups)
   │
   ├─ 1. Run orchestrator, get final_analysis_content (unchanged, always succeeds)
   ├─ 2. triage_record.status = SUCCESS; commit            (unchanged — existing behavior)
   ├─ 3. IF incident_intelligence_enabled():
   │        try: build_incident_from_triage(triage_id)      (NEW — fully isolated, own try/except)
   │        except: log + continue (triage already succeeded)
   ├─ 4. IF remediation_generation_enabled(): enqueue_remediation_job(...)   (existing, unchanged)
```

**File-split note (verified against the live branch, not symmetric between alerts and
groups)**: for individual alerts, steps 1–4 above all happen in one file, `triage_job.py`. For
alert groups, step 1 (and today's PR #118 inline incident-building call) happens in
`group_triage_service.py` (which only runs the orchestrator), while steps 2–4 (the
post-success commit, remediation enqueue, and this plan's new incident-sync enqueue) happen in
a *different* file, `server/async_workers/group_triage_job.py` (the job wrapper that calls
`group_triage_service.py` and then runs its own post-success logic at lines 274–285). Every
"post-success-commit" instruction in §1.2 below means `group_triage_job.py` for the group case,
not `group_triage_service.py`.

Step 3 itself is further split into a **synchronous, cheap, best-effort** part (ensure an
`incidents` row exists, minimal context) and a **background job** for the expensive parts
(embedding + similarity search + RCA structuring). See §1.

---

## 1. Decouple incident intelligence from the triage critical path

### 1.1 New feature flag: `incident_intelligence_enabled`
- Same pattern as `is_remediation_generation_enabled()` in
  `core/backend/src/server/utilities/config.py`: reads from `app_config` DB row (CONFIG_DB
  mode) or env var `INCIDENT_INTELLIGENCE_ENABLED` (fallback mode), **fail-closed** on DB
  errors (same fix already applied to the remediation flag during PR #119 review — reuse that
  helper's shape verbatim).
- Default: **OFF**. New migration adds the column with `server_default=false`.
- Exposed in `core/frontend/src/components/setup/` as
  `IncidentIntelligenceToggle.tsx`, wired through `types/config.ts` /
  `setup/utils.ts` exactly like `RemediationGenerationToggle.tsx`.
- Every new code path introduced by this PR (RCA JSON contract, incident creation,
  embedding, auto-proposal, usage hook) is gated behind this flag. **When OFF, the orchestrator
  prompt reverts to the pre-#118 free-text `<final_response_format>` in `prompts.py`** — i.e.
  the strict JSON contract is itself conditional, not just its consumption. This is the single
  most important change versus the current PR #118 diff, because it's what makes "merge causes
  zero regression" literally true rather than aspirational.

### 1.2 Split `ensure_incident_for_alert` / `ensure_incident_for_group`
Today (PR #118) these do synchronous embedding + similarity search + incident upsert *before*
the orchestrator even runs, unguarded, inside the main triage try/except.

**New shape (file split corrected — verified against the live branch, see §0's note above):**
- `triage_job.py` (alerts) / `group_triage_service.py` (groups, where the orchestrator and
  today's inline incident-building call live), **before** building the orchestrator prompt:
  call `get_similarity_context_for_prompt(alert/group)` wrapped in its own try/except with a
  short timeout. On any failure (embedding down, timeout, bad config) → returns `""` (empty
  context) and logs a warning. The orchestrator prompt's
  "SIMILAR SUCCESSFULLY TRIAGED INCIDENTS..." section becomes optional/omittable — the prompt
  template in `prompts.py` must render sensibly with an empty block, not "SIMILAR INCIDENTS:\n\n"
  dangling.
- **Correction (found reviewing Phase 4's Mode A/B dependency on `remediation_status`)**:
  `triage_job.py`'s existing remediation block enqueues `enqueue_remediation_job()` **before**
  it sets `triage_record.remediation_status = Status.QUEUED`, and that assignment isn't
  committed until several lines later (`triage_job.py:339-363`). The group case has the exact
  same ordering bug in a different file: `server/async_workers/group_triage_job.py:274-285`
  calls `enqueue_group_remediation_job()` then sets `group.remediation_status = Status.QUEUED.value`
  afterward. If the new incident-sync enqueue is positioned before either of these blocks (as
  originally planned, to match the existing diagram's hook ordering), the incident-sync job can
  start running — on a different worker, reading `remediation_status` in its own fresh DB
  session — before that commit has happened, and will see it still unset even though
  remediation *is* enabled and about to run. That silently selects Mode A (§9.2) instead of
  Mode B essentially every time, defeating the entire remediation-gating feature, **for both
  alerts and groups**. **Fix, applied in both files**: compute and commit
  `remediation_status = Status.QUEUED if is_remediation_generation_enabled() else None` as its
  own, first, synchronous write+commit in this section — *before* either
  `enqueue_remediation_job()`/`enqueue_group_remediation_job()` or the new incident-sync enqueue
  is called. Only after that commit lands do both jobs get enqueued (their relative order no
  longer matters, since the signal either job might read is already durable).
  **Implementation note**: this pre-commit is speculative when the flag is on — it does not yet
  know whether the remediation enqueue call itself will succeed. The existing try/except around
  that call (which today sets `remediation_status = Status.ERROR` if enqueueing raises, in both
  files) must be **kept as-is, not removed** — it now simply issues a second commit correcting
  an already-QUEUED value to `ERROR` on the rare enqueue failure, instead of being the only
  write. Don't "simplify" this into a single write once the pre-commit is added; the two-commit
  sequence is intentional, in both files. **Type detail, verified against the live code**: the
  two models don't store this field identically — `triage_record.remediation_status` is
  assigned the `Status` enum member directly (`Status.QUEUED`), while `group.remediation_status`
  is assigned `Status.QUEUED.value` (the string) — match each file's existing convention
  exactly; don't copy one file's assignment style into the other.
- **After** the triage/group-triage status is committed as SUCCESS (`triage_job.py` for alerts;
  `group_triage_job.py` for groups — **not** `group_triage_service.py`, which never reaches this
  point since it only runs the orchestrator and returns before any post-success commit happens),
  and after the `remediation_status` pre-commit above: call `enqueue_incident_sync_job(triage_id)`
  / `enqueue_group_incident_sync_job(group_id)` — a brand-new RQ job
  (`core/backend/src/triage_incident_intelligence/incident_sync_job.py`,
  module naming mirrors `triage_remediation/`) that does, in its own DB session:
  1. `parse_structured_rca(triage_record.root_cause_summary)` — **wrapped in try/except**; on
     `ValueError` (malformed JSON), log, set `triage_record.incident_intelligence_status = ERROR`,
     and return. **Triage status is never touched** — it's already SUCCESS and stays SUCCESS.
  2. On success: `ensure_incident_for_alert/group(...)`, `update_incident_rca(...)`, embed
     + upsert. Any exception here is caught the same way.
  3. If `structured_rca.confidence_level == "High"`: enqueue the auto-proposal job (§3).
- This means **the orchestrator's final response format change is the only thing that still
  happens synchronously** (because the prompt has to be set before the orchestrator runs), and
  it is itself flag-gated (§1.1) so when the flag is off nothing about the existing triage
  behavior changes at all — same prompt, same free-text `root_cause_summary`, same remediation
  behavior as today's `main`.

### 1.3 Why not just try/except the *existing* inline calls instead of a new job?
Considered and rejected: the embedding + 2 similarity queries + LLM-judged structuring add
meaningful latency (the whole point of remediation's own async split was to keep the Remedy
Agent's LLM call off triage's critical path — same argument applies here, arguably more so
since this PR adds a *second* LLM call, for JSON structuring, that would otherwise also sit on
the critical path). Mirroring remediation's job split gets both correctness (no hard
dependency) and performance (no added triage latency) for free.

---

## 2. Migration chain fix

- Rebase `core/backend/src/migrations/versions/c3f8a2d71e64_incident_intelligence_runbooks.py`:
  `down_revision` → current `main` head (re-verify with `alembic heads` after rebase, must be
  pulled fresh since remediation's migrations may have advanced it again since this review).
- Delete `e84c2a91f7d3_incident_intelligence_merge.py` entirely — it only existed to reconcile
  a branch point that no longer exists once `c3f8a2d71e64` is rebased onto the real head.
- Add the new `incident_intelligence_enabled` column to `app_config` in the **same migration**
  as the rest of PR #118's schema (don't add a second migration for one column — keep the
  chain short).
- Verification gate (must pass before every push to the branch, add to CI if not already
  present for migrations): `alembic heads` → exactly one head; `alembic upgrade head` on a
  throwaway DB from `main`'s current schema succeeds cleanly.

---

## 3. Requirement 1 — automatic draft runbook on High confidence

### 3.0 Decouple runbook-proposal eligibility from incident resolution (important correction —
now re-verified against the live branch, see update below)
**Update after re-checking the live branch (`feature/incident-intelligence` @ `ebd02869`)**: at
the commit this plan originally analyzed (`1c3325dc`), `create_runbook_proposal_from_incident()`
did hard-require `incident.status != "resolved" or not incident.rca_verified or not
incident.root_cause_summary` (confirmed via `git show 1c3325dc:.../runbook_generation.py`).
**That guard no longer exists in the current branch tip** — it was silently dropped somewhere
during the later `c9835210 "fix conflicts"` merge commit, apparently as an unreviewed
side-effect of conflict resolution rather than a deliberate decision (confirmed: the live
`create_runbook_proposal_from_incident()` today only checks `incident is None or not
incident.root_cause_summary`, and the manual-trigger endpoint `request_runbook_proposal` in
`apis_v1/incidents.py` has the same, resolution-independent check). **Practical consequence for
this plan**: Phase 3 step 1's "relax the guard" work is already a no-op on the current branch —
there is nothing left to relax. This should still be called out explicitly (not silently
skipped) when amending the PR, since an undocumented, conflict-resolution-driven behavior change
like this is exactly the kind of thing a reviewer should be told about rather than discover
later; it also means the decoupling *decision* below should be stated as "confirm/preserve
the already-correct current behavior," not "fix a live bug." The original bug this section
describes (`ValueError` on every auto-trigger call) was real as of `1c3325dc` and remains valid
motivation for *why* the system must never re-add such a guard — it's just no longer present
today, so there's no removal step left to perform, only a regression test to lock it in (see
Phase 3 step 4).

Original finding (still correct as historical context and as the reason this must never
regress): PR #118 at `1c3325dc` hard-required
`incident.status == "resolved" and incident.rca_verified` before `create_runbook_proposal_from_incident()`
would generate anything — and `status` only ever becomes `"resolved"` through the human-gated
`POST /{id}/resolve` endpoint. Had that guard still been present when the auto-trigger fired
right after RCA parsing, it would have raised `ValueError` on every single call, since
resolution hasn't happened yet at that point. **Decision (clarified, and now already reflected
in the live code): decouple runbook-proposal eligibility from incident resolution entirely** —
these remain two independent gates serving two independent purposes:

| Gate | Purpose | Condition |
|---|---|---|
| Runbook proposal eligibility (this section) | Is the root cause clear enough to draft from? | `root_cause_summary` present **and** `confidence_level == "High"`. No dependency on `status`/`rca_verified`. |
| "Similar successful incident" RCA context (§4) | Is this incident trustworthy enough to feed *future* RCA prompts? | `status == "resolved" AND rca_verified == True` — unchanged, still human-gated via "Mark as Resolved." |

Concretely, the target guard shape is: `not incident.root_cause_summary or not
incident.confidence_level` — **this already matches the live branch's current guard**
(`incident is None or not incident.root_cause_summary`, in both `create_runbook_proposal_from_incident()`
and `request_runbook_proposal`), since `confidence_level` is always populated alongside
`root_cause_summary` by the same structured-RCA parse, so checking the latter alone is already
equivalent in practice. No code change is required here — only a regression test (Phase 3 step
4) asserting this guard shape is preserved, since §3.0 above found it was already accidentally
weakened once during a merge and nothing currently prevents it from being accidentally
re-tightened back to the old `1c3325dc` behavior during a future rebase/merge. The existing
manual "Generate runbook proposal" button already works on **any** incident with an RCA, not
only resolved ones, as a result.

### 3.1 Auto-trigger
- New function `maybe_auto_propose_runbook(session, incident)` in `incident_intelligence.py`,
  called at the end of the incident-sync job (§1.2 step 3) — i.e. immediately after RCA
  parsing completes, with no dependency on resolution — only if:
  - `incident_intelligence_enabled` is True, **and**
  - `structured_rca.confidence_level == "High"`, **and**
  - no pending proposal already exists for this incident (reuses the existing guard).
- Enqueues `enqueue_runbook_proposal_job(incident_id)` → new RQ job
  (`triage_incident_intelligence/runbook_proposal_job.py` — note: PR #118 separately has an
  unrelated *retired* outbox compatibility shim also named `runbook_proposal_job.py` under
  `server/async_workers/`, deleted in §6; the two are different packages and don't collide at
  the Python import level, so there's no ordering dependency between creating this file and
  deleting that one) that calls the existing `create_runbook_proposal_from_incident(session,
  incident_id)` with the relaxed guard from §3.0.
- This is additive only — the manual `POST /{incident_id}/runbook-proposals` endpoint and its
  button remain available for Medium/Low confidence incidents, and as a safety-valve if
  auto-proposal failed.
- Idempotency / race safety: see §7 (`create_runbook_review_proposal`'s pending-check gets the
  same `ON CONFLICT DO NOTHING`-based fix needed for the review-scan job, reused here too,
  since auto-proposal and a manual click could theoretically race).

---

## 4. `_similar_incidents` resolved-only filter + resolve UI

### 4.1 Query fix
`core/backend/src/server/services/incident_intelligence.py`, `_similar_incidents()`:
add `IncidentDBModel.status == "resolved"` to the `.where(...)` clause. This:
- Matches the stated design intent (only human-verified incidents feed future RCA context).
- Makes the query's predicate a subset of `idx_incidents_embedding_hnsw`'s partial-index
  predicate (`WHERE status = 'resolved' AND embedding IS NOT NULL`), so Postgres can actually
  use the ANN index instead of a full sequential distance scan. Verify with `EXPLAIN` in a
  test against a seeded table that the index is chosen (add this as an explicit assertion in
  `test_incident_intelligence.py`, not just a manual check).
- Existing test `test_similar_incidents_require_successful_triage_and_valid_rca` must be
  updated to assert `"incidents.status"` IS present with value `resolved`, inverting its
  current assertion.

### 4.2 Resolve/verify UI (prerequisite for 4.1 to ever return anything)
- `RootCauseTab.tsx` and `GroupRootCauseTab.tsx`: add a "Mark as resolved" action, visible only
  when `incident.status !== "resolved"`, wired to the already-defined (but currently unused)
  `useResolveIncident()` hook. UX: a confirm dialog requiring the engineer to affirm the RCA is
  correct (`verified: true` body param, matching the existing backend contract in
  `IncidentResolveRequest` — no backend change needed, it was fully built, just unreachable).
- Place it next to the existing "Generate runbook proposal" button, disabled while
  `incident.status === "resolved"` (endpoint already 409s on double-resolve; mirror that as a
  disabled state rather than relying on the error toast).
- Note: per §3.0, resolving an incident no longer has anything to do with whether a runbook
  proposal can be generated for it (that's gated on confidence alone, decoupled). Resolution's
  only remaining purpose is marking an incident trustworthy enough to be cited as a "similar
  past incident" in future RCA prompts (§4.1) — the UI copy on the "Mark as resolved" dialog
  should say exactly that, not imply it's required for runbook generation.

---

## 5. Usage tracking fix (Requirement 4)

- `core/backend/src/triage/agent_tools/knowledge_rag.py`,
  `search_in_knowledge_base_async`: after `selected_docs` is finalized (post similarity +
  hard-limit filtering, i.e. the exact set handed to the orchestrator as context), add:
  ```python
  for doc in selected_docs:
      runbook_id = doc.metadata.get("runbook_id")
      if runbook_id:
          try:
              async with async_db_session() as usage_session:
                  await record_runbook_usage(
                      usage_session, runbook_id=int(runbook_id),
                      event_type="investigation", actor_user_id=None,
                  )
                  await usage_session.commit()
          except Exception:
              logger.exception("Failed to record runbook usage for runbook_id=%s", runbook_id)
  ```
  own try/except per runbook, own DB session (the tool doesn't otherwise have one), never
  raises — a failure here must never degrade or fail the RAG answer itself.
- `event_type` check constraint on `runbook_usage_events` (already defined in PR #118's
  migration) must include `'investigation'` alongside `'view'` and `'link'` — confirm/extend
  the `CheckConstraint` list.
- No new API/UI surface (per clarified decision) — this purely feeds `usage_count` /
  `last_used_at`, already read by `scan_runbooks_for_review_async`.
- Gated behind `incident_intelligence_enabled` too (consistent with "flag off = zero PR #118
  behavior"), even though this part has no correctness dependency on the rest — keeps the
  flag's semantics simple ("one flag, one PR, one on/off switch").

---

## 6. Remove dead code & dead schema

- **Dead code (found tracing the runbook-generation flow at commit `1c3325dc`, see
  `RUNBOOK_GENERATION_WORKFLOW.md`) — already resolved upstream, re-verified against the live
  branch tip `ebd02869`:** `core/backend/src/server/services/runbook_generation.py` at
  `1c3325dc` contained a second, never-called draft-generation path — `create_runbook_draft`,
  `has_clear_root_cause`, `find_similar_runbooks`, `compute_runbook_similarity`,
  `extract_search_keywords`, `serialize_suggested_match_refs` — plus dedicated tests in
  `test_runbooks.py`. It parsed the *pre-#118* free-text `**Root Cause**:` format (incompatible
  with the new structured JSON RCA contract) and used a weaker lexical-similarity dedup (0.35
  threshold) with no human-verification gate. **Re-checking the live branch tip**: none of these
  six symbols exist anywhere in the current codebase — removed upstream (almost certainly via
  `1e7af056 "Revert runbook-draft-generation feature (#101, #105)"` flowing in from `main`).
  Nothing to delete; `IMPLEMENTATION_PLAN.md` Phase 3 step 0 is now a one-time grep-verification
  guard against this resurfacing via a bad rebase, not a deletion task.
- Drop `incident_outbox_events` table, its ORM model (`IncidentOutboxEvent`), and the
  migration block that creates it, from the PR's migration entirely (don't ship a
  create-then-never-use table).
- Delete `core/backend/src/server/async_workers/runbook_proposal_job.py` (the "compatibility
  no-op" shim for the retired outbox flow) — nothing calls it. It shares a basename, but not a
  package, with the new real auto-proposal job (§3), so this deletion has no ordering
  dependency on §3's work — it's simply dead code to remove.
- Remove the now-pointless `enqueue_pending_incident_outbox_events` cancel-stale-jobs logic in
  `schedule_incident_intelligence_jobs()` (nothing ever scheduled that job name in this PR,
  since it never shipped — confirm via grep before deleting, in case an earlier draft of the
  PR did schedule it transiently in a way that left orphaned RQ-scheduler entries in any
  already-deployed demo env; if so, keep a one-time cleanup cancel-by-name call and remove it
  in a follow-up).

---

## 7. Race-condition fixes

- `append_runbook_version` (`runbook_generation.py` or wherever version creation lives):
  wrap the `max(version_number) + 1` insert in a retry-on-`IntegrityError` loop (1 retry,
  re-read max, re-insert) — same pattern already used for
  `upsert_remediation_step_approval`'s `IntegrityError` recovery (PR #119, reuse that helper's
  shape).
- `create_runbook_review_proposal`: change the "no existing pending REVIEW proposal" check to
  rely on the unique partial index via `INSERT ... ON CONFLICT DO NOTHING RETURNING id`,
  returning `None` (treated as "already queued, skip") when the conflict fires, instead of
  letting a bare `IntegrityError` surface as an unhandled 500 from the daily scan job.

---

## 8. Test plan (must all pass before merge; this is the "no regression" gate)

### Existing-behavior regression (flag OFF — default state after merge)
- `test_triage_job.py`, `test_group_triage_job.py`: assert triage completes exactly as on
  current `main` today — free-text `root_cause_summary`, no `incidents` row created, no
  embedding calls made, remediation job still enqueued identically. These are the tests that
  prove "merging this PR changes nothing for existing deployments."

### New behavior (flag ON)
- `test_incident_intelligence.py` (extend existing file): add integration-style tests (mocked
  LLM/embedding, real DB session via existing test fixtures) for:
  - Malformed JSON RCA → triage still `SUCCESS`, `incident_intelligence_status = ERROR`,
    no `incidents` row crash.
  - Embedding call raising → same graceful degradation.
  - High confidence → auto-proposal job enqueued; Medium/Low → not enqueued, manual button
    still works.
  - `_similar_incidents` only returns `status='resolved'` rows; `EXPLAIN` shows HNSW index
    usage.
  - Two concurrent `create_runbook_review_proposal` calls for the same runbook → exactly one
    proposal row, no unhandled exception.
  - `record_runbook_usage(event_type="investigation")` increments `usage_count` without
    touching the RAG tool's return value, and tolerates a forced DB error without raising.
- `test_alembic_migrations` (new or existing CI step): `alembic heads` single head,
  `alembic upgrade head` clean run from `main`'s baseline.

### Manual/E2E (demo environment, `local-demo-create.yml`)
- One full run with the flag left OFF (default) — confirm demo environment behaves
  byte-for-byte like current `main` (spot-check a triage's `root_cause_summary` is still free
  text, remediation still generates).
- One full run with the flag turned ON via Setup — confirm: High-confidence alert auto-creates
  a proposal visible at `/runbooks/review`; resolving an incident makes it eligible as a
  "similar incident" on the *next* alert in the same service; an induced embedding-provider
  failure (wrong `AZURE_OPENAI_EMBEDDING_ENDPOINT`) does not fail triage, only incident
  intelligence for that alert.

---

## 9. Remediation integration (previously missing entirely)

**Finding**: PR #118 never reads `RemediationStepApproval` anywhere. The runbook-generation
prompt in `create_runbook_proposal_from_incident()` sources its "Resolution Steps" content
from `incident.resolution_steps` — which is set verbatim from the orchestrator's own
`StructuredRCA.resolution_steps` field the instant RCA parsing completes, **before any human
has reviewed anything**, and is misleadingly labeled `"Verified resolution steps"` in the
prompt text. Meanwhile the actual human-reviewed, per-step Approve/Edit/Reject audit trail
(`RemediationStepApproval`, keyed by `(subject_type, subject_id, step_index)`) is completely
unused by this feature. Approving or rejecting a remediation step today has **zero effect** on
runbook content. Fix, per stakeholder decision:

### 9.1 Content: both sources, clearly labeled (not a silent merge)
- New helper `get_approved_remediation_steps(session, incident)` in `incident_intelligence.py`:
  resolve the triage/group record(s) linked to the incident via `IncidentAlertDBModel`, derive
  `(subject_type, subject_id)` (`RemediationSubjectType.ALERT`/`.GROUP`), query
  `RemediationStepApproval` rows with `status == RemediationApprovalStatus.APPROVED`, and for
  each approved `step_index` look up the **current** step text from that subject's
  `remediation_steps` JSON (so an "Edit & Approve"-style correction, if the remediation UI adds
  one, is reflected — today approval is binary per the model's own docstring, so this is just
  "the step text as generated, for steps a human explicitly approved").
- `create_runbook_proposal_from_incident()`'s prompt is extended with **two distinct,
  separately labeled sections**, never merged into one list:
  ```
  AI-suggested resolution steps (from root cause analysis, NOT independently reviewed):
  {incident.resolution_steps}

  Human-approved remediation steps (reviewed via the Remediation Steps workflow):
  {approved_remediation_steps or "None have been approved yet."}
  ```
  The prompt instructs the LLM to prefer the approved list when the two conflict, and to never
  claim a step is "verified" unless it came from the approved list — fixing the current
  mislabeling as a side effect.
- This applies to both the automatic and manual generation paths identically — no special
  casing between them.

### 9.2 Auto-trigger gate: depends on whether remediation ran for this triage at all
Remediation approval is an **asynchronous, open-ended human action** (could happen minutes or
never) — so "wait for approval" cannot mean blocking the RCA-completion hook from §3.1
indefinitely. Two modes, selected per-triage based on whether remediation generation was even
attempted (so deployments with `remediation_generation_enabled=false` don't regress to "runbook
auto-proposal never fires"):

- **Mode A — remediation was not generated for this triage** (`triage_record.remediation_status
  is None`, i.e. `remediation_generation_enabled` was off when this triage ran): auto-propose
  fires exactly as in §3.1, at RCA-completion time, gated on `confidence_level == "High"` only.
  There is no remediation signal to wait for, so none is required.
- **Mode B — remediation was generated** (`remediation_status` is `QUEUED`/`PROCESSING`/
  `SUCCESS`): the RCA-completion hook in §3.1 no longer auto-proposes by itself. Instead,
  `maybe_auto_propose_runbook()` is extended to require, in addition to `confidence_level ==
  "High"`, that **at least one remediation step for the linked subject has
  `RemediationStepApproval.status == APPROVED`** (via the same `get_approved_remediation_steps`
  helper from §9.1 — non-empty result = eligible).

  **Race-condition correction**: the trigger fires from **two call sites that both call the
  same `maybe_auto_propose_runbook()` helper** (not just the approval endpoint as originally
  drafted — relying on the approval endpoint alone misses the case where a step is approved
  *before* RCA parsing finishes, since `incident.confidence_level` wouldn't be set yet at
  approval time and nothing would ever re-check it afterward):
  1. The incident-sync job (§1.2), same call site as Mode A — covers approval-before-RCA.
  2. `approve_remediation_step` (both the alert and group variants, in
     `core/backend/src/server/apis_v1/alerts.py` / `alert_groups.py`) — immediately after an
     `APPROVED` decision commits — covers RCA-before-approval (the common case).
  Whichever event happens second is the one that actually enqueues the proposal; the "no
  proposal already exists" idempotency check (§3.1) makes calling from both places safe even
  if both conditions become true at effectively the same time.
- **Regression risk found checking the actual approval-endpoint code**:
  `approve_alert_remediation_step` / `approve_alert_group_remediation_step`
  (`apis_v1/alerts.py` / `alert_groups.py`) already wrap their whole body in
  `except Exception: raise HTTPException(500, "Failed to approve remediation step")`. If
  `maybe_auto_propose_runbook()` is called inline inside that same try block (e.g. from
  `_record_alert_remediation_step_decision`) without its own independent try/except, any
  failure in it (incident lookup, enqueue, DB error) would surface as a 500 on the approval
  call **even though `upsert_remediation_step_approval` already committed successfully** —
  silently turning a successful human approval into an apparent failure the UI would report
  and likely retry. The call **must** be made after the approval's own commit, wrapped in its
  own try/except that only logs on failure and never re-raises, and must cheaply no-op (skip
  the DB lookup entirely) when `incident_intelligence_enabled` is off or when no `incidents`
  row exists yet for this alert/group — both are routine, expected states, not errors.
- **Correction — `remediation_status == ERROR` is Mode A, not Mode B.** If remediation
  generation itself failed, there is no plan and therefore no step that could ever be
  approved; classifying this as Mode B would permanently block auto-proposal for every
  High-confidence incident whose Remedy Agent call happened to fail — strictly worse than never
  having attempted remediation. Mode selection: `remediation_status in (None, ERROR)` → Mode A;
  `remediation_status in (QUEUED, PROCESSING, SUCCESS)` → Mode B.
- Rejecting all steps, or never approving any, means no auto-proposal — matching intent (don't
  draft a runbook around a procedure no human has signed off on). The manual "Generate runbook
  proposal" button remains available regardless of mode or approval state, as the override.

### 9.3 Implementation notes
- **Depends on the §1.2 commit-ordering fix.** Mode A/B selection reads
  `triage_record.remediation_status`, which is only a reliable signal at incident-sync-job time
  if §1.2's fix (persist `remediation_status` before enqueuing either async job) is in place —
  without it, this entire section's Mode B logic would silently never trigger in practice (see
  §1.2 for why).
- The linkage from `incident` → `(subject_type, subject_id)` must handle both individual-alert
  and alert-group incidents (`ensure_incident_for_alert` vs `ensure_incident_for_group`); reuse
  whatever `IncidentAlertDBModel` already stores to avoid a second lookup table.
- Mode selection reads `triage_record.remediation_status` **freshly at the moment
  `maybe_auto_propose_runbook()` runs**, not a value cached or passed in from the caller —
  since the helper is now called from two different points in time, the status (and the set of
  approved steps) must be re-fetched each call, never assumed from an earlier read.
- Both call sites invoke the exact same `maybe_auto_propose_runbook()` helper so the
  eligibility/mode/idempotency logic is defined exactly once, not duplicated or allowed to
  drift between the incident-sync job and the approval endpoints.
