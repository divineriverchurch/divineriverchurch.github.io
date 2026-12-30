# Admin MVP (Stage 5)

The admin API is server-side only. Public pages and client-side JavaScript never
hold GitHub App credentials, staff allow-lists, Cloudflare Access policies, or
draft content.

## Deployment boundary

- Put `admin_worker.wsgi:application` behind Cloudflare Access.
- Require Cloudflare Access on every admin route.
- Keep the GitHub App private key in the server secret store.
- Keep staff emails and roles in `ADMIN_ROLE_MAP`; never commit real values.
- Set `ADMIN_ENV=production` in production. Cloudflare Pages previews must also
  leave mock authentication disabled.

## Configuration placeholders

| Variable | Value |
| --- | --- |
| `ADMIN_ENV` | `production` |
| `ADMIN_AUTH_MODE` | `cloudflare` |
| `CF_ACCESS_TEAM_DOMAIN` | `REPLACE_WITH_TEAM.cloudflareaccess.com` |
| `CF_ACCESS_ISSUER` | `https://REPLACE_WITH_TEAM.cloudflareaccess.com` |
| `CF_ACCESS_AUD` | `REPLACE_WITH_ACCESS_APPLICATION_AUDIENCE` |
| `CF_ACCESS_JWKS_URL` | Optional override; defaults to the team certificate URL |
| `ADMIN_ROLE_MAP` | `{"REPLACE_WITH_STAFF_EMAIL":"media_editor"}` |
| `ADMIN_CSRF_SECRET` | `REPLACE_WITH_LONG_RANDOM_SECRET` |
| `ADMIN_ALLOWED_ORIGIN` | `https://REPLACE_WITH_ADMIN_ORIGIN` |
| `ADMIN_GITHUB_REPOSITORY` | `REPLACE_WITH_OWNER/REPOSITORY` |
| `ADMIN_BASE_BRANCH` | `main` is allowed only as a reviewed draft-PR base for approved public updates; direct pushes stay blocked |
| `ADMIN_SOURCE_REVISION` | Server-provided commit SHA |
| `ADMIN_AUDIT_PATH` | `REPLACE_WITH_PRIVATE_AUDIT_LOG_PATH` |
| `ADMIN_DATA_DIR` | Private SQLite/media directory (default `admin_data/`, gitignored) |
| `ADMIN_DB_PATH` | Optional explicit SQLite path |
| `ADMIN_PRIVATE_MEDIA_DIR` | Optional private upload directory |
| `GITHUB_APP_ID` | `REPLACE_WITH_GITHUB_APP_ID` |
| `GITHUB_APP_INSTALLATION_ID` | `REPLACE_WITH_GITHUB_APP_INSTALLATION_ID` |
| `GITHUB_APP_PRIVATE_KEY` | `REPLACE_WITH_PEM_FROM_SECRET_STORE` |

## Start locally

Install the dependencies from the repository root, then start the WSGI
application with mock authentication:

```bash
export ADMIN_ENV=local
export ADMIN_AUTH_MODE=mock
export ADMIN_CSRF_SECRET='replace-with-at-least-16-random-characters'
export ADMIN_ROLE_MAP='{"you@example.test":"administrator"}'
export ADMIN_SOURCE_REVISION=local-dev
export ADMIN_DATA_DIR="$PWD/admin_data"
python3 -c "from wsgiref.simple_server import make_server; from admin_worker.wsgi import application; make_server('127.0.0.1', 8001, application).serve_forever()"
```

Create a local session:

```bash
curl -X POST http://127.0.0.1:8001/admin/session \
  -H 'X-Mock-Email: you@example.test'
```

The development server is for local use only. Drafts and audit records persist in
SQLite under `ADMIN_DATA_DIR`. The staff interface is at `/admin`; draft review
pages are `/admin/drafts/{id}` and `/admin/preview/{id}`. Private media stays in
`ADMIN_DATA_DIR/media` or `ADMIN_GALLERY_BACKUP_ROOT`.

PostgreSQL and Cloudflare D1 are the documented production scaling options; neither
is installed in this repository. See `docs/prototype4/ADMIN_AND_MEDIA_OPERATIONS.md`
for the private/public data-flow boundary.

## Local tests only

`ADMIN_AUTH_MODE=mock` is acceptable only when `ADMIN_ENV=local` and no
Cloudflare environment markers are present. The server rejects mock mode when
`ADMIN_ENV` is `production`, `preview`, or `staging`, or when Cloudflare
markers such as `CF_PAGES` exist.

## Endpoints

| Method | Path | Permission |
| --- | --- | --- |
| `POST` | `/admin/session` | Authenticated role; issues a CSRF token |
| `GET` | `/admin/drafts` | `read_drafts` |
| `POST` | `/admin/drafts` | `submit_draft`; `modify_code` for code changes |
| `POST` | `/admin/preview` | `request_preview` |
| `POST` | `/admin/approve` | `approve_content` |
| `POST` | `/admin/cleanup` | `request_cleanup` |
| `POST` | `/admin/cleanup/{id}/approve` | `approve_cleanup`, independent administrator |
| `POST` | `/admin/reject` | `approve_content`, independent reviewer |
| `GET` | `/admin`, `/admin/drafts/{id}`, `/admin/preview/{id}` | Protected staff HTML |
| `GET` | `/admin/gallery/events/{event_id}` | `read_gallery`, current gallery context |
| `POST` | `/admin/gallery/replacements` | `request_gallery_replacement` |
| `GET` | `/admin/gallery/replacements/{id}/preview` | Private gallery preview and workflow controls |
| `POST` | `/admin/gallery/replacements/{id}/approve` | `approve_gallery_replacement`, independent approver |
| `POST` | `/admin/gallery/replacements/{id}/publish` | `publish_gallery`, prepared reviewed draft PR |
| `POST` | `/admin/gallery/replacements/{id}/verify-publication` | `rollback_gallery`, deployment verification |
| `GET` | `/admin/gallery/publications`, `/admin/gallery/publications/{id}` | `read_gallery`, durable publication state |
| `POST` | `/admin/gallery/rollback` | `rollback_gallery` |

Every mutating request requires `X-CSRF-Token` issued by `/admin/session`.
Actor, role, timestamps, source revision, and approval metadata always come from
verified server context. Client-submitted values for those fields are ignored.

Draft `request_id` idempotency is scoped to the normalized authenticated actor,
server-derived operation (`submit_draft`), and request ID, with a SHA-256 payload
fingerprint. Retrying the same payload returns the existing draft only after the
same ownership and `read_drafts` check as `GET /admin/drafts/{id}`; a different
payload returns `409` with `request_id was already used with a different payload`.
Different actors using the same request ID stay isolated. Legacy SQLite databases
are backed up to `<db>.pre-scoped-idempotency.<timestamp>.bak` before an atomic
migration that backfills the scoped columns and verifies integrity and row counts.


Canonical event, programme, and recording drafts use the protected forms at
`/admin` and are approved into reviewed draft PRs against `main`. Submission,
preview, approval, and rejection accept `expected_revision`; stale writes return
`409` so the reviewer can reload. Legacy non-canonical drafts keep the existing
draft-PR path.
