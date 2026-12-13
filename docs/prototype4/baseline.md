# Prototype 4 — Baseline (WP0)

**Branch:** `feature/prototype-4-baseline`
**Base commit:** `6213eae` (HEAD, `main`, `prototype-3`)
**Python:** 3.12.3
**Jinja2:** 3.1.6

## 1. Build Environment

- Virtual environment: `.venv/` (created for Prototype 4 isolation)
- `requirements.txt`: `Jinja2==3.1.6`, `MarkupSafe==3.0.3`
- Build command: `SITE_BASE_URL=http://localhost:8000 python build.py`
- Build result: **BUILD PASSED** with 3 warnings (no email, no address, dev URL)

## 2. Data Files (current `src/data/`)

| File | Records | Notes |
|---|---|---|
| `events.json` | 1 event | `His Touch Worship Experience 2026` (`his-touch-worship-experience-2026`) |
| `programmes.json` | 4 programmes | Weekly Wednesday, Monthly Fellowship, Choir Practice, Cleaning |
| `sermons.json` | N sermons | YouTube-synced, canonical source |
| `home.json` | 1 home config | Hero, vision, services, sermons, livestream, events, giving, visit, social |
| `about.json` | 1 about config | Vision, mission, history, statement of faith, teams, values, leadership |
| `ministries.json` | N ministries | Published only |
| `give.json` | 1 giving config | Methods, bank accounts, safety |
| `site.json` | 1 site config | Name, description, logo, contact, service_times, location, social_links, livestream |
| `testimonials.json` | N testimonials | |

## 3. `build.py` — Current Validator Constraints

### Core validation functions

- `load_json(filename)` — loads and validates JSON exists, is dict-topped
- `load_all_data()` — loads all JSON data files
- `require_list(data, key, filename)` — asserts key exists and is a list
- `require_object(data, key, filename)` — asserts key exists and is a dict
- `published_only(records)` — filters records where `published is True`; missing field defaults to unpublished
- `check_duplicate_ids(records, collection_name)` — fails on duplicate or null/empty `id`
- `require_string(record, field, description)` — asserts non-empty string field

### Date helpers

- `format_sermon_display_date(value, description)` — converts `YYYY-MM-DD` → `4 October 2026`
- `SERMON_MONTH_NAMES` tuple for month lookup

### Section validations

- `validate_site_data(site_data)` — name, description, logo, contact (phone/email/address), service_times (unique IDs), social_links, livestream
- `validate_give_data(give_data)` — giving methods, bank accounts, IDs, names, types, merchant_codes, USSD codes, instructions, transfer routes, navigation, safety, enquiry_contact
- `validate_home_data(home_data)` — required sections (`hero`, `vision_mission`, `services`, `sermons`, `livestream`, `events`, `giving`, `visit`, `social`); all must be dict with `published` true/false; hero/sermons/events/giving/visit actions must have `label` if present
- `validate_about_data(about_data)` — vision (title, text, scriptures), mission (title, text, scriptures), history (title, text), statement_of_faith (eyebrow, title, text), teams_section (eyebrow, title), values (list), leadership (unique IDs, name, description), teams (unique IDs, name, description), branches (list)
- `validate_ministries(data)` — ministries list, duplicate IDs, name, summary, details, optional scriptures
- `validate_programmes(data)` — programmes list, duplicate IDs, `display_time` or `start_time`/`end_time` required for published programmes

### Data integrity

- All JSON files must have top-level dict structure
- `events.json` `events` list: each needs `id`, `title`, `date`, `display_date`, `start_time`, `display_time`, `venue`, `venue_short`, `admission`, `featuring`, `media` (poster, poster_alt, gallery), `external_links`, `use_site_youtube`, `use_site_facebook`, `use_site_directions`, `published`, `sort_order`
- `programmes.json` `programmes` list: each needs `id`, `name`, `day`, `display_time` or `start_time`/`end_time`

## 4. Pages generated (8 pages)

| Page | Template | Data |
|---|---|---|
| Home | `src/templates/index.html` | `home.json` |
| About | `src/templates/about.html` | `about.json` |
| Ministries | `src/templates/ministries.html` | `ministries.json` |
| Sermons | `src/templates/sermons.html` | `sermons.json` |
| Programmes | `src/templates/programmes.html` | `programmes.json` |
| Events | `src/templates/events.html` | `events.json` |
| Give | `src/templates/give.html` | `give.json` |
| Contact | `src/templates/contact.html` | `site.json` |

## 5. YouTube Sermons Sync

- `scripts/sync_youtube_sermons.py` — syncs from `@divineriverchurch` YouTube channel
- `--dry-run` flag: shows what would happen without changing files
- Minimum duration: 48 hours (`MIN_DURATION_SECONDS = 48 * 60`)
- Thumbnail download with local paths (`assets/images/sermons/{video_id}.jpg`)
- Saves to `src/data/sermons.json`

## 6. Known Decisions (open — DO NOT GUESS)

| DEC-01 | Public archive look-back window | *Not yet configured* |
| DEC-02 | Official 2027 calendar | *Not yet supplied* |
| DEC-03 | Cloudflare Access staff emails, GitHub App permissions, private backup storage | *Not yet configured* |
| DEC-04 | *His Touch 2026* date/time discrepancy | *Do not silently alter* |
| DEC-05 | Wednesday 8–9 PM overlap between Mid-Week Services and Overnight Prayers | *Keep both, flag for review* |
| DEC-06 | Missing optional fields display | *Omit cleanly by default* |

## 7. Git state

- Current branch: `main` (protected — no direct commits)
- Tag: `prototype-3` at current HEAD
- No `prototype-4` branches or tags yet

## 8. To-do for Stage 0 wrap-up

- [ ] Verify `python -m pytest -q` passes (no tests defined yet)
- [ ] Document any existing test files
- [ ] Create `feature/prototype-4-baseline` branch
- [ ] Commit baseline snapshot
- [ ] Push branch to GitHub