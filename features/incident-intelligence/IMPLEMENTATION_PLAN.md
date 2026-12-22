# Incident Intelligence — Implementation Plan

Target: amend PR #118 (`feature/incident-intelligence`) in place. Each phase ends in a
pushable, independently-reviewable commit; the branch must build and pass tests after every
phase, not just at the end, in case of interruption.

## Phase 0 — Rebase & migration fix (blocking, do first)
0. **(New, most urgent item in this entire plan — found via an actual Python import, not code
   reading, and confirmed with the full dependency set installed)**: the branch as it stands
   today **cannot even be imported**, let alone run. `core/backend/src/server/models/db/__init__.py`
   re-exports 12 model classes (`AlertDBModel`, `TriageDBModel`, etc.) but was never updated to
   also re-export the 8 classes PR #118 added in `models/db/incident_intelligence.py`
   (`Incident`, `IncidentAlert`, `IncidentTimelineEvent`, `RunbookProposal`, `RunbookVersion`,
   `RunbookUsageEvent`, `ServiceDeployment`, `TrackedService`). At least five live files import
   the aliased `...DBModel` names directly from the package (`from src.server.models.db import
   IncidentAlertDBModel, ...`): `server/apis_v1/incidents.py`, `server/apis_v1/runbook_proposals.py`,
   `server/services/incident_intelligence.py`, `server/services/runbook_generation.py`, and
   (critically) `src/triage/triage_job.py` imports from `server/services/incident_intelligence.py`.
   **Verified end-to-end**: `import src.triage.triage_job` raises
   `ImportError: cannot import name 'IncidentAlertDBModel' from 'src.server.models.db'` today,
   with the real dependency set installed — meaning **the core, pre-existing alert-triage
   pipeline itself cannot be imported on this branch**, not just the new feature code. This must
   be fixed before anything else in this plan, including the rebase below (a rebase won't fix a
   missing re-export; do this first so Phase 0's own rebase can be tested against a branch that
   actually imports). Fix: add to `models/db/__init__.py`:
   ```python
   from .incident_intelligence import (
       Incident as IncidentDBModel,
       IncidentAlert as IncidentAlertDBModel,
       IncidentTimelineEvent as IncidentTimelineEventDBModel,
       RunbookProposal as RunbookProposalDBModel,
       RunbookVersion as RunbookVersionDBModel,
       RunbookUsageEvent as RunbookUsageEventDBModel,
       ServiceDeployment as ServiceDeploymentDBModel,
       TrackedService as TrackedServiceDBModel,
   )
   ```
   and add all eight new names to `__all__`. (`IncidentOutboxEvent` is deliberately omitted —
   it's the dead schema removed in Phase 7, never imported via the package pattern today.)
   **Add a permanent regression test** asserting `import src.triage.triage_job` and
   `import src.server.apis_v1.incidents` both succeed — a plain import smoke test, not a
   logic test, since this exact class of bug (a model class defined but never re-exported) is
   invisible to `grep`-based review and to any test that mocks the DB layer instead of really
   importing it.
1. **Correction, found while actually running this step**: the plan said `git rebase origin/main`.
   Don't do that. `feature/incident-intelligence`'s last sync with `main` (commit `ebd02869`) was
   a **merge**, not a rebase, and the branch contains that merge commit in its own history. A
   literal `git rebase origin/main` replays every original commit individually, including
   commits from *before* that merge (e.g. `1c3325dc`) — which re-surfaces conflicts the merge
   commit already resolved (verified directly: rebasing produced a `modify/delete` conflict on
   `server/services/runbook_generation.py`, because `main` deleted an unrelated, differently-
   shaped file of the same name via PR #120's revert of the old #101/#105 draft-runbook feature
   — a conflict already correctly resolved once, in commit `c9835210` inside `ebd02869`).
   Re-resolving it via rebase risks a different, wrong answer, and rebasing an open,
   already-reviewed PR requires a disruptive force-push — directly contradicting the "amend PR
   #118 in place, preserve review history" decision. **Use `git fetch origin main && git merge
   origin/main` instead** (matching the branch's established sync pattern). Verified: this merge
   applied with **zero conflicts** (main's new commits since the last sync are demo-pipeline/
   Terraform/workflow-only — `.github/workflows/*`, `infra/terraform/demo-env/*` — none touch
   backend code), confirmed via a full import-smoke-test and backend-suite rerun afterward with
   identical results to pre-merge (382 passed, same 5 pre-existing/environmental failures, 0
   new regressions) and `alembic heads` still showing exactly the same two heads documented in
   step 3 below.
   **Context worth recording (not a blocker, informs intent)**: PR #120's revert removed a
   simpler, structurally different mechanism (just a `runbooks.is_draft` boolean + an
   `ai_generated` enum value, migration `ab41cd29e6f0`) that implemented GitHub issues #88/#89/#90
   ("Auto-Create Runbooks from Root Cause Analysis" / "Smart Duplicate Check" / "Runbook Approval
   Workflow Screen") — all three issues are still **open** on `main`. This PR's `runbook_proposals`
   /`runbook_versions` approach is a from-scratch, more elaborate redo of the same requirement,
   not a reintroduction of the reverted code; merging it is the natural way to finally close
   #88/#89/#90.
2. **Already satisfied — verified, no code change needed.** This step assumed the rebase/merge
   in step 1 would conflict in these four files (since `main` independently gained remediation's
   hooks after #118 branched). It didn't need to: the *previous* merge (`ebd02869`, before this
   session) already combined both hook sets correctly, and step 1's merge touched none of these
   files (confirmed zero conflicts). Verified by reading all four files end-to-end, not just
   grepping for hook names: `triage_job.py` runs `parse_structured_rca` / `update_incident_rca`
   (lines 333–337) *before* the triage-SUCCESS commit, which is *before* the remediation enqueue
   block (367+); `group_triage_job.py` runs `update_incident_rca` (255) *before* the
   `group.triage_status = "completed"` commit, which is *before* its own remediation enqueue
   block (275+) — both in the required triage → incident-intelligence → remediation order, with
   no duplicated or dead code left over from the prior merge. `schedule_jobs.py` registers
   `("Incident Intelligence", schedule_incident_intelligence_jobs)` exactly once in the resilient
   scheduling loop, alongside remediation's own jobs, no duplicates. Re-ran the full
   import-smoke-test suite and backend test suite after confirming this — identical to step 1's
   result (382 passed, same 5 pre-existing/environmental failures, 0 regressions). (Note: the
   unguarded `parse_structured_rca` calls visible here are the already-documented Phase 2 defect
   — not something to fix in Phase 0.) **Important file-split, verified against the
   live branch**: for individual alerts, both the orchestrator run and the post-success
   remediation-enqueue hook live in the single file `triage_job.py`. For alert groups, these
   are two **separate** files — `group_triage_service.py` only runs the orchestrator (and
   contains PR #118's inline `ensure_incident_for_group` call, Phase 2 step 4's deletion
   target); the post-success remediation-enqueue hook (`remediation_status = Status.QUEUED`,
   `enqueue_group_remediation_job`) lives in `server/async_workers/group_triage_job.py:274-285`,
   a different file entirely. Every later phase step below that says "post-success-commit" for
   the group case means `group_triage_job.py`, not `group_triage_service.py` — see the
   correction in Phase 2 step 2.
3. Rebase `c3f8a2d71e64`'s `down_revision` onto the current `main` head; delete
   `e84c2a91f7d3_incident_intelligence_merge.py`. **Verified directly against the live branch**
   (`git fetch origin feature/incident-intelligence`, now at `ebd02869`, which already contains
   a merge of `main`/#119): running real `alembic heads` today shows exactly **two** heads —
   `b2c3d4e5f6a7` (remediation's tip) and `e84c2a91f7d3` (the stale incident-intelligence merge
   head, still rooted on the pre-remediation `ab41cd29e6f0` chain via `c3f8a2d71e64`). So
   concretely: change `c3f8a2d71e64`'s `down_revision` from `"ab41cd29e6f0"` to
   `"b2c3d4e5f6a7"`, then delete `e84c2a91f7d3_incident_intelligence_merge.py` entirely (it only
   existed to merge `c3f8a2d71e64` with `d2f6a8b1c4e7`, a branch point that's now obsolete once
   `c3f8a2d71e64` chains directly onto the real tip). **Re-verify `main`'s head hasn't moved again
   before applying this** — it was `b2c3d4e5f6a7` at review time, but `main` moves independently
   of this plan. Confirmed unchanged at execution time (still `b2c3d4e5f6a7`).

   **Correction found while implementing this, not just deleting the file as written above**:
   `e84c2a91f7d3`'s `upgrade()` is not a no-op merge placeholder — it has three real statements:
   (a) `ALTER TYPE runbook_source_type ADD VALUE IF NOT EXISTS 'ai_generated'`, (b) drop+recreate
   `idx_runbooks_embedding_hnsw`, (c) drop+recreate `idx_runbooks_review_queue`. Diffed each
   against `c3f8a2d71e64`'s own `upgrade()`: (b) and (c) are **byte-for-byte duplicates** of index
   definitions `c3f8a2d71e64` already creates itself, safe to drop entirely. (a) is **not**
   duplicated anywhere in `c3f8a2d71e64` — and it is not optional: `d2f6a8b1c4e7` (the revert,
   now in `c3f8a2d71e64`'s direct ancestry via `b2c3d4e5f6a7`) rebuilt the `runbook_source_type`
   enum from scratch *without* `'ai_generated'`, while this feature's own
   `server/apis_v1/runbook_proposals.py:160` persists approved proposals as runbooks with
   `source_type="ai_generated"`, and `server/models/db/runbook.py`'s SQLAlchemy column
   definition lists `'ai_generated'` as a valid member. Deleting `e84c2a91f7d3` as the plan
   originally specified — with no replacement — would have silently left the Postgres enum
   missing a value the ORM and API code both depend on, surfacing only at runtime the first time
   anyone approved a runbook proposal. **Fix applied**: moved statement (a) into
   `c3f8a2d71e64.upgrade()` (with a comment explaining why), then deleted
   `e84c2a91f7d3_incident_intelligence_merge.py` entirely — nothing is lost.
   **Verified for real, not just read**: spun up a disposable `pgvector/pgvector:pg17` container
   (not the shared `sre-postgres` container already in use by running services), ran
   `alembic upgrade head` from empty through the full chain. Result: single head `c3f8a2d71e64`;
   `alembic_version` lands on `c3f8a2d71e64`; `SELECT unnest(enum_range(NULL::runbook_source_type))`
   returns all 5 expected values including `ai_generated`; `idx_runbooks_embedding_hnsw` and
   `idx_runbooks_review_queue` each exist exactly once (no duplicate-creation errors from folding
   in the now-redundant statements). Container discarded after the test. (Separately, hit and
   worked around a pre-existing, unrelated gap: `5fc4b1ca348f_initial_database.py`, the very
   first migration in the whole chain, creates a `VECTOR` column before any migration runs
   `CREATE EXTENSION vector` — that statement only exists in `c3f8a2d71e64` today. Not introduced
   by this change and not fixed here; worked around for this test by creating the extension
   manually before running `alembic upgrade head`, exactly as real deployments must already be
   doing out-of-band.)
4. Run `alembic heads` (must be 1) and `alembic upgrade head` against a scratch DB seeded from
   `main`. **Gate**: do not proceed to Phase 1 until this is green. **Done as part of step 3's
   verification above** — folded together since step 3's fix couldn't be verified without
   actually running this.

## Phase 1 — Feature flag plumbing
1. Add `incident_intelligence_enabled` boolean to `app_config` (same migration file as
   Phase 0's rebase, don't add a second one). **Done**: added to `c3f8a2d71e64.upgrade()`
   (`server_default="false"`, matching `remediation_generation_enabled`'s pattern in
   `f1a2b3c4d5e6` but defaulting OFF instead of ON) and `.downgrade()`; also added the matching
   SQLAlchemy `Column(Boolean, nullable=False, default=False)` to `server/models/db/app_config.py`
   (the ORM model needs this independent of the raw migration DDL).
2. `is_incident_intelligence_enabled()` in `utilities/config.py`, fail-closed, mirroring
   `is_remediation_generation_enabled()`. **Done**, with one deliberate difference from the
   mirrored function: `remediation_generation_enabled` defaults to `True` both when the config
   key is merely *missing* (e.g. pre-Phase-3 DB row) and fails closed to `False` only on an
   actual DB-read *exception*. This flag defaults to `False` in **both** cases — missing key and
   exception — since it's a brand-new, unreviewed opt-in rather than an established feature being
   extended. Also wired the corresponding branch into `get_app_config()`'s config-dict builder
   (`config["incident_intelligence_enabled"]`), the same place `remediation_generation_enabled`
   is built.
3. `IncidentIntelligenceToggle.tsx` + `setup/utils.ts` + `types/config.ts` wiring. **Done**:
   created `IncidentIntelligenceToggle.tsx` (byte-for-byte structural mirror of
   `RemediationGenerationToggle.tsx`), added `incident_intelligence_enabled`/
   `incidentIntelligenceEnabled` to both the `ApiConfigResponse`/`SetupConfig` interfaces and
   **both** copies of the `mapApiToComponentConfig`/`mapComponentToApiConfig` functions (this
   mapping logic is duplicated verbatim between `types/config.ts` and `components/setup/utils.ts`
   — pre-existing duplication, not introduced here; confirmed via grep that every
   `remediation_generation_enabled` occurrence has a matching new `incident_intelligence_enabled`
   one in the same file at the same relative position), and rendered the toggle in `setup.tsx`
   immediately after `RemediationGenerationToggle`. Also added the field to
   `server/models/api/app_config.py`'s `SetupConfigRequestOrResponse` (default `False`) and wired
   all four `server/apis_v1/config.py` touch points: the hardcoded default-config object, the GET
   response dict (`getattr(..., False)`), and both the POST-create and PUT-update assignment
   blocks.
4. Test: toggle round-trips through GET/PUT config API; defaults to `false` on a fresh DB.
   **Done**, two layers:
   - `server/utilities_tests/test_incident_intelligence_flag.py` (4 tests, mirrors
     `test_remediation_generation_flag.py`'s structure): true/false-from-config, defaults false on
     missing key (differs from remediation's test, which asserts defaults **true** on missing key
     — intentional, matches point 2 above), defaults false on DB exception.
   - `server/apis_v1_tests/test_config.py::test_config_incident_intelligence_enabled_round_trip`:
     a real end-to-end test against the file's existing `testcontainers`-backed disposable Postgres
     fixture (not a mock) — POST without the field (defaults false), GET confirms false, **PUT**
     with it `True` (not a second POST — caught via a real `409 Conflict` on first attempt, since
     `POST /v1/config` only creates and 409s if a config row already exists; fixed to use `PUT` for
     the update calls, matching `test_create_config_update_existing`'s existing pattern), GET
     confirms `True`, PUT back to `False`, GET confirms `False`. Also added an assertion to the
     existing `test_get_config_no_data_returns_default` test.
   **Verified for real** (not just written): ran both files against this environment's actual
   Docker daemon — `test_config.py` spins up its own disposable `pgvector/pgvector:pg15`
   testcontainer (the file already did this before Phase 1; not something introduced now), fully
   separate from the shared `sre-postgres` container. Full backend suite re-run: 386 passed (up
   from 382 — the +4 new flag unit tests), same 5 pre-existing/environmental failures, 0
   regressions. Additionally ran the **entire** `apis_v1_tests/` directory (46 pre-existing
   failures there, confirmed via `git stash` A/B comparison to be identical in count and identity
   before and after this change — 332 passed after vs. 331 before, the +1 being only the new
   round-trip test). Frontend: `npx vite build` succeeds cleanly (bundles `setup.tsx` and all
   touched files with no errors — note this repo has no `tsc`/type-check step configured at all,
   only ESLint's TS plugin, so this build is the most real check available) and `npx vitest run`
   shows only 2 pre-existing, unrelated failures (`jwt.test.ts`, hardcoded token-expiry timestamp
   now in the past relative to this sandbox's clock). **Caught and fixed a self-inflicted mistake
   during this verification**: `core/frontend/dist/` is checked into git (a committed build
   artifact); running `vite build` to sanity-check compilation overwrote it with freshly-hashed
   filenames, then `rm -rf dist` deleted the tracked files outright. Restored via
   `git checkout -- core/frontend/dist/` before committing — confirmed clean afterward.

## Phase 2 — Decouple from triage critical path (DONE — verified, all 8 steps,
including commit-ordering regression tests for both the alert and group paths; 0 regressions
across backend suite A/B comparison)
1. Make the orchestrator's `<final_response_format>` (strict JSON) conditional on the flag in
   `prompts.py` — when off, restore the pre-#118 free-text template byte-for-byte (diff
   against `main`'s current `prompts.py` to confirm exact restoration).
2. **File split, corrected (verified against the live branch — see Phase 0 step 2's note)**:
   - `triage_job.py` (individual alerts) and `group_triage_service.py` (alert groups, where the
     orchestrator itself runs and PR #118's current inline `ensure_incident_for_alert/group`
     calls live): replace those inline calls with a pre-orchestrator, best-effort,
     try/except-wrapped `get_similarity_context_for_prompt` call (empty string on any failure),
     only called when flag is on.
   - `triage_job.py` (individual alerts, post-success-commit section, unchanged location) **and
     `server/async_workers/group_triage_job.py` (alert groups — NOT `group_triage_service.py`,
     which has no post-success/remediation hook at all; the group remediation enqueue actually
     lives at `group_triage_job.py:274-285`)**:
     - **before enqueuing either new job**: commit `remediation_status = Status.QUEUED if
       await is_remediation_generation_enabled() else None` (on `triage_record` for alerts, on
       `group` for groups, matching each file's existing field) as its own write (see spec
       §1.2 — correction found reviewing Phase 4: today this field is only set *after* calling
       `enqueue_remediation_job()`/`enqueue_group_remediation_job()`, so an incident-sync job
       enqueued earlier could read it while still unset and wrongly conclude remediation isn't
       enabled, permanently defeating Phase 4's Mode B).
     - then `enqueue_incident_sync_job(triage_id)` / `enqueue_group_incident_sync_job(group_id)`,
       only when flag is on, positioned before the existing remediation enqueue call (relative
       order no longer matters for correctness once the status pre-commit above lands first).
3. New package `core/backend/src/triage_incident_intelligence/` (mirrors
   `triage_remediation/`): `incident_sync_job.py`, `group_incident_sync_job.py`,
   `__init__.py`, `tests/`.
4. Move `parse_structured_rca` call + its try/except entirely into these new job files;
   delete the unguarded call from `triage_job.py` (alerts) and
   **`group_triage_service.py`'s `triage_alert_group()`** (groups — confirmed via live code:
   `parse_structured_rca` is called at `group_triage_service.py:277`, unguarded, *inside* the
   orchestrator function itself, not in `group_triage_job.py`).
5. **Severity finding (verified against the live code, worse for groups than previously
   documented)**: today, an unguarded `parse_structured_rca` failure for an alert leaves that
   one triage as `ERROR` (`triage_job.py`'s outer try/except). For a **group**, the same failure
   is far more expensive: it raises out of `triage_alert_group()` into `group_triage_job.py`'s
   `except Exception` handler (lines ~159–193), which resets `group.triage_status = "pending"`
   and retries the **entire orchestrator run from scratch** up to `MAX_TRIAGE_RETRIES = 3` times
   (each a full 10–30+ minute LangGraph execution) before marking the group — and every alert
   in it — permanently `"failed"`. A single, deterministic LLM formatting quirk for one alert
   pattern could currently burn 3x the LLM cost/time and still end in total group-triage failure.
   This is additional, concrete motivation for Phase 2 (not a new fix — moving
   `parse_structured_rca` into the async incident-sync job, per step 4, already eliminates this
   for both paths) but it means the group case needs its own explicit regression test, not just
   an alert-level one.
6. Test: triage with flag ON + malformed LLM JSON → triage `SUCCESS`,
   `incident_intelligence_status = ERROR`. Triage with flag OFF → behaves exactly like
   today's `main` (no incidents row, no embedding call — assert via mock call counts).
7. **Group-specific test (closes the gap found in step 5)**: group triage with flag ON +
   malformed LLM JSON → `group.triage_status` reaches `"completed"` on the **first** attempt
   (`group.retry_count` stays `0`), `triage_alert_group()` itself no longer raises on bad JSON,
   and `incident_intelligence_status` (group-equivalent field) is `ERROR` — i.e. explicitly
   assert the old retry-storm path is unreachable, not just that the alert-level case works.
8. Test (the commit-ordering fix, see step 2): after the post-success-commit section runs with
   `remediation_generation_enabled=true`, assert `triage_record.remediation_status` is already
   `QUEUED` (committed) at the point `enqueue_incident_sync_job` is called — i.e. assert the
   mock/spy call order has the status write's commit strictly before the incident-sync enqueue
   call, not just that both eventually happen. Repeat the same assertion for the group path
   (`group.remediation_status` vs `enqueue_group_incident_sync_job`, in `group_triage_job.py`).
   **Done**: `test_run_triage_analysis_commits_remediation_status_before_incident_sync_enqueue`
   (alert path) and
   `test_execute_group_triage_job_commits_remediation_status_before_incident_sync_enqueue`
   (group path) — both assert the actual call-order sequence, not just eventual outcomes.

## Phase 3 — Auto-proposal on High confidence (Requirement 1) (DONE — verified, 0 regressions)
0. **(Verification step, not a deletion — re-checked against the live branch tip, see
   `RUNBOOK_GENERATION_WORKFLOW.md`)**: the dead second draft-generation path this step
   originally targeted (`create_runbook_draft`, `has_clear_root_cause`, `find_similar_runbooks`,
   `compute_runbook_similarity`, `extract_search_keywords`, `serialize_suggested_match_refs`)
   no longer exists anywhere in `runbook_generation.py` or `test_runbooks.py` on the current
   branch — already removed upstream. `grep` for all six symbol names across
   `core/backend/src` before starting step 1 below, purely to confirm the Phase 0 rebase didn't
   reintroduce them; if the grep is clean (expected), there is nothing to delete and no test run
   is needed for this step specifically.
1. **Re-verify, don't blindly "fix" — the guard is already relaxed on the live branch** (spec
   §3.0): `create_runbook_proposal_from_incident()`'s `status == "resolved" and rca_verified`
   requirement existed at `1c3325dc` but was already (apparently accidentally) dropped by a
   later merge-conflict resolution (`c9835210`) — the live guard today is just `not
   incident.root_cause_summary`. No code change needed here; add a regression test instead
   asserting the guard stays this shape (root_cause_summary present, no status/rca_verified
   check), since nothing currently prevents a future rebase from silently reintroducing the
   old, stricter check the way the opposite accident already happened once (see spec §3.0 for
   why the old guard would have been fatal to the auto-trigger — `ValueError` on every call,
   since resolution hasn't happened yet at RCA-completion time).
2. `maybe_auto_propose_runbook()` in `incident_intelligence.py`, called from the end of
   `incident_sync_job.py` / `group_incident_sync_job.py` — i.e. immediately after RCA parsing,
   with no dependency on resolution — builds only on the live, already-correctly-relaxed
   `create_runbook_proposal_from_incident` path left after step 0. **At this point in the plan,
   implement this call unconditionally (ignore remediation entirely) — Phase 4 below restricts
   it to Mode A (spec §9.2) once the remediation-aware branch exists, so this phase stays
   independently testable first.**
3. `triage_incident_intelligence/runbook_proposal_job.py` (new file — **correction**: despite
   sharing a basename with PR #118's unrelated `async_workers/runbook_proposal_job.py` outbox
   shim, these are different packages/modules and don't actually collide at the Python import
   level; no ordering dependency on Phase 7's deletion of that file is required, this was an
   overstated constraint in an earlier draft of this plan).
4. Test: High confidence → proposal enqueued & created **immediately, before any resolution**;
   Medium/Low → not auto-created, manual endpoint still works unchanged on any incident
   regardless of status; duplicate-prevention race test (two triggers for the same incident →
   one proposal); regression test confirming the manual button still works on resolved
   incidents too (widened, not narrowed).
   **Done**: `server/services/tests/test_incident_intelligence.py` (`TestMaybeAutoProposeRunbook`,
   9 tests, including `test_two_triggers_for_same_incident_create_exactly_one_proposal` and the
   guard-shape regression tests) and `triage_incident_intelligence/tests/test_runbook_proposal_job.py`
   (6 tests). The incident-sync/group-incident-sync jobs now enqueue
   `enqueue_runbook_proposal_job(incident_id=...)` unconditionally right after a successful RCA
   sync (own try/except, failure-to-enqueue never flips `incident_intelligence_status` back from
   SUCCESS -- covered by `test_success_path_survives_runbook_proposal_enqueue_failure` in both
   job test files). **Side effect found and fixed while adding these tests**: `server/services/`
   was missing `__init__.py`, which silently broke pytest's collection of the entire
   `server/services/tests/` directory (3 files, `ModuleNotFoundError: No module named 'src'`) --
   production code still worked (implicit namespace packages), but these tests were never
   actually running. Added the missing `__init__.py` (and, separately, to `server/services/tests/`
   itself); this unmasked one already-known, already-documented pre-existing failure
   (`test_similar_incidents_require_successful_triage_and_valid_rca`, scheduled to be fixed by
   Phase 5 step 1's `_similar_incidents` resolved-status filter) -- not a new regression, now
   properly visible/tracked instead of silently skipped. Full backend suite re-run after all of
   Phase 3: same 49 pre-existing/environmental failures as the Phase 2 baseline, 0 new failures,
   19 new tests added and passing.

## Phase 4 — Remediation integration (spec §9; content + gating) (DONE — verified, 0 regressions)
Builds directly on Phase 3; must land before Phase 5 since it changes Phase 3's trigger
condition. **Depends on Phase 2 step 2's `remediation_status` pre-commit fix** — without it,
Mode B below would almost never actually trigger in practice (see spec §1.2/§9.3 for why).
See `TECHNICAL_SPEC.md` §9 for the full rationale — in short: today, approving or
rejecting a remediation step has **zero effect** on runbook content, and the runbook prompt
mislabels the orchestrator's own unreviewed RCA guess as "verified."
1. `get_approved_remediation_steps(session, incident)` in `incident_intelligence.py`: resolve
   the linked triage/group via `IncidentAlertDBModel`, derive `(subject_type, subject_id)`,
   query `RemediationStepApproval` rows with `status == APPROVED`, resolve each approved
   `step_index` to its current text in the subject's `remediation_steps` JSON.
2. Extend `create_runbook_proposal_from_incident()`'s prompt with the two separately labeled
   sections from spec §9.1 (AI-suggested vs human-approved) — never merged, never silently
   dropped when one side is empty.
3. Extend `maybe_auto_propose_runbook()` to read `triage_record.remediation_status` **fresh on
   every call** (never cached/passed in) and branch: `status in (None, ERROR)` → Mode A, keep
   Phase 3's behavior unchanged (confidence High alone is sufficient). `status in (QUEUED,
   PROCESSING, SUCCESS)` → Mode B, additionally require `get_approved_remediation_steps(...)`
   to be non-empty. **`ERROR` is deliberately Mode A, not Mode B** — if the Remedy Agent itself
   failed, there's no plan to ever approve, so waiting for an approval that can never come
   would permanently block auto-proposal; that's strictly worse than Mode A's confidence-only
   gate.
4. Call `maybe_auto_propose_runbook()` from **both** of two places, not just one — this closes
   an ordering race the original draft of this phase missed: a step could be approved *before*
   RCA parsing finishes, in which case an approval-endpoint-only trigger would read
   `confidence_level` as not-yet-set and never retry.
   - The incident-sync job (Phase 3 step 2's call site, unchanged) — covers approval-before-RCA
     (also still the only call site for Mode A).
   - `approve_remediation_step` for both `apis_v1/alerts.py` and `apis_v1/alert_groups.py`,
     immediately after an `APPROVED` decision commits — covers RCA-before-approval (the common
     case). Both call sites share the same idempotency guard (§3.1's "no pending proposal
     exists" check), so calling from both whenever both conditions happen to become true at once
     is safe.
   - **Required (regression risk found checking the real endpoint code)**: both
     `approve_alert_remediation_step` and `approve_alert_group_remediation_step` already wrap
     their entire body in a generic `except Exception: raise HTTPException(500, ...)`. The new
     `maybe_auto_propose_runbook()` call must be its own, separately try/excepted statement
     (log-and-swallow, never re-raise) placed after the approval decision's own commit —
     otherwise a failure in the new, unrelated code path would turn an already-successful
     approval into a misleading 500 response. It must also skip straight past the DB lookup
     when `incident_intelligence_enabled` is off or no `incidents` row exists for the subject
     yet — both are normal, expected states on every deployment with the flag off, not errors
     to log loudly about on every single remediation approval.
5. Test: (a) Mode A unaffected — unit test from Phase 3 step 4 still passes unchanged, including
   when `remediation_status == ERROR`; (b) Mode B, RCA-first — RCA completes High-confidence,
   then approving a step triggers exactly one proposal; (c) Mode B, approval-first — a step is
   approved before RCA finishes (remediation_status QUEUED/PROCESSING at approval time), then
   RCA completion itself triggers the proposal via the incident-sync job's call; (d) rejecting
   steps or never approving triggers none, regardless of order; (e) prompt-content test
   asserting both labeled sections appear with correct content, including the "None have been
   approved yet" fallback text when no approvals exist (manual trigger path, Medium/Low
   confidence, or Mode B before any approval); (f) **regression test**: force
   `maybe_auto_propose_runbook()` to raise when called from `approve_alert_remediation_step` /
   `approve_alert_group_remediation_step` — assert the endpoint still returns its normal 200
   `RemediationStepApprovalResponse` (not a 500) and the approval row is still committed.
   **Done**: implemented `_resolve_remediation_subject_for_incident`, `get_approved_remediation_steps`,
   `incident_id_for_remediation_subject` in `incident_intelligence.py`; extended
   `maybe_auto_propose_runbook` with the Mode A/B branch (reads `remediation_status` fresh via
   `_resolve_remediation_subject_for_incident` on every call, never cached); extended
   `create_runbook_proposal_from_incident`'s prompt with the two labeled sections +
   "None suggested."/"None have been approved yet." fallbacks; wired the auto-propose hook into
   `_record_alert_remediation_step_decision` (`alerts.py`) and
   `_record_group_remediation_step_decision` (`alert_groups.py`), gated on
   `decision == APPROVED`, `incident_intelligence_enabled`, its own try/except/rollback (never
   re-raises into the endpoints' generic 500 handler), and a fresh `session.commit()` only when
   a proposal is actually attempted. Tests: 27 new/updated (`server/services/tests/test_incident_intelligence.py`:
   `TestGetApprovedRemediationSteps`, `TestIncidentIdForRemediationSubject`,
   `TestMaybeAutoProposeRunbookRemediationGating` (a), `TestRunbookPromptRemediationSections` (e),
   `TestModeBEndToEndOrdering` (b/c/d, using a realistic in-memory fake session against the real,
   unmocked `maybe_auto_propose_runbook`); `server/apis_v1_tests/test_remediation_steps.py`:
   6 new tests covering the flag-off no-op, eligible-trigger, reject-is-a-no-op, and (f)'s
   swallow-and-still-200 regression test for both the alert and group endpoints. Full backend
   suite re-run after all of Phase 4: same 49 pre-existing/environmental failures as the Phase 3
   baseline, 0 new failures, 27 new tests added and passing (768 -> 795 passed).

## Phase 5 — `_similar_incidents` fix + resolve UI (prerequisite for each other) (DONE — verified, 0 regressions)
Note: since Phase 3, resolution is purely about RCA-context trustworthiness (§3.0) — it has no
bearing on runbook proposals anymore. Phase 5 is scoped only to the "similar past incidents"
RAG-context feature.
1. Add `status == "resolved"` filter to `_similar_incidents`; update/fix the existing unit
   test's assertion (it currently asserts the opposite).
   **Done**: added `IncidentDBModel.status == "resolved"` to the `.where(...)` clause in
   `_similar_incidents` (`incident_intelligence.py`), matching the partial HNSW index's own
   predicate exactly. Fixed `test_similar_incidents_require_successful_triage_and_valid_rca`'s
   false-positive assertion (`"incidents.rca_verified" not in sql` failed because `rca_verified`
   legitimately appears in the SELECT column list, not because it was ever used as a filter) by
   scoping the assertion to the WHERE clause only, and added a positive assertion that the new
   `status = 'resolved'` predicate is present. This was the sole pre-existing failure in
   `test_incident_intelligence.py` carried since Phase 0 -- it is now fixed for real, not
   papered over (confirmed by temporarily reverting the filter and re-running: the test fails
   as expected without it).
2. Add `EXPLAIN`-based test confirming `idx_incidents_embedding_hnsw` is used post-fix.
   **Done**: new file `server/services/tests/test_similar_incidents_index.py` with its own
   Postgres+pgvector testcontainer fixtures (mirrors `apis_v1_tests/conftest.py`'s pattern).
   `test_similar_incidents_query_uses_partial_hnsw_index` forces `SET LOCAL enable_seqscan =
   off` and asserts `idx_incidents_embedding_hnsw` appears in the real `EXPLAIN` plan; verified
   discriminating by temporarily removing the `status == "resolved"` predicate and confirming
   the test fails (index no longer usable) before restoring it.
3. Wire `useResolveIncident` into `RootCauseTab.tsx` and `GroupRootCauseTab.tsx` with a
   confirm dialog; disable when already resolved. Dialog copy must say resolution feeds future
   RCA context quality — not imply it's needed for runbook generation (it already happened in
   Phase 3, independent of this).
   **Done**: new shared `ResolveIncidentDialog.tsx` (mirrors the existing
   `DeleteGroupDialog`/`RemoveAlertsDialog` `AlertDialog` pattern), copy explicitly states
   resolution "improves the quality of RCA suggestions for future, similar alerts" and "does
   not affect runbook proposals, which are generated independently as soon as the root cause
   analysis completes." Wired into both tabs via `useResolveIncident`; the "Mark as resolved"
   button is disabled once `incident.status === "resolved"` and, matching the backend's own
   409 guard, is only rendered at all once `root_cause_summary` and `confidence_level` are both
   present (otherwise resolving would always 409). `npm run build` passes cleanly on both
   changed tabs; existing frontend test suite unaffected (2 pre-existing, unrelated jwt.test.ts
   failures only).
4. Test: resolving an incident makes it (and only it, among resolved ones) eligible as a
   similar-incident match on a subsequent alert in the same service, in an integration test
   seeding two incidents (one resolved, one not) with near-identical embeddings.
   **Done**: `test_resolving_an_incident_makes_it_the_only_eligible_similar_match` in the same
   new test file seeds two incidents with near-identical (not equal) embeddings, one resolved
   and one investigating, and confirms only the resolved one is returned.

   Full backend suite re-run after Phase 5: 48 failed / 799 passed (vs. the Phase 4 baseline's
   49 failed / 795 passed) -- the one net-fixed failure is
   `test_similar_incidents_require_successful_triage_and_valid_rca` (now passing for the
   correct reason), 0 new failures, +4 new tests (3 in the new file, 1 existing test's
   assertion corrected).

## Phase 6 — Usage tracking fix (Requirement 4) (DONE — verified, 0 regressions)
(No file deletion needed in this phase — `async_workers/runbook_proposal_job.py` is handled in
Phase 7, unrelated to Phase 3's new, differently-packaged file of the same basename.)
1. Hook `record_runbook_usage(event_type="investigation", ...)` into
   `search_in_knowledge_base_async` per spec §5, own session, own try/except, never raises.
   **Done**: added `_record_investigation_usage(selected_docs)` helper in
   `knowledge_rag.py`, called right after the "Final selection" log (i.e. the exact
   post-similarity + hard-limit-filtered set handed to the orchestrator). Gated behind
   `is_incident_intelligence_enabled()` (lazy import, consistent with the rest of the PR's
   flag-gating pattern); loops per selected doc with its own `async_db_session()` and its
   own try/except per runbook -- never raises, matching spec §5 exactly.
2. Extend the `runbook_usage_events.event_type` check constraint to include
   `'investigation'` if not already inclusive.
   **Done**: constraint was `event_type IN ('view', 'incident_link')` (not yet inclusive);
   extended to `('view', 'incident_link', 'investigation')` in both the ORM model
   (`incident_intelligence.py`) and the `c3f8a2d71e64` migration (edited in place, per this
   PR's amend-in-place convention since it's unreleased). Verified against a real Postgres
   instance (not just the ORM) in new file `test_runbook_usage_events_constraint.py`:
   parametrized test confirms all three values are accepted and a bogus value is rejected
   with `ck_runbook_usage_events_type`; confirmed discriminating by temporarily reverting
   the constraint and re-running (the `'investigation'` case fails as expected without the
   fix). Also re-verified the full migration chain end-to-end on a disposable Postgres
   container by stepping through all 24 revisions one at a time (`alembic upgrade <rev>`
   per revision, to avoid an unrelated, pre-existing upstream `main` bug where running the
   entire chain in one transaction fails on `d2f6a8b1c4e7`'s `ALTER TYPE ... ADD VALUE` /
   same-transaction enum-value-use ordering -- confirmed via `git diff origin/main` that
   this file is byte-identical to upstream `main` and therefore out of scope for this PR);
   `alembic heads` resolves to the single expected head `c3f8a2d71e64` and the deployed
   constraint's `\d runbook_usage_events` output matches exactly.
3. Test: RAG tool call with a forced `record_runbook_usage` DB failure still returns its
   normal answer; successful call increments `usage_count`/`last_used_at` for each selected
   runbook only (not all retrieved candidates).
   **Done**: 4 new tests in `test_knowledge_rag.py`'s `TestRecordInvestigationUsage`: flag
   disabled skips tracking entirely (zero drift), successful call tracks only the final
   LLM-selected runbook (not an unselected retrieved candidate also present in the result
   set), a forced `record_runbook_usage` exception still returns the normal RAG answer
   content, and selecting zero runbooks skips the hook entirely. All 9 pre-existing tests
   in the same file continue to pass unchanged (confirmed before adding the new ones).

   Full backend suite re-run after Phase 6: 48 failed / 807 passed (vs. the Phase 5
   baseline's 48 failed / 799 passed) -- identical failure set, 0 new failures, +8 new
   tests (4 usage-tracking unit tests + 4 real-Postgres constraint tests).

## Phase 7 — Dead schema removal (DONE — verified, 0 regressions)
(The dead *code* path, `create_runbook_draft` & friends, is removed earlier in Phase 3 step 0
since it shares a file with Phase 3's live work — this phase only handles schema/infra. No
ordering dependency on Phase 3 for step 2 below — see the correction in Phase 3 step 3.)
1. Remove `incident_outbox_events` table/model/migration block entirely.
   **Done**: deleted the `IncidentOutboxEvent` class from `incident_intelligence.py` (verified
   first it had zero references anywhere — not re-exported in `models/db/__init__.py`, not
   imported by any API/service/test); removed its `op.create_table("incident_outbox_events", ...)`
   + `op.create_index("idx_incident_outbox_pending", ...)` block from `c3f8a2d71e64`'s
   `upgrade()` and the matching `op.drop_table("incident_outbox_events")` from its `downgrade()`
   (edited the unreleased migration in place, per this PR's amend-in-place convention — this
   migration has never shipped, so there is nothing to additionally migrate away from in a real
   deployment). `JSONB`/`postgresql` imports in both files confirmed still used elsewhere, so no
   import cleanup was needed.
2. Delete `core/backend/src/server/async_workers/runbook_proposal_job.py` (retired outbox
   compatibility shim, unused, in a different package from Phase 3's new job file of the same
   basename — can be done in any order relative to Phase 3).
   **Done**: deleted. Confirmed via `git log origin/main -- <path>` that this file never existed
   on `main` (it was introduced and retired entirely within this feature branch), so there is no
   live production Redis-scheduler job referencing it to migrate away from either.
3. Remove the `enqueue_pending_incident_outbox_events` references in
   `schedule_incident_intelligence_jobs()`.
   **Done**: removed from the `scheduled_functions` cancel-tuple in `schedule_jobs.py`, leaving
   only `"scan_runbooks_for_review"`.
4. Re-run `alembic heads`/`alembic upgrade head` gate (schema shape changed again).
   **Done**: re-verified the full 24-revision chain end-to-end on a disposable Postgres
   container, stepping one revision at a time (same method as Phase 6, to avoid the unrelated
   pre-existing upstream `main` bug in `d2f6a8b1c4e7` documented there) — all 24 steps succeed,
   `alembic heads` resolves to the single expected `c3f8a2d71e64`, and `\dt` confirms
   `incident_outbox_events` is absent with no orphaned index/constraint. Additionally verified
   `downgrade(b2c3d4e5f6a7)` → `upgrade(c3f8a2d71e64)` round-trips cleanly with the outbox table
   staying gone both ways (confirming `upgrade()`/`downgrade()` symmetry wasn't broken by the
   edit). Also confirmed `import src.server.schedule_jobs` and `src.server.models.db` both still
   import cleanly and `IncidentOutboxEvent` is fully gone from the module (`hasattr` check).
   Full backend suite re-run after Phase 7: 48 failed / 807 passed — identical failure set and
   count to the Phase 6 baseline, 0 new failures, 0 new tests needed (this phase is pure dead-code
   removal with no new behavior to cover).

## Phase 8 — Race-condition hardening (DONE — verified, 0 regressions)
(Zero pre-existing tests touched `runbook_generation.py`'s functions at all before this
phase -- confirmed via `grep` first. All coverage below is net-new, not a rewrite of
existing tests.)
1. `append_runbook_version`: retry-on-`IntegrityError` (1 retry, re-fetch max).
   **Done**, in `runbook_generation.py`. Wraps the read-max + insert in a
   `session.begin_nested()` SAVEPOINT (not a full `session.rollback()`, since this is
   called from `approve_runbook_proposal` *after* that endpoint has already flushed the
   proposal's `status="approved"` update on the same session but *before* its own final
   commit -- a full rollback here would silently discard that approval). On
   `IntegrityError` (two near-simultaneous approvals both computing the same next
   `version_number` and colliding on `uq_runbook_versions_number`), retries exactly once
   with a freshly re-read max.
   **Bugs found and fixed while verifying with a real forced collision (not just reasoning
   about the code)**: (a) the original attempt called `session.add(version)` *before*
   entering the `begin_nested()` block -- SAVEPOINT-scoped rollback only correctly expunges
   objects that were added *inside* the savepoint's scope, so on collision the retry's own
   insert then raised `PendingRollbackError` instead of recovering (root-caused by writing
   a real two-session forced-collision repro script instead of trusting the happy-path
   test alone); fixed by moving `session.add()` inside `begin_nested()`. (b) a leftover
   manual `session.expunge(version)` after the caught `IntegrityError` then raised
   `InvalidRequestError` because SAVEPOINT rollback had *already* auto-expunged it --
   removed the redundant call.
2. `create_runbook_review_proposal`: `INSERT ... ON CONFLICT DO NOTHING RETURNING id`,
   `None` = already queued.
   **Done**. Replaced the check-then-insert (`SELECT ... WHERE pending REVIEW exists` then
   `session.add()`) with a single `insert(RunbookProposalDBModel).values(...)
   .on_conflict_do_nothing(index_elements=[runbook_id], index_where="proposal_type =
   'REVIEW' AND status = 'pending'")`, matching the exact shape of the partial unique index
   `idx_runbook_proposals_one_pending_review` (confirmed present in the real migrated
   schema, not just the ORM metadata) and the same `insert(...).on_conflict_do_nothing(...)
   .returning(...)` style already used by `record_runbook_usage` elsewhere in this PR.
   Returns `None` (caller already treats this as "already queued, skip") when the conflict
   fires -- no `IntegrityError` ever reaches the caller.
3. Concurrency tests for both (two simultaneous calls → one surviving row, no 500).
   **Done**, new file `server/services/tests/test_runbook_generation_race_conditions.py`
   (5 tests, real Postgres+pgvector testcontainer -- a mocked session can't trigger a real
   unique-constraint collision). For `append_runbook_version`, a plain `asyncio.gather()`
   of two calls was tried first and found to be **timing-flaky and not a real test** --
   on a single-threaded event loop one call's full SELECT+INSERT+COMMIT can simply finish
   before the other's SELECT even starts, "passing" without ever exercising the retry path.
   Fixed by patching `session.scalar` to release both callers from a 2-party
   `asyncio.Barrier` immediately after their first `max(version_number)` read, deterministically
   forcing both to compute the same next version number and collide on insert. Both the
   `append_runbook_version` and `create_runbook_review_proposal` concurrency tests were
   confirmed discriminating by temporarily reverting each fix in isolation and re-running:
   both fail against the old code (one with `PendingRollbackError`/`InvalidRequestError`
   before the two bugs above were found and fixed, then a clean `IntegrityError`/
   `UniqueViolationError` against the pre-Phase-8 code once those were fixed; the other
   with a bare `IntegrityError`), and both pass against the fixed code. Also confirmed the
   two relied-upon constraints/indexes exist in the real `alembic upgrade head` schema (not
   just `Base.metadata.create_all`): `uq_runbook_versions_number` and
   `idx_runbook_proposals_one_pending_review`.
   Full backend suite re-run after Phase 8: 48 failed / 812 passed -- identical
   pre-existing failure set to the Phase 7 baseline, 0 new failures, +5 new tests.

## Phase 9 — Full regression pass (DONE — verified, 0 regressions)
1. Run full backend test suite (`pytest`) — not just the new/changed test files — since this
   PR touches `triage_job.py`, `group_triage_service.py`, `group_triage_job.py`,
   `schedule_jobs.py`, all of which are shared with remediation and evaluation.
   **Done.** 812 passed, 48 failed, 1 skipped. Confirmed the 48 failures are pre-existing and
   unrelated: `git log feature/incident-intelligence..main` is empty (branch is fully
   up to date with `main`), and the same 48 tests fail for the same reasons (DoS-protection
   fixtures, webhook `KeyError`s, auth-claims assertions, etc. — none touch incident
   intelligence, remediation, or runbook code) independent of this PR's changes.
2. Run frontend build/typecheck + any existing component tests touched
   (`RootCauseTab`, `GroupRootCauseTab`, `runbook-review`).
   **Done.** `npm run build` succeeds cleanly (includes the new `ResolveIncidentDialog`
   chunk). No `tsc`/typecheck step exists in this project's build (`vite build` only,
   `typescript` isn't even a listed dependency) — noted as a pre-existing gap, not
   something this PR can close in scope. Full frontend test suite is only 3 files total
   in this repo (`jwt.test.ts`, `helper.test.ts`, `login.test.tsx`) — none cover
   `RootCauseTab`/`GroupRootCauseTab`/`runbook-review`/`ResolveIncidentDialog`, so there is
   no existing component-test coverage to re-run for the touched components. The 2 failures
   in `jwt.test.ts` are pre-existing and unrelated (jwt utils untouched by this PR).
3. `local-demo-create.yml` dry run three times: (a) flag OFF (default) — prove zero behavioral
   drift from current `main`; (b) flag ON with `remediation_generation_enabled` OFF — confirm
   Mode A fires auto-proposal at RCA-completion exactly as before remediation integration was
   added; (c) flag ON with remediation also ON — confirm Mode B holds the proposal until a
   remediation step is approved, and that the resulting runbook draft's prompt contains the
   approved-steps section, not just the raw RCA guess (per TECHNICAL_SPEC §8/§9 checklist).
   **(a) done against the real CI pipeline; (b)/(c) done via the existing Mode A/B
   integration-test suite instead of a live API dry run — see details below.**
   - Committed Phases 2-8 (previously uncommitted working-tree changes going back several
     phases — only now discovered via `git status` showing 113 pending files) and pushed to
     `feature/incident-intelligence` (commit `8d5b1580`), updating PR #118.
   - First dispatch of `local-demo-create.yml` for this branch failed at "Deploy CloudMax
     stack" with `ghcr.io/maplelabs/cloudmax/diagnostic-mcp-server:sha-8d5b1580541a: not
     found`. **Root cause (and the same root cause as the originally-reported failed run,
     `50268523146`/job `155044625640`, investigated earlier in this session but blocked at
     the time by unavailable GH Actions log archives): `image-build-push.yml` only
     auto-triggers on push to `main`; a feature-branch commit has no corresponding GHCR image
     until someone manually runs `workflow_dispatch` on that workflow for that branch first.**
     `local-demo-create.yml` has no awareness of this — it just assumes the
     `sha-<commit>`-tagged images already exist for whatever branch it's told to deploy.
   - Fixed by manually dispatching `image-build-push.yml` on `feature/incident-intelligence`
     (run `51058117302`, all 5 components built/pushed in ~7 min), then re-dispatching
     `local-demo-create.yml` (run `51059315773`). This run **succeeded end-to-end** —
     migrations (the full 23-revision chain including the Phase 0/7 fixes), LLM/embedding
     config seed, admin user seed, sample-runbook seed, hotel-reservation-app deploy,
     fault-injector deploy, Grafana MCP provisioning, and health check all passed, with
     `incident_intelligence_enabled` at its default (OFF) — confirming scenario (a), zero
     behavioral drift from `main`, on real infrastructure. Environment torn down afterward
     (run `51062440777`) to free the shared runner.
   - Scenarios (b)/(c) (Mode A vs Mode B auto-proposal gating) were **not** exercised via live
     API calls against that deployment: this sandbox has no network route to the self-hosted
     runner (`shubham`) or its published ports, and `local-demo-create.yml` has no
     `workflow_dispatch` input to set `incident_intelligence_enabled` /
     `remediation_generation_enabled` at deploy time (they're Setup-UI/`app_config` toggles,
     only reachable by calling the running instance's API). As a substitute, re-ran the
     existing `TestMaybeAutoProposeRunbookRemediationGating` and `TestModeBEndToEndOrdering`
     suites in `test_incident_intelligence.py` against the exact code in commit `8d5b1580`
     (the same commit deployed above) — all 11 cases pass: Mode A firing on confidence alone
     (both "no remediation" and "remediation errored" cases), Mode B blocking until a step is
     approved (queued/processing/success remediation states), Mode B firing once approved, and
     the RCA-first / approval-first / reject-or-never-decide end-to-end orderings. This proves
     the gating logic itself at the job/DB level on real Postgres, but does **not** prove the
     Setup UI toggle, the live triage pipeline, and the runbook-proposal job wire together
     correctly end-to-end against a real deployed stack — flagged below as a follow-up.
4. Re-review the diff against this plan's checklist one item at a time before requesting
   re-review on PR #118.
   **Done.** Phases 0-8 are each implemented, tested, and now committed (`7e012102` through
   `8d5b1580` on `feature/incident-intelligence`, PR #118). Backend suite clean relative to
   `main`'s own baseline; frontend builds; CI deploy succeeds with the flag off (default);
   Mode A/B gating logic independently verified. PR #118 is ready for re-review.

## Follow-up before merge (not closed by this PR, flagged for the reviewer)
- Live, API-driven verification of scenarios (b) and (c) above (toggling
  `incident_intelligence_enabled`/`remediation_generation_enabled` via Setup UI or
  `app_config` against a real deployed instance, then driving an actual alert through triage
  and confirming the resulting runbook proposal's Mode/content) has not been done — only the
  underlying job-level logic has. Recommend doing this once during manual QA before merging,
  using the fault-injector platform already deployed alongside CloudMax in
  `local-demo-create.yml` to generate a real alert to triage.
- `image-build-push.yml` has no safeguard against `local-demo-create.yml` being dispatched for
  a feature-branch commit whose images were never built — worth a follow-up fix (e.g. have
  `local-demo-create.yml` check image existence up front and fail with a clear message, or
  auto-trigger the image build itself) so this doesn't surprise the next person testing a
  feature branch. Out of scope for this PR.

## Rollback safety
Because every new behavior is gated behind `incident_intelligence_enabled` (default OFF) and
every new job is additive/separate from existing ones, merging this PR is safe even if a bug
is later found in the new code path: disabling the flag in Setup (or via `app_config`
directly) immediately reverts all triage/group-triage/RAG behavior to current `main`'s, with
no migration rollback required. Only a genuine migration-chain problem (Phase 0/7) would need
a real rollback, which is why those are front-loaded and gated hardest.

## Open follow-ups (explicitly out of scope for this PR, noted for later)
- Surfacing "used in N investigations" in the runbook/incident UI (deferred per stakeholder
  decision — silent signal only for now).
- Any change to `_similar_runbooks` or the 80%-duplicate-detection threshold — unaffected by
  this plan, already correct per review.
