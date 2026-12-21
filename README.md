# Divine River Church Website

Divine River Church public website, generated as a static site from JSON content
and Jinja2 templates. A server-side admin MVP is included for draft review,
approval, audit logging, and GitHub App draft pull requests.

## Version

Version 1 - Public Website with Stage 5 Admin MVP

## Architecture

The public website is generated as a static site using:

- Python
- Jinja2
- HTML
- CSS
- Minimal JavaScript
- JSON structured content

The generated website is stored in `dist/`.

The admin MVP is a separate server-side WSGI application in `admin_worker/`. It
uses Cloudflare Access for authentication, role-based access control, CSRF
protection, an append-only audit log, and a GitHub App for draft pull requests.

## Production

Source control: Git/GitHub

Public hosting: Cloudflare Pages

Admin hosting: WSGI application behind Cloudflare Access

Media: YouTube and YouTube Live

Maps: Google Maps

Communication: WhatsApp, telephone, email and approved social-media platforms.

## Requirements

- Python 3.11 or newer (Python 3.12 is tested)
- Git
- Node.js only when checking JavaScript changes
- Cloudflare Access and GitHub App credentials only for a deployed admin service

## Start the public site locally

1. Create and activate a virtual environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
```

2. Install the Python dependencies:

```bash
python3 -m pip install --upgrade pip
python3 -m pip install -r requirements.txt
```

3. Build the static site:

```bash
SITE_BASE_URL=http://localhost:8000 python3 build.py
```

`SITE_BASE_URL` sets the base URL used in generated metadata. The build also
prints warnings when optional church contact details are not configured.

4. Serve the generated site:

```bash
python3 -m http.server 8000 --directory dist
```

5. Open `http://localhost:8000` in a browser.

## Run the tests

The test suite requires pytest in addition to the build dependencies:

```bash
python3 -m pip install pytest
python3 -m pytest -q
```

## Start the admin API locally with mock authentication

Mock authentication is for local development only. Never enable it in
production, staging, or a Cloudflare preview environment.

```bash
export ADMIN_ENV=local
export ADMIN_AUTH_MODE=mock
export ADMIN_CSRF_SECRET='replace-with-at-least-16-random-characters'
export ADMIN_ROLE_MAP='{"you@example.test":"administrator"}'
export ADMIN_SOURCE_REVISION=local-dev
python3 -c "from wsgiref.simple_server import make_server; from admin_worker.wsgi import application; make_server('127.0.0.1', 8001, application).serve_forever()"
```

Create an admin session:

```bash
curl -X POST http://127.0.0.1:8001/admin/session \
  -H 'X-Mock-Email: you@example.test'
```

Draft submission also needs GitHub App credentials. See
`docs/admin-mvp.md` for the complete environment-variable list and production
deployment notes.

## Version 1 Scope

Pages:

- Home
- About
- Ministries
- Sermons
- Programmes
- Events
- Give
- Contact

The public website does not contain:

- a database
- member accounts
- internal payment processing
- a full church administration system

The Stage 5 admin MVP is intentionally limited to draft submission, preview
requests, content approval, cleanup requests, audit logging, and draft pull
requests.
