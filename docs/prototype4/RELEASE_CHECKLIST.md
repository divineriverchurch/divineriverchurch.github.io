# Prototype 4 Release Checklist

This checklist gates promotion of Prototype 4 from `joels-branch` to production. Promotion to `main`, production deployment, and creation of any release tag require explicit project-owner approval.

## Release gates

### G0 - Scope and owner decisions

- [ ] Scope confirmed as Prototype 4 static site with server-side admin Worker and gallery operations.
- [ ] No unapproved 2027 events are published (`DEC-02`).
- [ ] `events_2026.json` / `events_2026.csv` remain test fixtures only; not published.
- [ ] All open owner decisions (`DEC-01` through `DEC-06`) reviewed and recorded below.
- [ ] No secrets, staff email allow-lists, private keys, private backup paths, or real emails in repository or `dist/`.

### G1 - Content and data validation

- [ ] `python3 -m pytest -q` passes all 100 tests.
- [ ] All `AT01-AT30` and `REG01-REG05` rows in `docs/prototype4/ACCEPTANCE_MATRIX.md` show Pass.
- [ ] `events_2026` dry-run remains 145 rows / 145 valid / 0 missing / 0 invalid / 0 collisions.
- [ ] `sermons.json` remains at the approved 56-record baseline with local thumbnails present.
- [ ] *His Touch Worship Experience 2026* poster, 6-image gallery, featured guests, and TikTok link intact.
- [ ] `DEC-04` *His Touch* discrepancy remains flagged, not silently changed.
- [ ] `DEC-05` Wednesday overlap remains present and flagged.
- [ ] `DEC-06` missing optional fields remain omitted cleanly.

### G2 - Build and deployment metadata

- [ ] Confirm the approved production base URL with the owner. The current deployment workflow sets `SITE_BASE_URL=https://divineriverchurch.github.io`; if the custom domain `https://divineriverchurch.org` is authoritative, align the workflow/environment before release.
- [ ] Production build passes:
  ```bash
  SITE_BASE_URL=<approved production URL> python3 build.py
  ```
- [ ] Local development build passes and the warning shows the actual URL:
  ```bash
  SITE_BASE_URL=http://localhost:8001 python3 build.py
  ```
- [ ] `dist/` contains all eight routes: Home, About, Ministries, Sermons, Programmes, Events, Give, Contact.
- [ ] `dist/404.html`, `dist/robots.txt`, `dist/sitemap.xml`, `dist/_headers`, CSS, JS, and assets exist.
- [ ] `dist/sitemap.xml` uses approved base URL for all eight routes.
- [ ] `dist/robots.txt` contains `Sitemap: <approved base URL>/sitemap.xml`.
- [ ] Canonical links on all eight pages use approved base URL; 404 has no canonical.
- [ ] All eight pages use `?v=<hash>` CSS/JS asset URLs from `asset_url`.
- [ ] `dist/_headers` contains nosniff, strict-origin-when-cross-origin, `DENY`, HTML revalidation, and the conservative `/assets/*` cache policy. GitHub Pages ignores it; Cloudflare Pages can use it after cutover.
- [ ] `node --check src/assets/js/main.js` passes.
- [ ] `git diff --check` passes (the pre-existing `README.md` trailing blank line is an owner decision, not staged).

### G3 - Visual, navigation, and accessibility verification

- [ ] Floating glassmorphism pill navbar present on all eight generated pages.
- [ ] 3-mode `System` / `Light` / `Dark` theme switcher present and initialization script works; no theme flash regression.
- [ ] Mobile nav toggle and `aria-controls="primary-navigation"` present; keyboard/escape behavior preserved.
- [ ] Previous Events carousel and collapsible event cards retain accessible controls.
- [ ] Events page collections and empty states render honestly.
- [ ] Sermons page renders from the 56-record baseline.
- [ ] Manual mobile-width visual smoke check completed for each page.

### G4 - Admin, security, and privacy

- [ ] Admin Worker is behind Cloudflare Access on every admin route (`DEC-03`).
- [ ] `ADMIN_ENV=production`, `ADMIN_AUTH_MODE=cloudflare`; mock auth requires an explicit `ADMIN_ENV=local|test` and is rejected when unset, in production/preview/staging, or with Cloudflare markers.
- [ ] `ADMIN_ROLE_MAP` contains only approved staff in server secrets; no real emails in repo.
- [ ] `ADMIN_CSRF_SECRET`, `GITHUB_APP_PRIVATE_KEY`, and Cloudflare credentials are in secret storage with rotation owner assigned.
- [ ] GitHub App permissions limited to required repository/draft PR operations. `github_app.py` rejects `main`/`master` as `base_branch`, so an integration branch such as `joels-branch` is required unless the owner explicitly approves a draft-PR-only `main` base.
- [ ] Draft/approval flow requires independent approver; self-approval rejected.
- [ ] Audit log path private and writable; audit verification passes in tests.
- [ ] Full `dist/` scan finds no secrets, private drafts, staff allow-lists, staging fixtures, or admin routes.

### G5 - Gallery and media operations

- [ ] Private gallery backup storage configured and verified (`DEC-03`).
- [ ] Gallery replacement preserves active poster unless explicitly approved; backup hash verified before preview.
- [ ] Invalid/corrupted image and backup cases fail closed without changing active manifest.
- [ ] Gallery rollback procedure and AT29 rehearsal verified.
- [ ] Cleanup gate enforces >=90 days and independent administrator approval; destructive cleanup disabled if private backups are not configured.
- [ ] Media checksum manifest reviewed (`docs/media-integrity/sha256-checksums.txt`).
- [ ] Event recording links validated; no playlist claims; missing recordings degrade cleanly.
- [ ] Manual `gallery-backup-verify.yml` run recorded; report artifact reviewed.
- [ ] Manual `gallery-cleanup-plan.yml` dry run recorded with an approval ticket; no deletion performed.

### G6 - Handover documentation

- [ ] `docs/prototype4/ACCEPTANCE_MATRIX.md` complete.
- [ ] `docs/prototype4/DATA_SCHEMA_AND_MIGRATION.md` complete.
- [ ] `docs/prototype4/ADMIN_AND_MEDIA_OPERATIONS.md` complete.
- [ ] `docs/prototype4/ROLLBACK_AND_RUNBOOKS.md` complete.
- [ ] `docs/prototype4/RELEASE_CHECKLIST.md` complete.
- [ ] Operations owner can locate runbooks for static build rollback, gallery rollback, admin access revocation, and missed daily refresh.
- [ ] On-call/owner contacts recorded outside repository secrets where appropriate.

### G7 - Owner approval and release action

- [ ] Project owner reviews staged branch diff and all owner decisions.
- [ ] Project owner explicitly approves merge/deployment to `main` (no production tag without approval).
- [ ] Production deployment verified by smoke check: all eight pages, 404, robots, sitemap, canonical links, CSS/JS/images, Events, Sermons, and Give.
- [ ] Post-release monitoring/backup owner named.
- [ ] Release commit SHA and deployment timestamp recorded.

## Before merging `joels-branch` -> `main`

`main` is still at `6213eae` (Prototype 3). Prototype 4 lives only on `joels-branch`. Merge and tag only after owner approval.

Completed WP commits on `joels-branch`: `7a207e4`, `005bea0`, `3a0212c`, `1c471b7`, `263785d`, `6883c90`, plus the WP7 commit.

Still required:

1. `DEC-02`: approved 2027 planner. Until then `events_2026.json` / `.csv` stay fixtures and no 2027 events are published.
2. `DEC-03`: Cloudflare Access app/team domain/audience/issuer, staff allow-list and role map, GitHub App ID/installation/private key, private R2 or local backup storage, private audit log path, CSRF secret, deploy hook, and the hosting cutover decision.
3. `DEC-04`: owner confirmation of the *His Touch 2026* date/time. Current data stays unchanged.
4. `DEC-05`: owner sign-off on the `00:00` cutoff (hides four hours before `04:00`) versus changing the configuration to `04:00`.
5. `github_app.py` PR target choice: keep the non-`main` integration branch (`joels-branch`) or explicitly approve a draft-PR-only `main` base.
6. Owner approval to merge `joels-branch` -> `main` and create the `prototype-4` tag. No tag exists yet.

## Open owner decisions (DEC-01 to DEC-06)

| ID | Decision / status | Owner action required before production |
| --- | --- | --- |
| `DEC-01` | Resolved for Prototype 4: 3-month Previous Events window with collapsed archive for older events (`archive_look_back_months: 3`) | Confirm the 3-month default remains approved |
| `DEC-02` | Official 2027 calendar not yet supplied | Provide approved 2027 calendar and editorial decisions; no unapproved 2027 events may be published |
| `DEC-03` | Cloudflare Access staff emails, GitHub App permissions, private backup storage not yet configured | Configure and verify Access/Audience/role map, GitHub App, private backup storage, and secret rotation ownership |
| `DEC-04` | *His Touch 2026* date/time discrepancy | Owner confirms authoritative date/time; do not silently alter current event data |
| `DEC-05` | Wednesday 8-9 PM overlap between Mid-Week Services and Overnight Prayers; day-of timer uses `00:00` to next `00:00` | Confirm keeping both programmes and whether the cutoff stays `00:00` or becomes `04:00` |
| `DEC-06` | Resolved for Prototype 4: blank optional fields omitted cleanly; Home uses `home.events.empty_message` | Confirm omit-cleanly default remains approved |

## Required release commands

Run from repository root on `joels-branch`:

```bash
git status --short --branch
python3 -m pytest -q
SITE_BASE_URL=https://divineriverchurch.org python3 build.py
SITE_BASE_URL=http://localhost:8001 python3 build.py
node --check src/assets/js/main.js
git diff --check
```

Do not commit or push until the owner confirms the branch and staging scope. WP7 commit message:

```text
Prototype 4 [WP7]: Fix dev URL warning, add Pages headers, and sync release docs
```

Push only to the approved branch with:

```bash
git push origin joels-branch
```

## Release sign-off

| Role | Name | Date | Decision / notes |
| --- | --- | --- | --- |
| Project owner |  |  |  |
| Content approver |  |  |  |
| Technical maintainer |  |  |  |
| Media/operations owner |  |  |  |


## Correction plan completion (developer tasks 1-7)

Developer tasks 1-7 are complete in code and tests: `100 passed, 0 skipped` on 2026-12-23. Commits: `ddaf21e`, `337be81`, `24808e6`, `a22b595`, `a1cfa6c`, Task 3 commit, Task 7 commit.

Keep these owner responsibilities unchecked:

```text
[ ] DEC-02 approved 2027 planner
[ ] DEC-03 Cloudflare Access identities, staff role map, GitHub App,
    durable production store, private backup storage, CSRF secret,
    deploy hook, and Cloudflare cutover decision
[ ] DEC-04 His Touch 2026 date/time confirmation
[ ] DEC-05 overnight prayer cutoff: 00:00 or 04:00
[ ] DEC-06 confirmation
[ ] Manual desktop and phone screenshots
[ ] First live scheduled event-lifecycle-refresh run on the new commit
[ ] Owner creation of the prototype-4 tag
```
