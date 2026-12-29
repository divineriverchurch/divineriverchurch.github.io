# Prototype 4 Rollback and Incident Runbooks

These procedures protect the published static site, the event lifecycle workflow, gallery media versions, and the admin service. Use the least invasive procedure that restores a known-good state.

## 1. Bad static build or failed deployment

### Detection

- `python3 build.py` exits non-zero, or `dist/` is missing a required page, asset, `robots.txt`, or `sitemap.xml`.
- Generated pages lack required navbar/theme/navigation markup or canonical links.
- Production smoke check fails.

### Recovery

1. Identify the last known-good commit on the deployment branch. Do not edit `dist/` by hand.
2. If source validation failed before `clean_dist`, the existing `dist/` was not replaced; fix the data or source error locally.
3. If failure happened after `clean_dist`, rebuild from the known-good source revision:

```bash
git status
git log --oneline -5
python3 -m pytest -q
SITE_BASE_URL=<approved production URL> python3 build.py
git diff --check
```

4. For source regression on `joels-branch`, revert the offending commit on a new branch/commit or roll back to the approved known-good commit through the owner-approved workflow. Do not force-push or push directly to `main` without owner authorization.
5. Confirm output:

```bash
test -f dist/index.html
test -f dist/about/index.html
test -f dist/ministries/index.html
test -f dist/sermons/index.html
test -f dist/programmes/index.html
test -f dist/events/index.html
test -f dist/give/index.html
test -f dist/contact/index.html
test -f dist/404.html
test -f dist/robots.txt
test -f dist/sitemap.xml
test -d dist/assets
```

6. Confirm `dist/sitemap.xml` and `dist/robots.txt` use the intended base URL and canonical links match all eight pages. `REG04` verifies this in automated tests.
7. Confirm the Cloudflare Pages/GitHub Pages deployment points at the restored commit/build. The current `.github/workflows/deploy-pages.yml` deploys from `main`; changing branch/deployment settings requires owner approval.

### Known-good build rehearsal (AT29)

`tests/test_acceptance_and_regression.py::test_AT29_rollback_rehearsal_restores_known_good_manifest_and_build_state` automates the build recovery rehearsal:

1. Build a known-good isolated `dist/`.
2. Record SHA-256 hashes for every generated file.
3. Corrupt `dist/index.html` and remove `dist/sitemap.xml` to simulate a partial failed deployment.
4. Rerun `build.build()` from known-good source.
5. Assert the entire output tree hash matches the known-good snapshot.

## 2. Gallery media rollback

### Detection

- Wrong images, broken gallery layout, corrupted manifest, failed publication, or unauthorized media change.
- Audit action indicates `gallery_replacement_published` or `gallery_rolled_back` needs review.

### Recovery

1. Read the current gallery state/manifest for the event:
   `GET /admin/gallery/events/{event_id}`.
2. Verify the current manifest hash and source revision from the admin session.
3. Roll back using an administrator or developer session:

```json
{
  "event_id": "event-id",
  "expected_manifest_sha256": "current-manifest-sha256"
}
```

Send to `POST /admin/gallery/rollback` with valid `X-CSRF-Token`. Optionally include `target_version` to pin a known-good version; otherwise the previous/rollback version is used.

4. Verify:
   - response manifest hash equals the expected known-good hash;
   - active version and rollback version are correct;
   - poster and all gallery file bytes match the known-good version;
   - audit log contains `gallery_rolled_back` and `audit.verify()` succeeds;
   - pending backups remain intact.
5. If the backup/version verification fails, stop. Corrupted or unreadable backups fail closed and leave active media unchanged (`AT23`). Restore private backup storage from the approved private backup copy before retrying.

### Gallery publication failure recovery

1. Read durable publication state without exposing private fields:
   `GET /admin/gallery/publications/{request_id}`.
2. Confirm `publication_status`, `retryable`, `error_code`, `failed_step`, `commit_sha`, `pr_number`, and `public_site_updated`. The active manifest stays on the previous version until verified activation.
3. For `failed` with `retryable: true` (for example a transient GitHub `502`, interrupted PUT sequence, or resumed branch), retry the same `POST /admin/gallery/replacements/{id}/publish`. The adapter resumes `approved-update/<request_id>`, skips files already matching approved bytes, verifies branch commits/files, and reuses the existing draft PR rather than creating a duplicate.
4. For `stale` (`409 revision_conflict`), do not merge or bypass the PR. Cause: `main` advanced past the approved source commit. Create a fresh replacement request against the new active manifest/source revision after review; cleanup remains blocked while stale.
5. For non-retryable `blob_sha_conflict` or `publication_conflict`, stop and inspect the branch. Cause: changed remote blob, foreign commit/file, or conflicting existing content. Recover deliberately (close/delete the isolated branch through owner-approved review if needed), then create a fresh approved replacement. Retrying the same record is rejected without GitHub writes.
6. After the reviewed PR merges and CI/deployment succeeds, call `POST /admin/gallery/replacements/{request_id}/verify-publication` (alias `POST /admin/gallery/publications/{request_id}/verify`) as administrator/developer with `pr_merged: true`, `deployment_verified: true`, `ci_status: "passed"` (or `"success"`), and the exact recorded `commit_sha`. Missing/wrong commit, failed CI, or incomplete deployment returns `409`. `{"pr_merged": true}` only records `pr_merged` without activation. Successful activation returns `activated: true`, the new version, and `rollback_version`; repeat calls return `already_verified: true`.
7. Cleanup preview/request/approve return `409 cleanup_blocked` for `pr_pending`, `pr_created`, `pr_merged`, `failed`, and `stale`. Only after `deployment_verified` does that publication gate clear (normal 90-day retention and rollback-reference checks still apply).

### Gallery rollback rehearsal (AT29)

The same AT29 test publishes an approved replacement (`v1 -> v2`), attempts an invalid replacement that must fail validation without changing active bytes, then rolls back with `expected_manifest_sha256` to `v1`. It verifies manifest hash, version state, active bytes, rollback pointer (`v2`), last audit action, and audit verification.

## 3. Wrong event lifecycle states or missed refresh

### Detection

- Home/Events page shows an event in the wrong collection (`Scheduled`, `Upcoming`, `Ongoing`, `Previous`).
- Daily refresh workflow failed or was skipped.
- Owner decision `DEC-01` or `DEC-02` changed.

### Recovery

1. Check the event record fields (`date`, `end_date`, `start_time`, `sessions`, `published`, `editorial`, `admin_state`) and `src/data/event_policy.json`.
2. Confirm `Africa/Kampala` timezone and lead-time policy. `DEC-01` is a 3-month Previous Events window; older completed events stay published in the collapsed archive. Do not drop them or change the window without owner approval.
3. Recompute state locally via tests:
   ```bash
   python3 -m pytest -q tests/test_event_lifecycle.py tests/test_programmes_and_sessions.py
   ```
4. Manually trigger `.github/workflows/event-lifecycle-refresh.yml` with `workflow_dispatch` if needed. It checks out the repo, installs dependencies, rebuilds with `SITE_BASE_URL`, and triggers `CLOUDFLARE_DEPLOY_HOOK_URL` when provisioned. Without the hook it logs a skip; the optional GitHub Pages dispatch requires `refs/heads/main`, `ENABLE_PAGES_DAILY_REFRESH=true`, and no Cloudflare hook. Verify `dist/events/index.html` and Home output.
5. If a bad event was published, revert its source change through the owner-approved branch/PR flow and rerun tests and build.
6. Do not silently change *His Touch* 2026 data (`DEC-04`) or remove either Wednesday overlapping programme (`DEC-05`) while resolving state issues.

## 4. Admin authentication or security incident

### Immediate containment

1. Disable or restrict the Cloudflare Access application policy for affected users.
2. Remove/rotate `ADMIN_ROLE_MAP` entries in the server secret store.
3. Rotate `ADMIN_CSRF_SECRET`, `GITHUB_APP_PRIVATE_KEY`, and any likely-exposed Cloudflare/GitHub credentials through their own consoles and secret store.
4. Revoke GitHub App installation tokens and review recent draft PRs/branches under `admin/*`.
5. Preserve audit logs from `ADMIN_AUDIT_PATH` before any retention action.

### Verification

1. Confirm mock auth cannot be enabled in production/preview/staging or Cloudflare environments (`AT20`).
2. Confirm unauthorised, forged-CSRF, stale, or wrong-audience requests return errors before writes (`AT20`).
3. Confirm no secrets or staff allow-lists appear in `dist/`:
   ```bash
   python3 -m pytest -q tests/test_admin_mvp.py tests/test_acceptance_and_regression.py
   ```
4. Rotate any credential that may have appeared in logs, commits, or external messages. Do not paste secrets into issues, PRs, or chat.

## 5. Broken media or recording link

1. For event recordings, check `src/data/event_videos.json` against `scripts/event_videos.py` validation; only published valid YouTube URLs render. Reject duplicate video IDs and unsupported hosts.
2. For songs/media checksums, compare against `docs/media-integrity/sha256-checksums.txt` before restoring or replacing media. Do not regenerate/overwrite approved source media without owner approval.
3. For gallery changes, use the gallery replacement/rollback runbook above; never manually delete active files.
4. Rebuild and run `python3 -m pytest -q`, then verify Events and Sermons pages in generated output.

## 6. Missed daily/scheduled job or deploy hook

1. Check GitHub Actions for `.github/workflows/event-lifecycle-refresh.yml` and the deployment workflow.
2. Trigger `workflow_dispatch` after confirming no overlapping run is active.
3. Confirm the Cloudflare deploy hook secret/environment variable exists in the deployment environment; it is not stored in repository source.
4. Run the local validation/build commands and verify generated sitemap, robots, canonical links, and event output.
5. If repeated failures occur, record the incident and disable the schedule until the root cause is fixed rather than allowing repeated partial deploys.

## 7. Post-incident verification checklist

- [ ] `python3 -m pytest -q` passes all 158 tests.
- [ ] `SITE_BASE_URL=<approved production URL> python3 build.py` passes.
- [ ] `dist/` contains all eight page routes, `404.html`, `robots.txt`, `sitemap.xml`, CSS, JS, and assets.
- [ ] `dist/sitemap.xml` and `dist/robots.txt` use approved base URL; canonical links correct on all eight pages.
- [ ] No secrets, staff emails, private drafts, staging files, or admin routes in `dist/` (`REG05`).
- [ ] Gallery active manifest/bytes match known-good version; audit verified.
- [ ] Event lifecycle and media links render correctly in production smoke check.
- [ ] Owner notified; follow-up actions and owner decisions recorded.


## Correction-plan rollback anchors

Known rollback SHAs: `020605d`, `ddaf21e`, `24808e6`, `a1cfa6c`. Use `git revert <sha>` on `main`; never rewrite history or force-push.

Gallery rollback: retain the verified private backup and known-good manifest until the public build is confirmed healthy. If validation, PR submission, CI, or build verification fails, leave active media on the known-good version, keep cleanup blocked, and restore public files from that backup if needed. Never merge a gallery PR manually to force activation and never claim deployment from local staging alone; record the failure and recovery in the audit log.

Scheduler behavior: `event-lifecycle-refresh.yml` queues overlapping runs (`cancel-in-progress: false`). A late cron run computes against the live `Africa/Kampala` clock and catches up idempotently; repeated runs create no commits and no duplicate events. Deployment steps run only on `refs/heads/main`.

Owner setup:
```text
1. Store CLOUDFLARE_DEPLOY_HOOK_URL as an encrypted repository/environment secret.
2. Set ENABLE_PAGES_DAILY_REFRESH=true only if the GitHub Pages dispatch fallback is wanted.
3. Manually dispatch event-lifecycle-refresh.yml on main.
4. Verify the step summary and the Cloudflare Pages or Pages run it triggers.
```
