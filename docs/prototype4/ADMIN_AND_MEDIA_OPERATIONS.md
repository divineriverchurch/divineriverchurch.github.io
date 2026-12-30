# Prototype 4 Admin and Media Operations Guide

The admin service (`admin_worker`) is server-side only. Public pages and client JavaScript must never contain GitHub App credentials, staff allow-lists, Cloudflare Access configuration, audit logs, private gallery backups, or draft content.

## Roles and permissions

Defined in `admin_worker/rbac.py`:

| Capability | Media Editor | Content Approver | Administrator | Developer | Automation |
| --- | --- | --- | --- | --- | --- |
| Read drafts/gallery | Yes | Yes | Yes | Yes | Yes |
| Submit draft | Yes | No | Yes | Yes | Yes |
| Request preview | Yes | Yes | Yes | Yes | No |
| Approve content | No | Yes | Yes | No | No |
| Modify code/template/script drafts | No | No | Yes | Yes | No |
| Request gallery replacement | Yes | No | Yes | Yes | Yes |
| Approve gallery replacement | No | Yes | Yes | No | No |
| Publish gallery replacement | Yes | No | Yes | Yes | No |
| Roll back gallery | No | No | Yes | Yes | No |
| Request/approve gallery cleanup | No | No | Yes | No | No |

Additional enforced rules:

- Approval requires a named independent approver; self-approval is rejected.
- Cleanup request and cleanup approval require an independent administrator.
- Actor, role, timestamps, source revision, and approval metadata come from verified server context; client-supplied values are ignored.
- Every mutating request requires `X-CSRF-Token` issued by `POST /admin/session`; origin checks apply when `ADMIN_ALLOWED_ORIGIN` is configured.
- Mock authentication requires an explicit `ADMIN_ENV=local` or `test`. Unset `ADMIN_ENV`, production/preview/staging values (including `ENV`/`APP_ENV`), and Cloudflare environment markers all reject mock auth.

## Deployment boundary and configuration

Put `admin_worker.wsgi:application` behind Cloudflare Access and require Access on every admin route. Keep secrets in the server secret store. Do not commit real staff email addresses or role maps.

### Configuration placeholders

| Variable | Placeholder / rule |
| --- | --- |
| `ADMIN_ENV` | `production` in production; `local` or `test` is required explicitly for mock auth |
| `ADMIN_AUTH_MODE` | `cloudflare` in production; `mock` only with explicit local/test `ADMIN_ENV` |
| `CF_ACCESS_TEAM_DOMAIN` | `REPLACE_WITH_TEAM.cloudflareaccess.com` |
| `CF_ACCESS_ISSUER` | `https://REPLACE_WITH_TEAM.cloudflareaccess.com` |
| `CF_ACCESS_AUD` | `REPLACE_WITH_ACCESS_APPLICATION_AUDIENCE` |
| `CF_ACCESS_JWKS_URL` | Optional override; defaults to the team certificate URL |
| `ADMIN_ROLE_MAP` | JSON object mapping staff emails to roles; real values only in server secrets |
| `ADMIN_CSRF_SECRET` | Long random secret, minimum 16 characters |
| `ADMIN_ALLOWED_ORIGIN` | `https://REPLACE_WITH_ADMIN_ORIGIN` |
| `ADMIN_GITHUB_REPOSITORY` | `REPLACE_WITH_OWNER/REPOSITORY` |
| `ADMIN_BASE_BRANCH` | Default reviewed PR target for general drafts. Gallery publication always uses fixed reviewed draft-PR `base=main` and opaque non-`main` head, independent of this setting; direct pushes and `head=main` are rejected |
| `ADMIN_SOURCE_REVISION` | Server-provided commit SHA (fallback `GITHUB_SHA` / `CF_PAGES_COMMIT_SHA`) |
| `ADMIN_AUDIT_PATH` | `REPLACE_WITH_PRIVATE_AUDIT_LOG_PATH` |
| `ADMIN_DATA_DIR` | Private SQLite and media directory, default `admin_data/` (gitignored) |
| `ADMIN_DB_PATH` | Optional explicit SQLite file path |
| `ADMIN_PRIVATE_MEDIA_DIR` | Optional private upload directory inside the data dir |
| `ADMIN_GALLERY_BACKUP_ROOT` | `REPLACE_WITH_PRIVATE_GALLERY_BACKUP_ROOT` (alias `ADMIN_GALLERY_STORAGE_ROOT`) |
| `ADMIN_GALLERY_CLEANUP_DAYS` | `90` or greater; defaults to `90` and is clamped to minimum `90` |
| `ADMIN_GALLERY_MAX_FILE_BYTES` | `10485760` default |
| `ADMIN_GALLERY_MAX_TOTAL_BYTES` | `52428800` default |
| `ADMIN_GALLERY_MAX_DIMENSION` | `12000` default |
| `GITHUB_APP_ID` | `REPLACE_WITH_GITHUB_APP_ID` |
| `GITHUB_APP_INSTALLATION_ID` | `REPLACE_WITH_GITHUB_APP_INSTALLATION_ID` |
| `GITHUB_APP_PRIVATE_KEY` | PEM from secret store; never commit |

`DEC-03` remains open until the Cloudflare Access team/application, staff email allow-list, GitHub App permissions, private gallery backup storage, private audit-log path, CSRF secret, and deploy hook are actually configured and verified. `admin_worker/.env.example` lists placeholders only.

## Prototype 4 work-package operations

- **Importer (WP1):** `scripts/import_annual_planner.py --publish` now requires `--approval-ref`, `--confirm-approved`, and an explicit `--output`. Blank refs, fixture bypass labels (`test`, `fixture`, `2026`), fixture-to-production writes, collisions, and unverified rows are rejected. `.github/workflows/annual-planner-dry-run.yml` is manual dry-run only.
- **Event lifecycle (WP2):** `DEC-01` keeps every completed event published. The Previous Events carousel shows the last three calendar months; older events sit in the collapsed year-grouped archive. `event-lifecycle-refresh.yml` rebuilds daily at 00:00 UTC (03:00 EAT) and uses `CLOUDFLARE_DEPLOY_HOOK_URL` when provisioned, otherwise logs a skip. Optional GitHub Pages dispatch requires `refs/heads/main`, `ENABLE_PAGES_DAILY_REFRESH=true`, and no Cloudflare hook.
- **Overnight timer (WP3):** the two overnight prayers are visible from `00:00` EAT on the occurrence day until `00:00` the next day, evaluated again at midnight in an open tab. This intentionally hides the card four hours before the `20:00-04:00` session ends; set `visible_until_next_day` to `04:00` to cover the full session. Exception dates suppress visibility. `DEC-05` overlap detection is unchanged.
- **Events display (WP4):** blank optional event fields are omitted (`DEC-06`); Home uses `home.events.empty_message` before the lifecycle fallback.
- **Admin/CI (WP5):** mock auth requires explicit `ADMIN_ENV=local|test`; committed draft payloads, PR titles, and PR bodies redact email addresses; actor identity stays in the private audit log. `.github/workflows/ci.yml` is read-only.
- **Gallery workflows (WP6):** `gallery-backup-verify.yml` is a manual read-only manifest/hash check; `gallery-cleanup-plan.yml` is a manual 90-day dry-run plan. Neither deletes data or commits.

### Manual gallery workflows

```bash
gh workflow run gallery-backup-verify.yml -f manifest_path=<optional-non-secret-path>
gh workflow run gallery-cleanup-plan.yml -f approval_ticket=<tracking-label>
```

Both skip private storage when `DEC-03` is not provisioned and upload report artifacts. Real cleanup still requires the admin app, verified backups, and an independent second administrator approval.

## Content draft and approval operations

1. Editor/administrator/developer/automation submits a draft via `POST /admin/drafts`.
2. Approver/administrator requests preview via `POST /admin/preview` and reviews the proposed change.
3. Approver/administrator approves via `POST /admin/approve`; self-approval is rejected and approval metadata is server-derived.
4. Approved content is sent through the GitHub App adapter as a reviewed draft pull request. `main` is allowed only as `base` for independently approved public updates; `head` is the opaque `approved-update/<request_id>` branch, `draft=True`, and auto-merge is never used. Direct commits or pushes to `main`/`master`, and `head=main`, are rejected.
5. Review the draft PR, allow CI/tests to pass, then merge through the normal owner-approved workflow.
6. Code, template, or script drafts require `modify_code` permission (administrator or developer) even if submitted by another role.

### Scoped draft idempotency

- `POST /admin/drafts` accepts an optional client `request_id`, scoped by server-derived `(actor_identity, operation, request_id)`. `actor_identity` comes only from the normalized authenticated identity; `operation` is server-derived (`submit_draft`), and client-supplied `created_by`, `actor_identity`, `operation`, and other protected metadata are ignored.
- The stored payload fingerprint is SHA-256 over normalized `event_id`, `title`, `change_type`, `details`, `video_links`, and `media_requests`; server timestamps are excluded.
- Same actor, scope, and payload returns `200` with `idempotent: true` and the existing draft only after the same `read_drafts` permission and ownership checks as `GET /admin/drafts/{id}`. A different payload for an existing scoped key returns `409` with `request_id was already used with a different payload`.
- Different actors using the same `request_id` create separate drafts and cannot read each other's draft ID, private fields, preview, or payload.
- SQLite enforces one scoped unique index on `(actor_identity, operation, request_id)` and uses `BEGIN IMMEDIATE` plus busy timeout/`IntegrityError` handling for concurrent retries.
- Before migrating a legacy global-`idempotency_key` database, the store verifies an online backup at `<db>.pre-scoped-idempotency.<timestamp>.bak` without overwriting existing backups, then atomically rebuilds the drafts table and backfills actor identity from the stored creator, operation metadata/default `submit_draft`, request ID from the old key, and the payload hash. Integrity, unique index, row counts, and audit chain are verified; reopening an already migrated database does not rebuild or create another backup.

Audit entries record actor, role, source revision, timestamp, action, and target. Never hand-edit audit logs.

## Gallery replacement and publishing

Endpoints under `/admin/gallery/...`:

| Method | Path | Permission |
| --- | --- | --- |
| `GET` | `/admin/gallery/events/{event_id}` | Read gallery manifest/state |
| `POST` | `/admin/gallery/replacements` | Request replacement; requires active `expected_manifest_sha256` and source revision |
| `POST` | `/admin/gallery/replacements/{id}/approve` | Independent approval by content approver or administrator |
| `POST` | `/admin/gallery/replacements/{id}/publish` | Create/resume reviewed PR, then stage publication; legacy no-GitHub path publishes locally |
| `GET` | `/admin/gallery/publications/{request_id}` | Read durable publication status, PR metadata, hashes, and sanitized failure metadata |
| `POST` | `/admin/gallery/replacements/{request_id}/verify-publication` | Validate merged PR, CI, deployment, and commit, then activate pending version; alias `/admin/gallery/publications/{request_id}/verify` |
| `POST` | `/admin/gallery/rollback` | Administrator or developer rollback to previous/pinned version |
| `POST` | `/admin/gallery/cleanup/preview` | Administrator preview |
| `POST` | `/admin/gallery/cleanup/requests` | Administrator cleanup request |
| `POST` | `/admin/gallery/cleanup/requests/{id}/approve` | Independent administrator cleanup approval |

Replacement procedure:

1. Confirm the active manifest hash and checked-out Git revision.
2. Upload approved images. Requests are rejected if:
   - file type does not match image signature;
   - dimensions exceed limits, or file size/total size exceeds limits;
   - path traversal or duplicate paths are present;
   - image count does not match `expected_image_count`;
   - poster handling violates the preserve-poster rule.
3. Service writes a verified private backup of the active version and manifest before creating a preview request. Corrupted or unreadable backups fail closed and leave the active manifest unchanged (`AT23`, `AT24`).
4. A different approver approves the preview (`AT25`).
5. Editor/administrator/developer publishes. With GitHub App configured, the adapter resolves `main`, rejects drifted source commits, validates any resumed branch, writes allow-listed files sequentially with exact Contents API blob SHAs, and creates/locates one draft PR (`base=main`, `head=approved-update/<opaque>`, `draft=True`). The local version is then staged as pending; active media stays on the previous version and `public_site_updated` is false. Without GitHub App configuration, the legacy path keeps immediate local publish for isolated fixtures and records `pr_not_configured`/`public_update_not_prepared`.
6. Inspect durable state with `GET /admin/gallery/publications/{request_id}`. `publication_status` progresses through `staged`, `approved`, `pr_pending`, `pr_created`, `pr_merged`, `deployment_verified` (or `failed`/`stale`). Retry only when `retryable` is true; retries resume the same branch/PR and reuse already-desired files. Non-retryable `blob_sha_conflict`, `publication_conflict`, and `stale_source` require operator recovery before creating a fresh approved request.
7. After the PR merges and the site build/deploy completes, an administrator or developer calls `verify-publication` with `pr_merged: true`, `deployment_verified: true`, `ci_status: "passed"` (or `"success"`), and the exact recorded `commit_sha`. Verification requires the expected pending manifest and atomically activates the new version with the prior version as rollback. `{"pr_merged": true}` alone records `pr_merged` without activation. Repeating verification after activation is idempotent (`already_verified: true`).
8. If anything is wrong, administrator/developer calls rollback with `expected_manifest_sha256` (and optional `target_version`). Rollback verifies the target manifest hash and reads all version files before switching state (`AT25`, `AT29`).

Publication failure and recovery:

- A GitHub/PR/network error saves `failed` with `error_code`, `failed_step`, sanitized `last_error`, and `retryable`; active media and cleanup eligibility remain unchanged.
- A moved `main` commit returns `409 revision_conflict`, records `stale`, and creates no branch, write, or PR.
- A resumed branch that contains foreign commits or non-allow-listed files fails closed with `publication_conflict`. A blob `sha` conflict (`409`/`422`) fails closed with non-retryable `blob_sha_conflict`.
- Staff emails, tokens, private backup paths, and raw audit details never enter PR payloads. All publication writes are isolated from the real `events.json` and media assets in tests.

Gallery cleanup gate:

- Minimum retention is 90 days from backup creation; earlier cleanup is rejected even for administrators (`AT26`).
- Cleanup requires a request and an independent second administrator approval (`AT27`).
- Destructive cleanup is disabled when private backup storage is not configured.
- Cleanup is blocked if backup files are still referenced by the active version or pending rollback version.
- Cleanup preview/request/approve return `409 cleanup_blocked` while the latest publication is `pr_pending`, `pr_created`, `pr_merged`, `failed`, or `stale`; after verified activation the publication gate clears (subject to normal retention/reference checks).
- Stale revisions and concurrent publishes are serialized (`AT28`).

### Local admin start

```bash
export ADMIN_ENV=local
export ADMIN_AUTH_MODE=mock
export ADMIN_CSRF_SECRET='replace-with-at-least-16-random-characters'
export ADMIN_ROLE_MAP='{"you@example.test":"administrator"}'
export ADMIN_SOURCE_REVISION=local-dev
python3 -c "from wsgiref.simple_server import make_server; from admin_worker.wsgi import application; make_server('127.0.0.1', 8001, application).serve_forever()"
```

For gallery operations also set `ADMIN_GALLERY_BACKUP_ROOT` to a private local directory. Local mock sessions use `POST /admin/session` with `X-Mock-Email: you@example.test`.

## Private vs public data flow

```text
Private plane
  Cloudflare Access JWT -> admin_worker (JWT + RBAC + CSRF)
      -> SQLite drafts/approvals/cleanup (ADMIN_DATA_DIR)
      -> private upload media (ADMIN_DATA_DIR/media or ADMIN_GALLERY_BACKUP_ROOT)
      -> append-only hash-chained audit log (ADMIN_AUDIT_PATH)

Reviewed PR handoff
  independent approval of exact revision
      -> opaque request ID + allow-listed public fields/files only
      -> draft PR (base=main allowed, head=approved-update/<opaque>, draft=True)

Public plane
  GitHub repository -> CI -> Pages static build dist/
```

Private draft bodies, approval notes, staff emails, private paths, tokens, and raw audit entries never enter the PR payload or `dist/`. See `docs/admin-mvp.md` for local setup.

## Staff access revocation procedure

Use this runbook when a staff member changes role, leaves the team, or a credential is suspected compromised:

1. Remove or disable the person in the Cloudflare Access application policy.
2. Remove or update their entry in the server-side `ADMIN_ROLE_MAP`; do not place real emails in repository files.
3. Rotate `ADMIN_CSRF_SECRET` if session/CSRF exposure is possible.
4. Rotate Cloudflare Access application secrets/audience only through the Cloudflare dashboard or secret store.
5. For GitHub App compromise, revoke the installation token/private key, rotate `GITHUB_APP_PRIVATE_KEY`, update `GITHUB_APP_ID` / `GITHUB_APP_INSTALLATION_ID` if needed, and review GitHub App audit events and branches under `admin/*`.
6. Review `ADMIN_AUDIT_PATH` entries for actions by the revoked actor; preserve a copy before any retention cleanup.
7. Confirm unauthenticated and revoked-email requests receive 401/403 with no side effects (`AT20`).
8. If private gallery backups are stored externally, rotate access credentials and verify backup hashes before continuing operations.
9. Run `python3 -m pytest -q` (current suite: 162 tests) and confirm no secrets or staff allow-lists exist in `dist/` (`REG05`).

## Operational guardrails

- Never commit real staff emails, access tokens, private keys, audit logs, or private backup paths.
- Never publish draft content directly to `main`; use draft PR review and owner approval.
- Never delete gallery backups before the 90-day gate and independent approval.
- Keep `dist/` generated by `build.py`; never hand-edit output.
- Keep `events_2026` staging fixtures separate from public `events.json`.


## Final correction-plan operations

- Private runtime data lives in `ADMIN_DATA_DIR` (SQLite plus media), never in `src/` or `dist/`. `build.py` rejects private admin artifacts in source or output.
- Staff HTML: `/admin`, `/admin/drafts/{id}`, `/admin/preview/{id}`. Gallery preview: `/admin/gallery/replacements/{id}/preview`, protected with JWT, RBAC, and `Cache-Control: no-store, private`.
- Approved gallery handoff: independent approval of the exact manifest hash and source commit, then a draft PR with fixed `base=main`, `head=approved-update/<opaque>`, `draft=True` (independent of `ADMIN_BASE_BRANCH`). Files are written through checked Contents API `PUT`s with exact blob SHAs; PR metadata, durable publication status, and file hashes are stored in SQLite. Pending local staging is not a public update until `verify-publication` confirms merge, CI, deployment, and the recorded commit.
- Rollback keeps the verified backup until the public build is confirmed healthy. The 90-day cleanup path still requires a second administrator, reference checks, and complete backup verification.
- Scheduler `event-lifecycle-refresh.yml` runs daily at `00:00 UTC` / `03:00 EAT`, queues instead of cancelling, and deploys only from `refs/heads/main`. `CLOUDFLARE_DEPLOY_HOOK_URL` comes from encrypted secrets and is never printed. `scripts/trigger_deploy_hook.py` reports acceptance with an explicit build-completion disclaimer.
- Manual workflows `gallery-backup-verify.yml` and `gallery-cleanup-plan.yml` remain read-only / dry-run only.
- Draft idempotency keys are actor/operation scoped with a payload hash; legacy global keys migrate only after a verified online backup, and retries recheck ownership/RBAC before returning private draft data.

## Correction 4 - Connected staff dashboard, canonical reviewed updates, and gallery workflow

- `/admin` renders canonical event/programme/recording forms plus gallery upload, Refresh event details, direct draft links/status/revision after save, and publication status. Stale writes send `expected_revision` and surface `409` reload guidance.
- Canonical drafts (`target_type` = `event`, `programme`, or `recording`) are approveable into reviewed draft PRs against `main` through `admin_worker/canonical_updates.py` + `admin_worker/github_app.py`. Event edits update `src/data/events.json`, programme edits update `src/data/programmes.json` (including recurrence times), and recording edits add/update `src/data/event_videos.json` only for existing canonical events. No protected canonical data is changed by tests.
- Canonical PRs use only redacted public payload fields, checked Contents API `PUT`s with exact blob SHAs, allow-listed target paths, and reuse an existing matching draft PR on retry. Legacy non-canonical draft PR behavior remains unchanged.
- `/admin/drafts/{id}` supports field-level preview, raw-details fallback, revision-checked Submit for review / Approve / Return for changes, PR-failed banner, and independent approval (self-approval unavailable and forbidden).
- Gallery flow: `/admin/gallery/replacements/{id}/preview` shows staged images and honest status, independent approval only for another eligible approver, Prepare draft PR, deployment verification using the auto-loaded tracked commit (no typed hashes), and rollback. `PR failed`, `stale`, and `pr_merged` never claim the site is live.
- Focused tests: `tests/test_admin_mvp.py::test_Correction4_*` and `tests/test_task3_public_gallery.py::test_Correction4_*`; all use isolated `tmp_path` fixtures and fake GitHub transports.
