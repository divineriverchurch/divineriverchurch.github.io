#!/usr/bin/env python3
"""Stage and validate annual planner JSON/CSV without touching live events."""
from __future__ import annotations

import calendar
import copy
import csv
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from scripts.event_lifecycle import (
    KNOWN_FIXTURE_NORMALIZED_SHA256,
    KNOWN_FIXTURE_SHA256,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = PROJECT_ROOT / "src" / "data"
CSV_PATH = DATA_DIR / "events_2026.csv"
JSON_PATH = DATA_DIR / "events_2026.json"
STAGING_DIR = DATA_DIR / "staging"
REPORT_PATH = STAGING_DIR / "import_report.json"
STAGED_EVENTS_PATH = STAGING_DIR / "events.json"
PRODUCTION_EVENTS_PATH = DATA_DIR / "events.json"
FIXTURE_APPROVAL_BYPASS_REFS = {"test", "fixture", "2026"}
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
FIXTURE_ID_PREFIXES = ("test-event-", "test-fixture-")
FIXTURE_SOURCE_REF_PREFIXES = ("events_2026_",)
COVERAGE_SCOPES = {"partial", "full"}
COVERAGE_FIELDS = {
    "scope", "start", "end", "months", "coverage_start", "coverage_end",
    "start_date", "end_date", "covered_months",
}
APPROVAL_METADATA_FIELDS = {
    "approval_ref", "approved_at", "review_status", "editorial", "published",
    "admin_state", "status", "historical_approved", "approval_status",
    "editorial_status", "sort_order", "is_test_fixture", "test", "source_year",
    "source_hash", "source_ref", "source_file", "source_sha256",
}
PROTECTED_EXISTING_FIELDS = {
    "id", "media", "poster", "videos", "external_links", "approval_ref",
    "approved_at", "review_status", "editorial", "published", "admin_state",
    "status", "historical_approved", "sort_order", "is_test_fixture", "test",
    "source_year", "source_hash", "source_ref", "source_file", "source_sha256",
    "use_site_youtube", "use_site_facebook", "use_site_directions",
    "approval_status", "editorial_status",
}
COMPARISON_FIELDS = (
    "date", "end_date", "start_time", "end_time", "venue", "venue_short",
    "summary", "description", "featuring", "sessions", "admission",
    "recurrence", "recurrence_type", "parent_event_id", "session_of",
    "display_date", "display_time", "publish_from",
)
KNOWN_FIELDS = {
    "id", "title", "activity", "date", "end_date", "start_time", "end_time",
    "venue", "venue_short", "summary", "description", "poster", "featuring",
    "sessions", "videos", "admission", "published", "sort_order", "source_year",
    "source_hash", "source_ref", "classification", "recurrence", "recurrence_type",
    "parent_event_id", "session_of", "status", "editorial", "admin_state",
    "is_test_fixture", "test", "display_date", "display_time", "media",
    "external_links", "use_site_youtube", "use_site_facebook",
    "use_site_directions", "publish_from", "approval_ref", "approved_at",
    "review_status", "source_file", "source_sha256",
}


class PlannerImportError(ValueError):
    pass


def sha256_hash(data: str | bytes) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def make_stable_id(record: dict[str, Any]) -> str:
    base = f"{record.get('date', '')}|{record.get('activity', '')}"
    return sha256_hash(base)[:16]


def _is_iso_date(value: Any) -> bool:
    return isinstance(value, str) and bool(ISO_DATE_RE.fullmatch(value))


def validate_mandatory(record: dict[str, Any]) -> tuple[list[str], list[str]]:
    missing: list[str] = []
    errors: list[str] = []
    activity = record.get("activity")
    if not activity or not isinstance(activity, str) or not activity.strip():
        missing.append("activity")
        errors.append("activity is empty or missing")
    date_val = record.get("date")
    if not date_val:
        missing.append("date")
        errors.append("date is missing")
    else:
        if not _is_iso_date(date_val):
            missing.append("date")
            errors.append(f"date '{date_val}' is not valid ISO")
        else:
            try:
                date.fromisoformat(date_val)
            except ValueError:
                missing.append("date")
                errors.append(f"date '{date_val}' is not valid ISO")
        end_date_val = record.get("end_date")
        if not end_date_val:
            missing.append("end_date")
            errors.append("end_date is missing")
        else:
            if not _is_iso_date(end_date_val):
                missing.append("end_date")
                errors.append(f"end_date '{end_date_val}' not valid ISO")
            elif _is_iso_date(date_val):
                try:
                    if date.fromisoformat(end_date_val) < date.fromisoformat(date_val):
                        errors.append("end_date < date")
                except ValueError:
                    missing.append("end_date")
                    errors.append(f"end_date '{end_date_val}' not valid ISO")
    return missing, errors


def _coerce_csv_value(value: str) -> Any:
    if value == "":
        return None
    lowered = value.lower()
    if lowered == "true":
        return True
    if lowered == "false":
        return False
    try:
        return int(value)
    except ValueError:
        return value


def _declared_integer(value: Any, label: str, *, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise PlannerImportError(f"{label} must be an integer >= {minimum}.")
    return value


def _fixture_row(raw_record: dict[str, Any]) -> bool:
    if raw_record.get("is_test_fixture") is True or raw_record.get("test") is True:
        return True
    raw_id = str(raw_record.get("id") or "")
    if raw_id.startswith(FIXTURE_ID_PREFIXES):
        return True
    source_ref = str(raw_record.get("source_ref") or "")
    if source_ref.startswith(FIXTURE_SOURCE_REF_PREFIXES):
        return True
    digest = raw_record.get("source_sha256")
    return isinstance(digest, str) and digest.lower() in KNOWN_FIXTURE_SHA256


def _normalized_rows_digest(rows: list[dict[str, Any]]) -> str:
    canonical = json.dumps(
        rows,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    )
    return sha256_hash(canonical)


def _read_source(source_path: Path, source_year: int | None):
    raw = source_path.read_bytes()
    digest = sha256_hash(raw)
    declared_year = None
    declared_count = None
    raw_coverage = None
    is_json = source_path.suffix.lower() == ".json"
    if is_json:
        try:
            payload = json.loads(raw.decode("utf-8-sig"))
        except UnicodeDecodeError as exc:
            raise PlannerImportError("Planner JSON must be valid UTF-8.") from exc
        if isinstance(payload, dict):
            rows = payload.get("events")
            declared_year = payload.get("year")
            declared_count = payload.get("count")
            raw_coverage = payload.get("coverage")
        elif isinstance(payload, list):
            rows = payload
        else:
            raise PlannerImportError("Planner JSON must be an object or an events array.")
        if not isinstance(rows, list):
            raise PlannerImportError("Planner JSON requires an 'events' array.")
        normalized_rows: list[dict[str, Any]] = []
        for index, row in enumerate(rows, start=1):
            if not isinstance(row, dict):
                raise PlannerImportError(
                    f"Planner JSON row {index} must be an object."
                )
            normalized_rows.append(dict(row))
        rows = normalized_rows
    else:
        rows = []
        with source_path.open(newline="", encoding="utf-8-sig") as handle:
            reader = csv.DictReader(handle)
            for index, row in enumerate(reader, start=1):
                if None in row:
                    raise PlannerImportError(
                        f"Planner CSV row {index} has extra columns."
                    )
                rows.append(
                    {key: _coerce_csv_value(value or "") for key, value in row.items()}
                )
    if declared_year is not None:
        declared_year = _declared_integer(declared_year, "Declared planner year", minimum=1)
        if declared_year > 9999:
            raise PlannerImportError("Declared planner year is out of range.")
    if declared_count is not None:
        declared_count = _declared_integer(declared_count, "Declared planner count")
    if source_year is not None:
        source_year = _declared_integer(source_year, "--source-year", minimum=1)
        if source_year > 9999:
            raise PlannerImportError("--source-year is out of range.")
    if source_year is not None and declared_year is not None and source_year != declared_year:
        raise PlannerImportError(
            f"--source-year {source_year} disagrees with declared year {declared_year}."
        )
    year = declared_year if declared_year is not None else source_year
    if year is None:
        row_years = set()
        for row in rows:
            value = row.get("source_year")
            if value in (None, ""):
                continue
            try:
                row_years.add(_declared_integer(value, "Row source_year", minimum=1))
            except PlannerImportError:
                raise
        if len(row_years) == 1:
            year = next(iter(row_years))
        elif len(row_years) > 1:
            raise PlannerImportError("Planner rows declare conflicting source_year values.")
    if year is None and is_json:
        date_years = set()
        for row in rows:
            value = row.get("date")
            if _is_iso_date(value):
                try:
                    date_years.add(date.fromisoformat(value).year)
                except ValueError:
                    continue
        if len(date_years) == 1:
            year = next(iter(date_years))
    if year is None:
        raise PlannerImportError(
            "Planner year is unknown; pass --source-year explicitly."
        )
    return rows, year, declared_count, digest, raw_coverage


def _read_rows(source_path: Path, source_year: int | None):
    rows, year, declared_count, digest, _ = _read_source(source_path, source_year)
    return rows, year, declared_count, digest


def _normalized_text(value: Any) -> str:
    if value is None:
        return ""
    return " ".join(str(value).strip().split()).casefold()


def _canonical_compare_value(value: Any) -> Any:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        return [_canonical_compare_value(item) for item in value]
    if isinstance(value, dict):
        return {
            key: _canonical_compare_value(item)
            for key, item in sorted(value.items())
        }
    return value


def _values_equal(existing: Any, incoming: Any, field: str) -> bool:
    if field in {"title", "activity"}:
        return _normalized_text(existing) == _normalized_text(incoming)
    return _canonical_compare_value(existing) == _canonical_compare_value(incoming)


def _is_present(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, dict)):
        return bool(value)
    return True


def _business_identity_labels(event: dict[str, Any]) -> set[str]:
    date_value = str(event.get("date") or "").strip()
    if not date_value:
        return set()
    labels: set[str] = set()
    for field in ("title", "activity"):
        label = _normalized_text(event.get(field))
        if label:
            labels.add(f"{date_value}|{label}")
    return labels


def _event_fingerprint(event: dict[str, Any]) -> str:
    material: dict[str, Any] = {}
    for field in ("title", "activity", *COMPARISON_FIELDS):
        if field in PROTECTED_EXISTING_FIELDS or field in APPROVAL_METADATA_FIELDS:
            continue
        value = event.get(field)
        if not _is_present(value):
            continue
        if field in {"title", "activity"}:
            material[field] = _normalized_text(value)
        else:
            material[field] = _canonical_compare_value(value)
    return sha256_hash(
        json.dumps(material, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    )


def _material_diffs(existing: dict[str, Any], incoming: dict[str, Any]) -> list[dict[str, Any]]:
    diffs: list[dict[str, Any]] = []
    incoming_labels = {
        label
        for label in (
            _normalized_text(incoming.get("title")),
            _normalized_text(incoming.get("activity")),
        )
        if label
    }
    existing_labels = {
        label
        for label in (
            _normalized_text(existing.get("title")),
            _normalized_text(existing.get("activity")),
        )
        if label
    }
    if incoming_labels and existing_labels and incoming_labels != existing_labels:
        diffs.append(
            {
                "field": "title/activity",
                "existing": [existing.get("title"), existing.get("activity")],
                "incoming": [incoming.get("title"), incoming.get("activity")],
            }
        )
    for field in COMPARISON_FIELDS:
        incoming_value = incoming.get(field)
        if not _is_present(incoming_value):
            continue
        existing_value = existing.get(field)
        if not _is_present(existing_value):
            if field == "date":
                diffs.append({"field": field, "existing": existing_value, "incoming": incoming_value})
            continue
        if not _values_equal(existing_value, incoming_value, field):
            diffs.append(
                {
                    "field": field,
                    "existing": _canonical_compare_value(existing_value),
                    "incoming": _canonical_compare_value(incoming_value),
                }
            )
    return diffs


def _prepare_event_record(record: dict[str, Any]) -> dict[str, Any]:
    item = copy.deepcopy(record)
    if not _is_present(item.get("media")) and _is_present(item.get("poster")):
        title = item.get("title") or item.get("activity") or "Church Event"
        item["media"] = {
            "poster": item["poster"],
            "poster_alt": title,
            "gallery": [],
        }
    for flag in ("use_site_youtube", "use_site_facebook", "use_site_directions"):
        item.setdefault(flag, False)
    return item


def _merge_reviewed_change(existing: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(existing)
    for field in ("title", "activity", *COMPARISON_FIELDS):
        if field in PROTECTED_EXISTING_FIELDS or field in APPROVAL_METADATA_FIELDS:
            continue
        if not _is_present(incoming.get(field)):
            continue
        merged[field] = copy.deepcopy(incoming[field])
    return merged


def _read_existing_events(path: Path) -> tuple[list[dict[str, Any]], str | None]:
    if not path.exists():
        return [], None
    try:
        raw = path.read_bytes()
        payload = json.loads(raw.decode("utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PlannerImportError(f"Existing events file is unreadable: {exc}") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("events"), list):
        raise PlannerImportError("Existing events file must contain an 'events' array.")
    events: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for index, item in enumerate(payload["events"], start=1):
        if not isinstance(item, dict):
            raise PlannerImportError(f"Existing events row {index} must be an object.")
        event_id = str(item.get("id") or "").strip()
        if not event_id:
            raise PlannerImportError(f"Existing events row {index} has no id.")
        if event_id in seen_ids:
            raise PlannerImportError(f"Existing events contain duplicate id '{event_id}'.")
        seen_ids.add(event_id)
        events.append(copy.deepcopy(item))
    return events, sha256_hash(raw)


def _resolve_review_links(
    reviewed_links: dict[str, str] | None,
    incoming_id: str,
    existing_ids: set[str],
    incoming_ids: set[str],
) -> str | None:
    if not reviewed_links:
        return None
    direct = reviewed_links.get(incoming_id)
    if direct:
        return direct
    for existing_id, incoming_value in reviewed_links.items():
        if incoming_value == incoming_id and existing_id in existing_ids:
            return existing_id
    if incoming_id in incoming_ids:
        return None
    return None


def _parse_month(value: Any) -> tuple[int, int]:
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", value):
        raise PlannerImportError(f"Coverage month '{value}' must use YYYY-MM.")
    year_text, month_text = value.split("-")
    return int(year_text), int(month_text)


def _month_key(year: int, month: int) -> int:
    return year * 12 + (month - 1)


def _month_range(start: date, end: date) -> list[str]:
    months: list[str] = []
    current = start.year * 12 + (start.month - 1)
    final = end.year * 12 + (end.month - 1)
    while current <= final:
        year, month_index = divmod(current, 12)
        months.append(f"{year:04d}-{month_index + 1:02d}")
        current += 1
    return months


def _extract_coverage_payload(payload: Any, label: str) -> dict[str, Any]:
    if payload is None:
        return {}
    if not isinstance(payload, dict):
        raise PlannerImportError(f"{label} coverage metadata must be an object.")
    unknown = sorted(set(payload) - COVERAGE_FIELDS)
    if unknown:
        raise PlannerImportError(
            f"{label} coverage metadata has unknown field(s): {', '.join(unknown)}."
        )
    normalized: dict[str, Any] = {}
    if "scope" in payload:
        normalized["scope"] = payload.get("scope")
    start_values = [
        payload.get(key)
        for key in ("start", "coverage_start", "start_date")
        if key in payload and payload.get(key) is not None
    ]
    if len({str(value) for value in start_values}) > 1:
        raise PlannerImportError(f"{label} coverage metadata has conflicting start dates.")
    if start_values:
        normalized["start"] = start_values[0]
    end_values = [
        payload.get(key)
        for key in ("end", "coverage_end", "end_date")
        if key in payload and payload.get(key) is not None
    ]
    if len({str(value) for value in end_values}) > 1:
        raise PlannerImportError(f"{label} coverage metadata has conflicting end dates.")
    if end_values:
        normalized["end"] = end_values[0]
    month_values = [
        payload.get(key)
        for key in ("months", "covered_months")
        if key in payload and payload.get(key) is not None
    ]
    if len({json.dumps(value, sort_keys=True) for value in month_values}) > 1:
        raise PlannerImportError(f"{label} coverage metadata has conflicting months.")
    if month_values:
        months = month_values[0]
        if not isinstance(months, list) or not months:
            raise PlannerImportError(f"{label} coverage months must be a non-empty list.")
        normalized["months"] = months
    return normalized


def _resolve_coverage(
    raw_coverage: Any,
    cli_coverage: dict[str, Any] | None,
    year: int,
    source_path: Path,
    digest: str,
    row_count: int,
) -> dict[str, Any]:
    raw_spec = _extract_coverage_payload(raw_coverage, "JSON")
    cli_spec = _extract_coverage_payload(cli_coverage, "CLI")
    spec: dict[str, Any] = {}
    for label, data in (("JSON", raw_spec), ("CLI", cli_spec)):
        for key, value in data.items():
            if key in spec and spec[key] != value:
                raise PlannerImportError(
                    f"Conflicting coverage metadata for '{key}' between JSON and CLI."
                )
            spec[key] = value
    base = {
        "original_filename": source_path.name,
        "source_checksum": digest,
        "source_year": year,
        "actual_row_count": row_count,
    }
    if not spec:
        return {
            "scope": "unspecified",
            "start": None,
            "end": None,
            "covered_months": [],
            "confirmed": False,
            **base,
        }
    scope = str(spec.get("scope") or "").strip().lower()
    if scope not in COVERAGE_SCOPES:
        raise PlannerImportError("Coverage scope must be 'partial' or 'full'.")
    start_text = spec.get("start")
    end_text = spec.get("end")
    supplied_months = spec.get("months")
    if supplied_months is not None:
        parsed_months = [_parse_month(item) for item in supplied_months]
        keys = sorted({_month_key(y, m) for y, m in parsed_months})
        if len(keys) != len(parsed_months):
            raise PlannerImportError("Coverage months must be unique.")
        if any(b - a != 1 for a, b in zip(keys, keys[1:])):
            raise PlannerImportError("Coverage months must be contiguous.")
        first_year, first_month_index = divmod(keys[0], 12)
        last_year, last_month_index = divmod(keys[-1], 12)
        derived_start = date(first_year, first_month_index + 1, 1)
        derived_end = date(
            last_year,
            last_month_index + 1,
            calendar.monthrange(last_year, last_month_index + 1)[1],
        )
        if not start_text:
            start_text = derived_start.isoformat()
        if not end_text:
            end_text = derived_end.isoformat()
    if not start_text or not end_text:
        raise PlannerImportError("Coverage requires start and end dates.")
    if not _is_iso_date(start_text) or not _is_iso_date(end_text):
        raise PlannerImportError("Coverage start and end must be valid ISO dates.")
    try:
        start = date.fromisoformat(start_text)
        end = date.fromisoformat(end_text)
    except ValueError as exc:
        raise PlannerImportError("Coverage start and end must be valid ISO dates.") from exc
    if end < start:
        raise PlannerImportError("Coverage end date must not precede start date.")
    earliest = date(year, 1, 1)
    latest = date(year + 1, 12, 31)
    if start < earliest or end > latest:
        raise PlannerImportError("Coverage dates fall outside the allowed planner window.")
    derived_months = _month_range(start, end)
    if supplied_months is not None:
        supplied_set = set(supplied_months)
        if supplied_set != set(derived_months):
            raise PlannerImportError(
                "Coverage months conflict with coverage start and end dates."
            )
    if scope == "full" and not (start <= date(year, 1, 1) and end >= date(year, 12, 31)):
        raise PlannerImportError(
            "Full coverage must cover the source year from January 1 through December 31."
        )
    return {
        "scope": scope,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "covered_months": derived_months,
        "confirmed": True,
        **base,
    }


def reconcile_source_result(
    result: dict[str, Any],
    existing_events: list[dict[str, Any]] | None = None,
    canonical_revision: str | None = None,
    reviewed_links: dict[str, str] | None = None,
    approved_changes: set[str] | list[str] | None = None,
    existing_path: Path | str | None = None,
) -> dict[str, Any]:
    if existing_events is None:
        target = Path(existing_path) if existing_path is not None else PRODUCTION_EVENTS_PATH
        existing_events, canonical_revision = _read_existing_events(target)
    existing_events = [copy.deepcopy(item) for item in existing_events]
    existing_by_id = {
        str(item.get("id")): item
        for item in existing_events
        if isinstance(item, dict) and item.get("id")
    }
    existing_ids = set(existing_by_id)
    incoming_ids = {
        str(record.get("id"))
        for record in result.get("valid", [])
        if record.get("id")
    }
    approved = {str(item) for item in (approved_changes or set())}
    links = {str(k): str(v) for k, v in (reviewed_links or {}).items()}
    result["reviewed_links"] = links
    result["approved_changes"] = sorted(approved)

    identity_index: dict[str, list[str]] = {}
    same_date_index: dict[str, list[str]] = {}
    title_index: dict[str, list[str]] = {}
    for event_id, event in existing_by_id.items():
        date_value = str(event.get("date") or "").strip()
        if date_value:
            same_date_index.setdefault(date_value, []).append(event_id)
        for label in _business_identity_labels(event):
            identity_index.setdefault(label, []).append(event_id)
        for field in ("title", "activity"):
            label = _normalized_text(event.get(field))
            if label:
                title_index.setdefault(label, []).append(event_id)

    incoming_identity_groups: dict[str, list[str]] = {}
    for record in result.get("valid", []):
        for label in _business_identity_labels(record):
            incoming_identity_groups.setdefault(label, []).append(str(record.get("id")))

    rows: list[dict[str, Any]] = []
    proposed = [copy.deepcopy(item) for item in existing_events]
    proposed_by_id = {
        str(item.get("id")): item
        for item in proposed
        if isinstance(item, dict) and item.get("id")
    }
    proposed_index_by_id = {
        str(item.get("id")): index
        for index, item in enumerate(proposed)
        if isinstance(item, dict) and item.get("id")
    }
    for record in result.get("valid", []):
        incoming = copy.deepcopy(record)
        incoming_id = str(incoming.get("id"))
        identity = sorted(_business_identity_labels(incoming))
        fingerprint = _event_fingerprint(incoming)
        classification = "new"
        resolved = False
        resolution: str | None = None
        existing_id: str | None = None
        candidate_ids: list[str] = []
        diffs: list[dict[str, Any]] = []
        reasons: list[str] = []
        action = "stage_new"

        linked_id = _resolve_review_links(links, incoming_id, existing_ids, incoming_ids)
        if linked_id is not None and linked_id not in existing_ids:
            classification = "conflict"
            reasons.append("invalid_review_link")
            candidate_ids = [linked_id]
            action = "hold_conflict"
        elif incoming_id in existing_by_id:
            existing = existing_by_id[incoming_id]
            existing_id = incoming_id
            diffs = _material_diffs(existing, incoming)
            if not diffs:
                classification = "unchanged"
                action = "skip_unchanged"
            else:
                classification = "conflict"
                reasons.append("material_change")
                if incoming_id in approved or existing_id in approved:
                    resolved = True
                    resolution = "approved_change"
                    action = "update_existing"
                    merged = _merge_reviewed_change(existing, incoming)
                    proposed_by_id[existing_id] = merged
                    proposed[proposed_index_by_id[existing_id]] = merged
                else:
                    action = "hold_conflict"
        else:
            identity_candidates: list[str] = []
            for label in identity:
                identity_candidates.extend(identity_index.get(label, []))
            identity_candidates = sorted(set(identity_candidates))
            same_title_candidates: set[str] = set()
            for field in ("title", "activity"):
                label = _normalized_text(incoming.get(field))
                if label:
                    same_title_candidates.update(title_index.get(label, []))
            same_title_candidates.discard(incoming_id)
            same_date_candidates = sorted(set(same_date_index.get(str(incoming.get("date") or ""), [])))
            if linked_id is not None:
                candidate_ids = [linked_id]
                existing = existing_by_id[linked_id]
                existing_id = linked_id
                diffs = _material_diffs(existing, incoming)
                if not diffs:
                    classification = "unchanged"
                    resolved = True
                    resolution = "reviewed_link"
                    action = "skip_unchanged"
                else:
                    classification = "conflict"
                    reasons.append("reviewed_link_material_change")
                    if incoming_id in approved or linked_id in approved:
                        resolved = True
                        resolution = "approved_change"
                        action = "update_existing"
                        merged = _merge_reviewed_change(existing, incoming)
                        proposed_by_id[linked_id] = merged
                        proposed[proposed_index_by_id[linked_id]] = merged
                    else:
                        action = "hold_conflict"
            elif identity_candidates:
                existing_id = identity_candidates[0] if len(identity_candidates) == 1 else None
                candidate_ids = identity_candidates
                classification = "conflict"
                reasons.append(
                    "ambiguous_duplicate_identity"
                    if len(identity_candidates) > 1
                    else "possible_duplicate_under_different_id"
                )
                action = "hold_conflict"
            else:
                partial_candidates = sorted(
                    set(same_title_candidates) | set(same_date_candidates)
                )
                if partial_candidates:
                    candidate_ids = partial_candidates
                    classification = "conflict"
                    reasons.append("possible_date_or_title_change")
                    action = "hold_conflict"
                elif incoming.get("classification") != "annual_event":
                    classification = "conflict"
                    reasons.append("non_annual_classification_requires_existing_model")
                    action = "hold_conflict"
                else:
                    duplicate_in_batch = any(
                        len(
                            {
                                row_id
                                for row_id in incoming_identity_groups.get(label, [])
                            }
                        )
                        > 1
                        for label in identity
                    )
                    if duplicate_in_batch:
                        classification = "conflict"
                        reasons.append("duplicate_business_identity_in_batch")
                        action = "hold_conflict"
                    else:
                        classification = "new"
                        action = "stage_new"
                        proposed.append(_prepare_event_record(incoming))

        rows.append(
            {
                "incoming_id": incoming_id,
                "business_identity": identity,
                "content_fingerprint": fingerprint,
                "classification": classification,
                "resolved": resolved,
                "resolution": resolution,
                "existing_id": existing_id,
                "candidate_ids": candidate_ids,
                "diffs": diffs,
                "reasons": reasons,
                "reviewed_link": linked_id,
                "approved_change": bool(incoming_id in approved or (existing_id and existing_id in approved)),
                "action": action,
            }
        )

    counts = {"new": 0, "unchanged": 0, "conflict": 0}
    unresolved_conflicts = 0
    for row in rows:
        counts[row["classification"]] += 1
        if row["classification"] == "conflict" and not row["resolved"]:
            unresolved_conflicts += 1
    report = {
        "source_sha256": result.get("source_sha256"),
        "canonical_revision": canonical_revision,
        "existing_sha256": canonical_revision,
        "existing_path": str(
            Path(existing_path) if existing_path is not None else PRODUCTION_EVENTS_PATH
        ),
        "counts": counts,
        "unresolved_conflicts": unresolved_conflicts,
        "rows": rows,
        "proposed_event_count": len(proposed),
    }
    result["reconciliation"] = report
    result["proposed_events"] = proposed
    result["existing_sha256"] = canonical_revision
    result["canonical_revision"] = canonical_revision
    return result


def import_from_source(
    source_path: Path | str | None = None,
    dry_run: bool = True,
    source_year: int | None = None,
    coverage: dict[str, Any] | None = None,
    existing_path: Path | str | None = None,
    reviewed_links: dict[str, str] | None = None,
    approved_changes: set[str] | list[str] | None = None,
) -> dict[str, Any]:
    path = Path(source_path) if source_path is not None else CSV_PATH
    if not path.is_file():
        raise PlannerImportError(f"Planner source not found: {path}")
    rows, year, declared_count, digest, raw_coverage = _read_source(path, source_year)
    coverage_report = _resolve_coverage(
        raw_coverage, coverage, year, path, digest, len(rows)
    )
    is_fixture = (
        digest in KNOWN_FIXTURE_SHA256
        or _normalized_rows_digest(rows) in KNOWN_FIXTURE_NORMALIZED_SHA256
        or any(_fixture_row(row) for row in rows)
    )

    valid: list[dict[str, Any]] = []
    missing_mandatory: list[tuple[int, list[str]]] = []
    invalid_dates: list[tuple[int, list[str]]] = []
    unknown_fields: dict[str, list[str]] = {}
    year_mismatches: list[dict[str, Any]] = []
    coverage_mismatches: list[dict[str, Any]] = []
    collisions: dict[str, list[int]] = {}
    source_hashes: dict[int, str] = {}

    for index, raw_record in enumerate(rows):
        record = dict(raw_record)
        extra = sorted(set(record) - KNOWN_FIELDS)
        if extra:
            unknown_fields[f"row_{index + 1}"] = extra
        raw_source_year = raw_record.get("source_year")
        if raw_source_year not in (None, ""):
            if (
                isinstance(raw_source_year, bool)
                or not isinstance(raw_source_year, int)
                or raw_source_year != year
            ):
                year_mismatches.append(
                    {"row": index + 1, "reason": "row source_year disagrees with planner year"}
                )
                continue
        source_hash = sha256_hash(json.dumps(record, sort_keys=True, default=str))
        source_hashes[index] = source_hash
        record["source_hash"] = source_hash
        record["source_year"] = year
        record["source_file"] = path.name
        record["source_ref"] = f"{path.stem}_row_{index + 1}"
        record["source_sha256"] = digest
        record["is_test_fixture"] = is_fixture or _fixture_row(raw_record)

        missing, errors = validate_mandatory(record)
        if missing:
            missing_mandatory.append((index, missing))
            continue
        try:
            start = date.fromisoformat(record["date"])
            end = date.fromisoformat(record["end_date"])
            if end < start:
                invalid_dates.append((index, errors or ["end_date < date"]))
                continue
            if start.year not in {year, year + 1}:
                year_mismatches.append(
                    {"row": index + 1, "reason": "date outside declared planner year"}
                )
                continue
            if end.year not in {year, year + 1}:
                year_mismatches.append(
                    {"row": index + 1, "reason": "end_date beyond year + 1"}
                )
                continue
            if coverage_report["confirmed"]:
                coverage_start = date.fromisoformat(coverage_report["start"])
                coverage_end = date.fromisoformat(coverage_report["end"])
                if start < coverage_start or start > coverage_end:
                    coverage_mismatches.append(
                        {
                            "row": index + 1,
                            "date": record["date"],
                            "reason": "start date outside confirmed coverage",
                        }
                    )
                    continue
        except (ValueError, TypeError):
            invalid_dates.append((index, errors))
            continue

        stable_id = make_stable_id(record)
        if stable_id in collisions:
            collisions[stable_id].append(index)
        else:
            collisions[stable_id] = [index]
            record["id"] = stable_id
            supplied_classification = _normalized_text(record.get("classification"))
            if record.get("parent_event_id") or record.get("session_of"):
                classification = "session"
            elif record.get("recurrence") or record.get("recurrence_type"):
                classification = "recurring_programme"
            elif supplied_classification and supplied_classification not in {
                "annual_event", "annual", "event"
            }:
                classification = supplied_classification
            else:
                classification = "annual_event"
            record["classification"] = classification
            record["review_status"] = "draft"
            record["editorial"] = "draft"
            record["admin_state"] = "scheduled"
            record["published"] = False
            valid.append(record)

    classifications: dict[str, int] = {}
    for record in valid:
        key = record["classification"]
        classifications[key] = classifications.get(key, 0) + 1

    result = {
        "source_path": str(path),
        "source_format": path.suffix.lower().lstrip("."),
        "source_sha256": digest,
        "declared_year": year,
        "source_year": year,
        "declared_count": declared_count,
        "actual_count": len(rows),
        "count_mismatch": declared_count is not None and declared_count != len(rows),
        "is_test_fixture": is_fixture,
        "total_rows": len(rows),
        "valid": valid,
        "missing_mandatory": missing_mandatory,
        "invalid_dates": invalid_dates,
        "unknown_fields": unknown_fields,
        "year_mismatches": year_mismatches,
        "coverage_mismatches": coverage_mismatches,
        "collisions": {key: value for key, value in collisions.items() if len(value) > 1},
        "classification_counts": classifications,
        "source_hashes_count": len(source_hashes),
        "dry_run": dry_run,
        "coverage": coverage_report,
        "coverage_scope": coverage_report["scope"],
        "coverage_start": coverage_report["start"],
        "coverage_end": coverage_report["end"],
        "coverage_confirmed": coverage_report["confirmed"],
    }
    return reconcile_source_result(
        result,
        reviewed_links=reviewed_links,
        approved_changes=approved_changes,
        existing_path=existing_path,
    )


def import_from_csv(
    dry_run: bool = True,
    csv_path: Path | str | None = None,
    source_year: int | None = None,
    coverage: dict[str, Any] | None = None,
    existing_path: Path | str | None = None,
    reviewed_links: dict[str, str] | None = None,
    approved_changes: set[str] | list[str] | None = None,
) -> dict[str, Any]:
    return import_from_source(
        csv_path,
        dry_run=dry_run,
        source_year=source_year,
        coverage=coverage,
        existing_path=existing_path,
        reviewed_links=reviewed_links,
        approved_changes=approved_changes,
    )


def import_from_json(
    dry_run: bool = True,
    json_path: Path | str | None = None,
    source_year: int | None = None,
    coverage: dict[str, Any] | None = None,
    existing_path: Path | str | None = None,
    reviewed_links: dict[str, str] | None = None,
    approved_changes: set[str] | list[str] | None = None,
) -> dict[str, Any]:
    return import_from_source(
        json_path if json_path is not None else JSON_PATH,
        dry_run=dry_run,
        source_year=source_year,
        coverage=coverage,
        existing_path=existing_path,
        reviewed_links=reviewed_links,
        approved_changes=approved_changes,
    )


def print_classification_summary(result: dict[str, Any]) -> None:
    print("\n=== Annual Planner Import Classification ===")
    print(f"Source:                 {result['source_path']}")
    print(f"Source SHA-256:         {result['source_sha256']}")
    print(f"Source year:            {result['source_year']}")
    print(f"Total rows read:        {result['total_rows']}")
    print(f"Valid events:           {len(result['valid'])}")
    print(f"Missing mandatory:      {len(result['missing_mandatory'])}")
    print(f"Invalid dates:          {len(result['invalid_dates'])}")
    print(f"Year mismatches:        {len(result['year_mismatches'])}")
    print(f"Coverage mismatches:    {len(result.get('coverage_mismatches', []))}")
    print(f"Unknown field rows:     {len(result['unknown_fields'])}")
    if result["declared_count"] is not None:
        print(f"Declared count:         {result['declared_count']}")
    print(f"Count mismatch:         {result['count_mismatch']}")
    print(f"Test fixture:           {result['is_test_fixture']}")
    print(f"Coverage scope:         {result.get('coverage_scope', 'unspecified')}")
    print(f"Coverage start:         {result.get('coverage_start')}")
    print(f"Coverage end:           {result.get('coverage_end')}")
    print(f"Coverage confirmed:     {result.get('coverage_confirmed', False)}")
    print(f"Source year:            {result.get('coverage', {}).get('source_year')}")
    print(f"Original filename:      {result.get('coverage', {}).get('original_filename')}")
    print(f"Actual row count:       {result.get('coverage', {}).get('actual_row_count')}")
    print(f"Source checksum:        {result.get('coverage', {}).get('source_checksum')}")
    print(f"Classifications:        {result['classification_counts']}")
    reconciliation = result.get("reconciliation") or {}
    counts = reconciliation.get("counts", {})
    print(f"Canonical revision:     {reconciliation.get('canonical_revision')}")
    print(f"Reconciliation counts:  {counts}")
    print(f"Unresolved conflicts:   {reconciliation.get('unresolved_conflicts', 0)}")
    collision_count = sum(len(indices) for indices in result["collisions"].values())
    print(f"Collisions (dup IDs):   {collision_count}")
    for label, rows in (("Missing mandatory", result["missing_mandatory"]), ("Invalid/bad dates", result["invalid_dates"])):
        if rows:
            print(f"\n--- {label} ---")
            for index, fields in rows[:10]:
                print(f"  Row {index + 1}: {', '.join(fields)}")
    if result.get("coverage_mismatches"):
        print("\n--- Coverage mismatches ---")
        for item in result["coverage_mismatches"][:10]:
            print(f"  Row {item['row']}: {item['reason']} ({item.get('date')})")
    if result["collisions"]:
        print("\n--- ID collisions (same date+activity) ---")
        for stable_id, indices in list(result["collisions"].items())[:10]:
            print(f"  ID '{stable_id}': rows {indices[:3]}")
    conflict_rows = [
        row for row in reconciliation.get("rows", [])
        if row.get("classification") == "conflict" and not row.get("resolved")
    ]
    if conflict_rows:
        print("\n--- Reconciliation conflicts requiring review ---")
        for row in conflict_rows[:10]:
            print(
                f"  Incoming '{row['incoming_id']}': {', '.join(row['reasons']) or 'conflict'}"
                f" candidates={row['candidate_ids']}"
            )


def _write_json(path: Path, payload: Any) -> None:
    text = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_path, path)
    finally:
        if temporary_path.exists():
            temporary_path.unlink()


def validate_publish_request(
    source_path: Path | str,
    output_path: Path | str | None,
    approval_ref: str | None,
    confirm_approved: bool,
    result: dict[str, Any],
) -> list[str]:
    errors: list[str] = []
    ref = (approval_ref or "").strip()
    if not ref:
        errors.append("--approval-ref must be a non-empty owner approval reference.")
    elif ref.lower() in FIXTURE_APPROVAL_BYPASS_REFS:
        errors.append(f"--approval-ref '{ref}' is not an owner approval reference.")
    if not confirm_approved:
        errors.append("--confirm-approved is required after owner approval.")
    if output_path is None:
        errors.append("--output is required for --publish.")
    elif not Path(output_path).parent.exists():
        errors.append(f"Output directory does not exist: {Path(output_path).parent}")
    if result.get("is_test_fixture"):
        errors.append("Test fixtures are blocked from publication, even when renamed or copied.")
    if result.get("count_mismatch"):
        errors.append("Declared planner count does not match the actual row count.")
    if result.get("unknown_fields"):
        errors.append("Unknown planner fields must be removed before publishing.")
    if result.get("collisions"):
        errors.append("Unresolved ID collisions must be corrected before publishing.")
    if result.get("missing_mandatory") or result.get("invalid_dates") or result.get("year_mismatches"):
        errors.append("Unverified rows must be corrected before publishing.")
    if not result.get("coverage_confirmed"):
        errors.append(
            "Confirmed coverage (--coverage partial|full with --coverage-start and --coverage-end, "
            "or equivalent JSON coverage metadata) is required before publication."
        )
    if result.get("coverage_mismatches"):
        errors.append("Rows outside confirmed coverage must be corrected before publishing.")
    reconciliation = result.get("reconciliation") or {}
    if reconciliation.get("unresolved_conflicts"):
        errors.append(
            f"{reconciliation['unresolved_conflicts']} unresolved reconciliation conflict(s) "
            "require explicit review before publishing."
        )
    return errors


def _validate_candidate_build(proposed_events: list[dict[str, Any]]) -> tuple[bool, str]:
    for event in proposed_events:
        media = event.get("media") if isinstance(event, dict) else None
        if not isinstance(media, dict) or not media.get("poster"):
            event_id = event.get("id", "unknown") if isinstance(event, dict) else "unknown"
            return False, f"Published event '{event_id}' requires a media object with poster."
    with tempfile.TemporaryDirectory(prefix="planner-build-") as temporary_directory:
        root = Path(temporary_directory)
        shutil.copy2(PROJECT_ROOT / "build.py", root / "build.py")
        shutil.copytree(
            PROJECT_ROOT / "scripts",
            root / "scripts",
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        shutil.copytree(
            PROJECT_ROOT / "src",
            root / "src",
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "staging"),
        )
        _write_json(root / "src" / "data" / "events.json", {"events": proposed_events})
        environment = os.environ.copy()
        environment.setdefault("SITE_BASE_URL", "https://divineriverchurch.org")
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        try:
            completed = subprocess.run(
                [sys.executable, str(root / "build.py")],
                cwd=root,
                env=environment,
                capture_output=True,
                text=True,
                timeout=180,
            )
        except subprocess.TimeoutExpired:
            return False, "Isolated build timed out."
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout or "").strip()
            return False, detail[-3000:]
        return True, ""


def _publish(
    result: dict[str, Any],
    output_path: Path,
    approval_ref: str,
    expected_source_sha256: str | None = None,
    expected_canonical_sha256: str | None = None,
) -> int:
    output = Path(output_path)
    source_path = Path(result.get("source_path") or "")
    try:
        current_source_digest = sha256_hash(source_path.read_bytes())
    except OSError as exc:
        print(f"ERROR: Planner source became unreadable: {exc}", file=sys.stderr)
        return 1
    if current_source_digest != result.get("source_sha256"):
        print(
            "ERROR: Planner source changed after review; stale approval blocked. No data written.",
            file=sys.stderr,
        )
        return 1
    if expected_source_sha256 and expected_source_sha256 != current_source_digest:
        print(
            "ERROR: Planner source fingerprint does not match the reviewed proposal. No data written.",
            file=sys.stderr,
        )
        return 1
    try:
        existing, current_revision = _read_existing_events(output)
    except PlannerImportError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    reviewed_revision = (
        expected_canonical_sha256
        if expected_canonical_sha256 is not None
        else result.get("canonical_revision")
    )
    if reviewed_revision is not None and reviewed_revision != (current_revision or ""):
        print(
            "ERROR: Canonical revision changed after review; stale approval blocked. No data written.",
            file=sys.stderr,
        )
        return 1
    if result.get("canonical_revision") is None and current_revision is not None:
        print(
            "ERROR: Canonical revision changed after review; stale approval blocked. No data written.",
            file=sys.stderr,
        )
        return 1
    reconcile_source_result(
        result,
        existing_events=existing,
        canonical_revision=current_revision,
        reviewed_links=result.get("reviewed_links") or {},
        approved_changes=result.get("approved_changes") or [],
        existing_path=output,
    )
    validation_errors = validate_publish_request(
        result.get("source_path") or "",
        output,
        approval_ref,
        True,
        result,
    )
    if validation_errors:
        for error in validation_errors:
            print(f"ERROR: {error}", file=sys.stderr)
        print("Publish rejected. No files were written.", file=sys.stderr)
        return 1
    existing_ids = {str(item.get("id")) for item in existing}
    approved_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    candidate_events: list[dict[str, Any]] = []
    added_ids: list[str] = []
    updated_ids = set()
    reconciliation_rows = {
        row.get("existing_id"): row
        for row in (result.get("reconciliation") or {}).get("rows", [])
        if row.get("existing_id")
    }
    for proposed_item in result.get("proposed_events", existing):
        item = copy.deepcopy(proposed_item)
        item_id = str(item.get("id"))
        if item_id not in existing_ids:
            item = _prepare_event_record(item)
            item.update(
                {
                    "approval_ref": approval_ref,
                    "approved_at": approved_at,
                    "review_status": "approved",
                    "editorial": "approved",
                    "published": True,
                    "admin_state": "scheduled",
                }
            )
            item.pop("status", None)
            added_ids.append(item_id)
        else:
            row = reconciliation_rows.get(item_id)
            if row and row.get("action") == "update_existing":
                updated_ids.add(item_id)
        candidate_events.append(item)
    ok, detail = _validate_candidate_build(candidate_events)
    if not ok:
        print("ERROR: Isolated build validation failed. No files were written.", file=sys.stderr)
        print(detail, file=sys.stderr)
        return 1
    if output.exists() and candidate_events == existing:
        print(f"Published 0 events to: {output} (no changes)")
        return 0
    _write_json(output, {"events": candidate_events})
    print(
        f"Published {len(added_ids)} reviewed events and updated {len(updated_ids)} "
        f"to: {output}"
    )
    return 0


def _parse_review_link(value: str) -> tuple[str, str]:
    if "=" in value:
        left, right = value.split("=", 1)
    elif ":" in value:
        left, right = value.split(":", 1)
    else:
        raise PlannerImportError(
            "Reviewed link must use INCOMING_ID=EXISTING_ID (or INCOMING_ID:EXISTING_ID)."
        )
    left = left.strip()
    right = right.strip()
    if not left or not right:
        raise PlannerImportError(
            "Reviewed link must include both incoming and existing event IDs."
        )
    return left, right


def main() -> int:
    args = sys.argv[1:]
    publish = False
    dry_run_requested = False
    input_path: str | None = None
    output_path: str | None = None
    staged_output: str | None = None
    report_output: str | None = None
    approval_ref: str | None = None
    confirm_approved = False
    source_year: int | None = None
    coverage_scope: str | None = None
    coverage_start: str | None = None
    coverage_end: str | None = None
    reviewed_report: str | None = None
    expected_source_sha256: str | None = None
    expected_canonical_sha256: str | None = None
    reviewed_links: dict[str, str] = {}
    approved_changes: set[str] = set()

    value_options = {
        "--input": "input",
        "--output": "output",
        "--staged-output": "staged_output",
        "--report-output": "report_output",
        "--approval-ref": "approval_ref",
        "--source-year": "source_year",
        "--coverage": "coverage_scope",
        "--coverage-scope": "coverage_scope",
        "--coverage-start": "coverage_start",
        "--coverage-end": "coverage_end",
        "--reviewed-report": "reviewed_report",
        "--expected-source-sha256": "expected_source_sha256",
        "--reviewed-source-sha256": "expected_source_sha256",
        "--expected-canonical-sha256": "expected_canonical_sha256",
        "--reviewed-canonical-sha256": "expected_canonical_sha256",
    }

    i = 0
    while i < len(args):
        arg = args[i]
        if arg in value_options:
            if i + 1 >= len(args) or not args[i + 1].strip():
                print(f"ERROR: {arg} requires a value.", file=sys.stderr)
                return 2
            value = args[i + 1]
            option = value_options[arg]
            if option == "source_year":
                try:
                    source_year = int(value)
                except ValueError:
                    print("ERROR: --source-year must be an integer.", file=sys.stderr)
                    return 2
            elif option == "input":
                input_path = value
            elif option == "output":
                output_path = value
            elif option == "staged_output":
                staged_output = value
            elif option == "report_output":
                report_output = value
            elif option == "approval_ref":
                approval_ref = value
            elif option == "coverage_scope":
                coverage_scope = value
            elif option == "coverage_start":
                coverage_start = value
            elif option == "coverage_end":
                coverage_end = value
            elif option == "reviewed_report":
                reviewed_report = value
            elif option == "expected_source_sha256":
                expected_source_sha256 = value.strip().lower()
            elif option == "expected_canonical_sha256":
                expected_canonical_sha256 = value.strip().lower()
            i += 2
            continue
        if arg in ("--link-existing", "--mapping", "--link", "--reviewed-link", "--review-link"):
            if i + 1 >= len(args):
                print(f"ERROR: {arg} requires a value.", file=sys.stderr)
                return 2
            try:
                incoming_id, existing_id = _parse_review_link(args[i + 1])
            except PlannerImportError as exc:
                print(f"ERROR: {exc}", file=sys.stderr)
                return 2
            reviewed_links[incoming_id] = existing_id
            i += 2
            continue
        if arg in ("--approve-change", "--reviewed-change", "--approve-existing-change"):
            if i + 1 >= len(args) or not args[i + 1].strip():
                print("ERROR: --approve-change requires a value.", file=sys.stderr)
                return 2
            approved_changes.add(args[i + 1].strip())
            i += 2
            continue
        if arg == "--dry-run":
            dry_run_requested = True
        elif arg == "--publish":
            publish = True
        elif arg == "--confirm-approved":
            confirm_approved = True
        elif arg == "--help":
            print(__doc__)
            return 0
        else:
            print(f"ERROR: Unknown argument: {arg}", file=sys.stderr)
            return 2
        i += 1

    if publish and dry_run_requested:
        print("ERROR: --publish and --dry-run cannot be combined.", file=sys.stderr)
        return 2

    coverage_arg: dict[str, Any] | None = None
    if coverage_scope is not None or coverage_start is not None or coverage_end is not None:
        coverage_arg = {}
        if coverage_scope is not None:
            coverage_arg["scope"] = coverage_scope
        if coverage_start is not None:
            coverage_arg["start"] = coverage_start
        if coverage_end is not None:
            coverage_arg["end"] = coverage_end

    if reviewed_report:
        try:
            reviewed_payload = json.loads(Path(reviewed_report).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"ERROR: Reviewed report is unreadable: {exc}", file=sys.stderr)
            return 2
        if not isinstance(reviewed_payload, dict):
            print("ERROR: Reviewed report must be a JSON object.", file=sys.stderr)
            return 2
        report_source = reviewed_payload.get("source_sha256")
        report_revision = reviewed_payload.get("canonical_revision")
        if report_revision is None:
            report_revision = reviewed_payload.get("existing_sha256")
        if expected_source_sha256 is None and report_source:
            expected_source_sha256 = str(report_source).strip().lower()
        if expected_canonical_sha256 is None and report_revision is not None:
            expected_canonical_sha256 = str(report_revision).strip().lower()

    existing_target = output_path if publish and output_path else str(PRODUCTION_EVENTS_PATH)
    try:
        result = import_from_source(
            input_path,
            dry_run=not publish,
            source_year=source_year,
            coverage=coverage_arg,
            existing_path=existing_target,
            reviewed_links=reviewed_links,
            approved_changes=approved_changes,
        )
    except (PlannerImportError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    if publish:
        stale_errors: list[str] = []
        if expected_source_sha256 and expected_source_sha256 != result.get("source_sha256"):
            stale_errors.append(
                "Planner source fingerprint does not match the reviewed proposal."
            )
        current_revision = result.get("existing_sha256") or ""
        if expected_canonical_sha256 is not None and expected_canonical_sha256 != current_revision:
            stale_errors.append(
                "Canonical revision changed after review; stale approval blocked."
            )
        if stale_errors:
            for error in stale_errors:
                print(f"ERROR: {error}", file=sys.stderr)
            print("Publish rejected. No files were written.", file=sys.stderr)
            return 2
        errors = validate_publish_request(
            input_path or CSV_PATH, output_path, approval_ref, confirm_approved, result
        )
        if errors:
            for error in errors:
                print(f"ERROR: {error}", file=sys.stderr)
            print("Publish rejected. No files were written.", file=sys.stderr)
            return 2
        return _publish(
            result,
            Path(output_path),
            approval_ref.strip(),
            expected_source_sha256=expected_source_sha256,
            expected_canonical_sha256=expected_canonical_sha256,
        )

    print_classification_summary(result)
    _write_json(Path(report_output) if report_output else STAGING_DIR / "import_report.json", result)
    _write_json(
        Path(staged_output) if staged_output else STAGING_DIR / "events.json",
        {
            "coverage": result.get("coverage"),
            "source_sha256": result.get("source_sha256"),
            "canonical_revision": result.get("canonical_revision"),
            "events": result.get("proposed_events", result["valid"]),
        },
    )
    print("\nDry-run complete. Live events.json was not modified.")
    return 0
