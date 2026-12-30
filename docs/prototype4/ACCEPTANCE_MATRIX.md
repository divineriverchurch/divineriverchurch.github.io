# Prototype 4 Acceptance Matrix

Status: WP0-WP7 complete on `joels-branch` (Prototype 4 release candidate).

Work package commits on `joels-branch`:

- `7a207e4` WP1 - importer approval guard and dry-run workflow
- `005bea0` WP2 - 3-month Previous Events window, archive, lifecycle refresh
- `3a0212c` WP3 - `Africa/Kampala` overnight prayer day-of timer
- `1c471b7` WP4 - Home empty-state alignment and archive/recording checks
- `263785d` WP5 - admin fail-closed guards, env template, CI
- `6883c90` WP6 - gallery backup verification and cleanup plan workflows
- WP7 commit - dev URL warning, Cloudflare `_headers`, release docs sync

Full suite command:

```bash
python3 -m pytest -q -rs
```

Latest result: `162 passed, 0 skipped` (verified 2026-12-30 on Correction 4 branch).

Supporting verification:

```bash
python3 -m compileall -q build.py scripts admin_worker
SITE_BASE_URL=https://divineriverchurch.org python3 build.py
SITE_BASE_URL=http://localhost:8001 python3 build.py
node --check src/assets/js/main.js
git diff --check
```

Prototype 4 work-package coverage:

| WP | Delivered | Primary tests |
| --- | --- | --- |
| WP1 | `--publish` requires `--approval-ref` + `--confirm-approved`; fixture-to-production blocked; `annual-planner-dry-run.yml` | `tests/test_import_planner_guard.py` |
| WP2 | `DEC-01` 3-month default, collapsed archive, calendar-month clamping, rebuilt daily refresh | `tests/test_event_lifecycle.py`, `tests/test_events_ui_and_videos.py` |
| WP3 | `DEC-05` `00:00`-to-next-`00:00` `Africa/Kampala` visibility timer; JS boundary tests | `tests/test_programmes_and_sessions.py` |
| WP4 | `DEC-06` omission, `home.events.empty_message`, archive recording integration | `tests/test_events_ui_and_videos.py` |
| WP5 | Explicit `ADMIN_ENV=local|test` mock guard, draft-PR email redaction, `.env.example`, `ci.yml` | `tests/test_admin_mvp.py`, `tests/test_wp5_admin_artifacts.py` |
| WP6 | Manual read-only backup verify and dry-run cleanup plan workflows | `tests/test_wp6_gallery_workflows.py` |
| WP7 | Dev URL warning uses resolved URL; `dist/_headers`; release docs and output checks | `tests/test_wp7_release_readiness.py` |

## Task 6 - skipped CI tests (2026-12-23)

CI run `51025941405` on reviewed commit `020605d` reported `74 passed, 6 skipped in 5.97s`. A fresh Python 3.12 virtualenv with only `requirements.txt` reproduced it exactly: `PyYAML` was missing, so the workflow-YAML tests skipped via `pytest.importorskip("yaml")`.

Exact pre-fix skipped node IDs and reasons:

```text
tests/test_event_lifecycle.py::test_WP2_event_refresh_workflow_is_valid_yaml
  SKIPPED: could not import 'yaml': No module named 'yaml'

tests/test_import_planner_guard.py::test_annual_planner_dry_run_workflow_is_valid_yaml
  SKIPPED: could not import 'yaml': No module named 'yaml'

tests/test_wp5_admin_artifacts.py::test_WP5_ci_workflow_is_read_only_and_secret_free
  SKIPPED: could not import 'yaml': No module named 'yaml'

tests/test_wp6_gallery_workflows.py::test_WP6_gallery_workflow_is_dispatch_only_read_only_and_safe[workflow_path0]
tests/test_wp6_gallery_workflows.py::test_WP6_gallery_workflow_is_dispatch_only_read_only_and_safe[workflow_path1]
  SKIPPED [2]: could not import 'yaml': No module named 'yaml'

tests/test_wp6_gallery_workflows.py::test_WP6_gallery_workflow_inputs_and_guard_notices
  SKIPPED: could not import 'yaml': No module named 'yaml'
```

Fix: pinned `PyYAML==6.0.1` in `requirements.txt`; `ci.yml` installs requirements before pytest, sets up Node.js before pytest, and runs `python3 -m pytest -q -rs`. The redundant late `pyyaml` install was removed. No test assertions were weakened or removed.

Post-fix commands on `main`:

```bash
python3 -m pytest -q -rs
python3 -m compileall -q build.py scripts admin_worker
SITE_BASE_URL=https://divineriverchurch.org python3 build.py
node --check src/assets/js/main.js
git diff --check
```

Result: `80 passed, 0 skipped`. `AT01-AT30` and `REG01-REG05` execute with no skips.

Date check: today is Wednesday 2026-12-23 EAT. The overnight-prayer visibility test uses fixed timestamps, including Wednesday midnight boundaries, so it does not depend on the current date.

Still open: Tasks 1-5 and 7 of the correction plan; owner-only Cloudflare/production verification; manual phone/desktop screenshot capture. The live CI run for this change must be checked on the pushed commit SHA - no live CI pass is claimed here before it executes.

## Automated acceptance tests (AT01-AT30)

| ID | Scenario | Test reference | Status |
| --- | --- | --- | --- |
| AT01 | All 145 rows from `events_2026.csv` stage cleanly | `tests/test_import_annual_planner.py::test_AT01_full_corpus_stages_cleanly` | Pass |
| AT02 | Minimal event record with only mandatory fields stages | `tests/test_import_annual_planner.py::test_AT02_minimal_record` | Pass |
| AT03 | Missing mandatory fields, invalid dates, and reversed date ranges rejected | `tests/test_import_annual_planner.py::test_AT03_invalid_inputs_rejected` | Pass |
| AT04 | Re-import is idempotent with deterministic stable IDs | `tests/test_import_annual_planner.py::test_AT04_idempotent_reimport` | Pass |
| AT05 | Collision detection remains available without data loss | `tests/test_import_annual_planner.py::test_AT05_collision_detection` | Pass |
| AT06 | Approved future event hidden before `publish_from` | `tests/test_event_lifecycle.py::test_AT06_approved_future_hidden_before_publish_from` | Pass |
| AT07 | Event becomes Upcoming at exact `publish_from` boundary in `Africa/Kampala` | `tests/test_event_lifecycle.py::test_AT07_becomes_upcoming_at_publish_from_boundary` | Pass |
| AT08 | Draft, cancelled, postponed, and rejected events excluded | `tests/test_event_lifecycle.py::test_AT08_draft_cancelled_postponed_excluded` | Pass |
| AT09 | Multi-day and single-day sessions maintain progress and ongoing state | `tests/test_programmes_and_sessions.py::test_AT09_multi_day_progress_stays_ongoing_between_sessions`, `test_AT09_single_day_groups_sessions_and_omits_progress_without_schedule`, `test_AT09_session_validation_rejects_bad_schedules` | Pass |
| AT10 | Completed event leaves Upcoming and moves to Previous | `tests/test_event_lifecycle.py::test_AT10_event_leaves_home_upcoming_moves_to_previous` | Pass |
| AT11 | Historical look-back respects `DEC-01` configuration | `tests/test_event_lifecycle.py::test_AT11_historical_look_back_respects_dec_01` | Pass |
| AT12 | Late or missed scheduler recomputes exact state without drift or duplicates | `tests/test_event_lifecycle.py::test_AT12_late_missed_scheduler_recomputes_state` | Pass |
| AT13 | Weekly overnight recurrence crosses year boundary; exceptions cancel or override | `tests/test_programmes_and_sessions.py::test_AT13_weekly_wednesday_overnight_crosses_year_boundary`, `test_AT13_weekly_exception_cancels_or_overrides_occurrence` | Pass |
| AT14 | Monthly last-Friday recurrence handles all month lengths | `tests/test_programmes_and_sessions.py::test_AT14_monthly_last_friday_handles_all_month_lengths` | Pass |
| AT15 | Inactive programmes absent; `DEC-05` Wednesday overlap preserved and flagged | `tests/test_programmes_and_sessions.py::test_AT15_inactive_programmes_absent_and_dec05_overlap_preserved` | Pass |
| AT16 | Events page renders ongoing, upcoming, and previous collections | `tests/test_events_ui_and_videos.py::test_AT16_renders_ongoing_upcoming_and_previous_collections` | Pass |
| AT17 | Previous carousel and collapsible cards are keyboard accessible | `tests/test_events_ui_and_videos.py::test_AT17_previous_carousel_and_collapsible_cards_are_accessible` | Pass |
| AT18 | Event recordings validate and render without playlist claims | `tests/test_events_ui_and_videos.py::test_AT18_published_recordings_validate_and_render_without_playlist_claim`, `test_AT18_recording_validation_rejects_bad_or_duplicate_records` | Pass |
| AT19 | Missing poster and recordings render cleanly without broken output | `tests/test_events_ui_and_videos.py::test_AT19_missing_poster_and_recordings_have_no_broken_output` | Pass |
| AT20 | Unauthorised, forged, expired, wrong-audience, and mock-auth requests fail with no side effects | `tests/test_admin_mvp.py::test_AT20_unauthorised_requests_have_no_side_effects`, `test_AT20_forged_csrf_and_origin_are_rejected_before_writes`, `test_AT20_mock_auth_is_impossible_in_production_or_cloudflare_preview` | Pass |
| AT21 | Role separation and server-derived approval metadata enforced | `tests/test_admin_mvp.py::test_AT21_role_separation_and_server_derived_approval_metadata` | Pass |
| AT22 | Editor-to-approver draft PR flow, audit trail, independent cleanup approval, and GitHub App adapter work | `tests/test_admin_mvp.py::test_AT22_editor_to_approver_flow_creates_draft_pr_and_audit_trail`, `test_AT22_cleanup_requires_an_independent_administrator`, `test_AT22_github_app_adapter_creates_authenticated_draft_pr` | Pass |
| AT23 | Corrupted or unreadable backup fails closed without changing active manifest | `tests/test_gallery_media.py::test_at23_corrupted_or_unreadable_backup_fails_without_changing_active_manifest` | Pass |
| AT24 | Invalid images rejected and active media unchanged | `tests/test_gallery_media.py::test_at24_invalid_images_are_rejected_and_active_media_stays_unchanged` | Pass |
| AT25 | Approved replacement publishes atomically with verified rollback | `tests/test_gallery_media.py::test_at25_approved_replacement_publishes_atomically_with_verified_rollback` | Pass |
| AT26 | Cleanup before 90 days rejected even for administrator | `tests/test_gallery_media.py::test_at26_cleanup_before_90_days_is_rejected_even_for_admin` | Pass |
| AT27 | Cleanup requires 90-day retention and independent second approval | `tests/test_gallery_media.py::test_at27_cleanup_requires_90_days_and_independent_second_approval` | Pass |
| AT28 | Stale revision and concurrent publish are serialized | `tests/test_gallery_media.py::test_at28_stale_revision_and_concurrent_publish_are_serialized` | Pass |
| AT29 | Rollback rehearsal restores known-good gallery manifest and static build state after failed update | `tests/test_acceptance_and_regression.py::test_AT29_rollback_rehearsal_restores_known_good_manifest_and_build_state` | Pass |
| AT30 | Home renders honest empty state when no previous events exist | `tests/test_event_lifecycle.py::test_AT30_home_renders_honest_empty_state_no_past_events` | Pass |

## Regression checks (REG01-REG05)

| ID | Regression check | Test reference | Status |
| --- | --- | --- | --- |
| REG01 | Full 8-route build preserves floating glassmorphism navbar, 3-mode `System`/`Light`/`Dark` theme switcher, and mobile navigation markup across generated pages; event collections remain unique and source-year fixtures excluded | `tests/test_acceptance_and_regression.py::test_REG01_full_site_build_preserves_navbar_theme_switcher_and_mobile_navigation`; `tests/test_events_ui_and_videos.py::test_REG01_event_collections_remain_unique_and_source_year_excluded` | Pass |
| REG02 | Existing YouTube sermon sync pipeline remains functional and 56-record sermon baseline remains valid | `tests/test_acceptance_and_regression.py::test_REG02_youtube_sync_pipeline_and_56_record_sermon_baseline_remain_functional`; `tests/test_events_ui_and_videos.py::test_REG02_prepare_context_preserves_programmes_and_event_context` | Pass |
| REG03 | `His Touch Worship Experience 2026` poster, 6-image gallery, Featured Guests, and external TikTok link intact | `tests/test_acceptance_and_regression.py::test_REG03_his_touch_poster_gallery_featured_guests_and_external_links_intact`; `tests/test_events_ui_and_videos.py::test_REG03_existing_event_and_programme_constraints_still_hold` | Pass |
| REG04 | `SITE_BASE_URL` propagates into `dist/sitemap.xml`, `dist/robots.txt`, and canonical links on all 8 pages; 404 has no canonical | `tests/test_acceptance_and_regression.py::test_REG04_deployment_metadata_propagates_site_base_url` | Pass |
| REG05 | Full `dist/` scan contains no admin secrets, private drafts, staff email allow-lists, staging files, or admin routes | `tests/test_acceptance_and_regression.py::test_REG05_full_dist_scan_has_no_secrets_private_drafts_or_staff_allowlists`; `tests/test_admin_mvp.py::test_REG05_public_build_excludes_admin_secrets_and_private_drafts` | Pass |

## Coverage notes

- `AT29` is intentionally a rehearsal: it snapshots a known-good static build, corrupts it, rebuilds from source, compares output hashes, then publishes a gallery replacement, forces a failed update, and rolls back to the original manifest and bytes.
- `REG01` checks all eight generated page routes, shared header/nav/theme markup, CSS design tokens, and JavaScript initialization tokens.
- `REG04` requires canonical URL support in `build.py` and `src/templates/base.html`. The 404 page intentionally emits no canonical link.
- `REG05` scans binary and text output files by raw bytes, not only UTF-8 text.
- WP2 keeps all completed events published: the last three calendar months are in `previous_events`, older events in the collapsed `archived_events` archive. `His Touch 2026` remains in Previous on the release build date.
- WP3 keeps the `20:00-04:00` prayer times unchanged. The owner window is `00:00` to next-day `00:00` EAT, so the card hides four hours before the session ends; `visible_until_next_day: "04:00"` covers the full session if the owner chooses that later.
- WP7 builds both production and `http://localhost:8001`, checks all eight canonical URLs, `?v=<hash>` CSS/JS URLs, `_headers`, sitemap, robots, theme tokens, and a clean `dist/` scan.


## Correction plan final state (Tasks 1-7)

Commits on `main`: `ddaf21e` (Task 6), `337be81` (Task 1), `24808e6` (Task 2), `a22b595` (Task 4), `a1cfa6c` (Task 5), `2e6415a` (Task 3), `de2acbc` (Task 7), plus the isolated gallery rehearsal commit.

- AT01-AT30 and REG01-REG05: Pass, no skips.
- Latest full suite: `158 passed` (Correction 3 branch, 2026-12-29).
- Task 3: approved gallery replacement builds an allow-listed public PR payload; local publish records PR status and never claims public deployment from the local switch alone. `tests/test_task3_public_gallery.py` now applies the payload to an isolated temp site copy, builds it, verifies approved image SHA-256 values and unchanged poster bytes, then rehearses failed-build rollback from the verified version.
- Task 7: scheduled refresh uses the live `Africa/Kampala` clock, queues overlapping runs, deploys only from `refs/heads/main`, and writes a step summary.
- Owner-only checks remain: `DEC-02` approved 2027 planner, `DEC-03` Cloudflare/Access/GitHub App/private storage/CSRF/deploy hook, `DEC-04` His Touch confirmation, `DEC-05` `00:00` vs `04:00` sign-off, `DEC-06` confirmation, manual screenshots, first live scheduled run, and `prototype-4` tag creation.


## Correction 1 - JSON importer and future-year calendars

Branch `prototype-4-final-corrections` hardens the planner JSON importer and future-year calendar handling without modifying the 2026 planner fixtures or live event data.

- Malformed non-object JSON rows, invalid/negative declared year or count, conflicting row `source_year` values, malformed CSV extra columns, count mismatches on publish, and unknown planner fields on publish are rejected.
- JSON years can be declared, supplied with `--source-year`, inferred from unanimous row metadata, or inferred from unanimous row dates. Next-year dates within the planner window are accepted; dates beyond `year + 1` are rejected.
- Re-serialized, renamed, or copied 2026 fixtures remain blocked by raw digest, normalized row digest, row fixture IDs/source refs, and explicit fixture metadata. Fixture markers propagate to staged records and lifecycle checks.
- `tests/test_correction1_importer_and_future_calendars.py` covers future-year JSON import/publish, year inference, malformed JSON, fixture bypass attempts, count/unknown-field publish rejection, and a fixed-clock `Africa/Kampala` lifecycle check for an approved 2027 event.


## Correction 2 - Event lifecycle and publication approval

Branch `prototype-4-final-corrections` centralizes event approval and public eligibility in one fail-closed helper used by `compute_event_status()`, `compute_event_collections()`, and `build.py`.

- All present `editorial`, `editorial_status`, `review_status`, `approval_status`, `status`, `admin_state`, and `published` values are validated. Unknown, contradictory, disallowed (`draft`, `pending`, `pending_review`, `pending review`, `rejected`, `withheld`, `cancelled`, `postponed`, `test`), and fixture records are excluded from every public collection with diagnostics.
- `publish_from` accepts only strict ISO dates or datetimes in `Africa/Kampala`; malformed values, booleans, numbers, invalid calendar dates, conflicting override fields, and unauthorized override fields block the record from all collections without falling back to the default. Absent `publish_from` keeps the 2-calendar-month default with corrected month-end clamping.
- The publication-opening boundary now runs before temporal classification, so a future `publish_from` hides already-started or ended events everywhere. Existing session, overnight, gap, date-only, and final-end boundaries are preserved.
- `previous_events` and `archived_events` require explicit `historical_approved: true`. Only the `His Touch Worship Experience 2026` record in `src/data/events.json` received that single new field; its date, time, poster, gallery, featuring, and links are unchanged.
- `tests/test_correction2_event_approval.py` covers full boundary chains, aliases, conflicts, invalid/conflicting overrides, future publish windows, historical gating, build warnings, and fixed-clock rendering on `2026-12-28T18:25:00+03:00`.
- Existing synthetic past-event fixtures updated with `historical_approved: true` because they intentionally test Previous/archive transitions: `test_AT10_event_leaves_home_upcoming_moves_to_previous`, `test_AT12_late_missed_scheduler_recomputes_state`, `_completed_event` used by WP2 archive tests, `test_Task2_date_only_event_is_active_on_its_date`, and `multi_night_event` in `test_AT09_multi_day_progress_stays_ongoing_between_sessions`. No assertions were weakened, removed, or skipped.
- Full suite: `146 passed, 0 skipped` (verified 2026-12-28).


## Correction 5 - Private draft idempotency isolation

Branch `prototype-4-final-corrections` scopes draft idempotency records to the authenticated actor, server-derived operation, and request ID, and migrates legacy global keys safely.

- `POST /admin/drafts` derives `actor_identity` from the verified normalized identity and `operation` from server routing; forged client identity/operation/protected fields are ignored.
- Payload SHA-256 fingerprints exclude server timestamps. Same-actor retries with the same payload return `200`/`idempotent: true` only after `read_drafts` and ownership checks; changed payloads return `409` with `request_id was already used with a different payload`.
- Different actors using the same `request_id` receive isolated drafts and cannot read each other's draft ID, private fields, marker, preview, or payload.
- SQLite uses a composite unique index on `(actor_identity, operation, request_id)`, `BEGIN IMMEDIATE`, busy timeout, and `IntegrityError` handling. Concurrent same-scope submissions create one draft; different actors both succeed; restart preserves idempotency, conflicts, and the audit hash chain.
- Legacy global-`idempotency_key` databases are backed up with the SQLite online backup API to `<db>.pre-scoped-idempotency.<timestamp>.bak` (verified, never overwritten), then atomically rebuilt with backfilled actor/operation/request ID/payload hash, preserved rows/audit chain, and no duplicate backup or rebuild on reopen.
- `tests/test_admin_mvp.py::test_Final5_*` covers actor isolation, forged identity, retry authorization, operation scope, legacy migration/backup/reopen, concurrency/restart, and audit integrity; `tests/test_task5_private_boundary.py` checks scoped idempotency metadata never enters public PR payloads.
- Full suite: `151 passed, 0 skipped` (verified 2026-12-28).


## Correction 3 - Gallery publication through GitHub, failure recovery, and safe retries

Branch `prototype-4-final-corrections` hardens the gallery GitHub App handoff and separates public PR creation from verified local activation.

- `GitHubAppAdapter.create_gallery_pr` uses fixed reviewed draft-PR `base="main"` and opaque `head="approved-update/<request_id>"` independent of `ADMIN_BASE_BRANCH`. It rejects base-commit drift with non-retryable `stale_source` before creating a branch or write.
- Every payload path is allow-listed (`src/data/events.json` and event-scoped image paths) and size/byte validated. Checked sequential Contents API `PUT`s send the exact current blob `sha` for existing branch files; absent files omit `sha`. Existing branch trees are accepted only when Compare shows no conflicting commits, every commit message matches the approved request, and every changed file is allow-listed.
- PUT `409`/`422` and foreign-content or foreign-commit conflicts fail non-retryably (`blob_sha_conflict`/`publication_conflict`) with no PR. Open draft PR lookup is idempotent; merged/closed/multiple PRs fail closed.
- `GalleryPRStore` persists durable `publication_status` (`staged`, `approved`, `pr_pending`, `pr_created`, `pr_merged`, `deployment_verified`, `failed`, `stale`) plus request/branch/commit/PR/file hashes, sanitized error metadata, `retryable`, and `failed_step` while preserving legacy `status` rows.
- GitHub-configured publish creates/resumes the PR, then stages a pending local version (`v2`) without changing the active manifest (`v1`) or claiming `public_site_updated`. Retrying a retryable failure resumes the same branch, skips already-desired files, and creates one PR. The no-GitHub legacy path remains immediate local publish for existing fixtures.
- New `GET /admin/gallery/publications/{request_id}` (`read_gallery`) and `POST /admin/gallery/replacements/{request_id}/verify-publication` (alias `/admin/gallery/publications/{request_id}/verify`, `rollback_gallery`) expose durable state and require exact recorded commit, passing CI, merged PR, and deployment verification before atomic activation with rollback to `v1`. Intermediate `pr_merged` and already-verified idempotent responses are safe.
- Cleanup preview/request/approve return `409 cleanup_blocked` while a publication is `pr_pending`, `pr_created`, `pr_merged`, `failed`, or `stale`.
- `tests/test_task3_public_gallery.py` uses a strict in-memory fake GitHub transport and isolated `tmp_path` storage (no live GitHub, production data, or media changes) covering allow-listing, stale source, blob conflicts, partial PUT resume, PR retry/idempotency, deferred activation, verification, cleanup gating, RBAC, and absence of staff emails in PR payloads.
- Full suite: `158 passed, 0 skipped` (verified 2026-12-29).

## Correction 4 - Connected staff dashboard workflows and direct canonical draft PRs

Branch `prototype-4-final-corrections` connects protected staff workflows end to end without auto-publishing.

- `admin_worker/canonical_updates.py` normalizes canonical event/programme/recording drafts, validates dates/times/YouTube URLs, preserves unrelated canonical data, and emits deterministic JSON. Event `display_date` includes the weekday; new events derive `display_time` from `start_time`; programme recurrence weekday/start/end stay synchronized.
- `GitHubAppAdapter.create_draft_pr` routes canonical drafts to `_create_canonical_draft_pr`: redacted public payload only, fixed `base=main`, opaque `head=approved-update/<draft_id>`, `draft=True`, checked Contents API `PUT`s with exact blob SHAs, allow-listed target paths, and matching draft PR reuse. Legacy drafts remain on the legacy path/base branch.
- `admin_worker/app.py` validates canonical targets on submission, enforces `expected_revision` (`409` on stale writes), supports preview/approve/reject revision checks, exposes canonical catalogue and gallery context/publications to templates, and records recording YouTube URLs.
- Staff dashboard, draft preview, and gallery preview templates now provide connected forms/actions, field-level preview, revision-aware review buttons, self-approval exclusion, field labels for accessibility, mobile layout, direct draft links, gallery context refresh, automatic tracked commit SHA for verification, and honest `PR failed`/`staged`/`deployment_verified` labels.
- Focused tests: `tests/test_admin_mvp.py::test_Correction4_canonical_event_draft_uses_revision_checks_and_canonical_target`, `tests/test_admin_mvp.py::test_Correction4_gallery_preview_does_not_offer_requester_self_approval`, `tests/test_task3_public_gallery.py::test_Correction4_canonical_adapter_updates_event_programme_and_recording_against_main`, and `tests/test_task3_public_gallery.py::test_Correction4_canonical_adapter_resumes_and_reuses_existing_draft_pr`.
- Full suite: `162 passed, 0 skipped` (verified 2026-12-30).
