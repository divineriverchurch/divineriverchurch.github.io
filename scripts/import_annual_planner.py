#!/usr/bin/env python3
"""Stage and validate annual planner JSON/CSV without touching live events."""
from __future__ import annotations

import csv
import hashlib
import json
import re
import sys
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


def _read_rows(source_path: Path, source_year: int | None):
    raw = source_path.read_bytes()
    digest = sha256_hash(raw)
    declared_year = None
    declared_count = None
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
    return rows, year, declared_count, digest


def import_from_source(
    source_path: Path | str | None = None,
    dry_run: bool = True,
    source_year: int | None = None,
) -> dict[str, Any]:
    path = Path(source_path) if source_path is not None else CSV_PATH
    if not path.is_file():
        raise PlannerImportError(f"Planner source not found: {path}")
    rows, year, declared_count, digest = _read_rows(path, source_year)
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
        except (ValueError, TypeError):
            invalid_dates.append((index, errors))
            continue

        stable_id = make_stable_id(record)
        if stable_id in collisions:
            collisions[stable_id].append(index)
        else:
            collisions[stable_id] = [index]
            record["id"] = stable_id
            if record.get("parent_event_id") or record.get("session_of"):
                classification = "session"
            elif record.get("recurrence") or record.get("recurrence_type"):
                classification = "recurring_programme"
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

    return {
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
        "collisions": {key: value for key, value in collisions.items() if len(value) > 1},
        "classification_counts": classifications,
        "source_hashes_count": len(source_hashes),
        "dry_run": dry_run,
    }


def import_from_csv(
    dry_run: bool = True,
    csv_path: Path | str | None = None,
    source_year: int | None = None,
) -> dict[str, Any]:
    return import_from_source(csv_path, dry_run=dry_run, source_year=source_year)


def import_from_json(
    dry_run: bool = True,
    json_path: Path | str | None = None,
    source_year: int | None = None,
) -> dict[str, Any]:
    return import_from_source(
        json_path if json_path is not None else JSON_PATH,
        dry_run=dry_run,
        source_year=source_year,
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
    print(f"Unknown field rows:     {len(result['unknown_fields'])}")
    if result["declared_count"] is not None:
        print(f"Declared count:         {result['declared_count']}")
    print(f"Count mismatch:         {result['count_mismatch']}")
    print(f"Test fixture:           {result['is_test_fixture']}")
    print(f"Classifications:        {result['classification_counts']}")
    collision_count = sum(len(indices) for indices in result["collisions"].values())
    print(f"Collisions (dup IDs):   {collision_count}")
    for label, rows in (("Missing mandatory", result["missing_mandatory"]), ("Invalid/bad dates", result["invalid_dates"])):
        if rows:
            print(f"\n--- {label} ---")
            for index, fields in rows[:10]:
                print(f"  Row {index + 1}: {', '.join(fields)}")
    if result["collisions"]:
        print("\n--- ID collisions (same date+activity) ---")
        for stable_id, indices in list(result["collisions"].items())[:10]:
            print(f"  ID '{stable_id}': rows {indices[:3]}")


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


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
    return errors


def _publish(result: dict[str, Any], output_path: Path, approval_ref: str) -> int:
    output = Path(output_path)
    if output.exists():
        try:
            existing = json.loads(output.read_text(encoding="utf-8")).get("events", [])
        except (OSError, json.JSONDecodeError) as exc:
            print(f"ERROR: Existing events file is unreadable: {exc}", file=sys.stderr)
            return 1
    else:
        existing = []
    by_id = {event.get("id"): event for event in existing if isinstance(event, dict)}
    added = 0
    for record in result["valid"]:
        item = dict(record)
        item.update(
            {
                "approval_ref": approval_ref,
                "approved_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                "review_status": "approved",
                "editorial": "approved",
                "published": True,
            }
        )
        current = by_id.get(item["id"])
        if current is not None:
            if current.get("source_sha256") != item["source_sha256"]:
                print(f"ERROR: ID conflict for {item['id']}; no data written.", file=sys.stderr)
                return 1
            continue
        existing.append(item)
        by_id[item["id"]] = item
        added += 1
    _write_json(output, {"events": existing})
    print(f"Published {added} reviewed events to: {output}")
    return 0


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

    i = 0
    while i < len(args):
        arg = args[i]
        if arg in ("--input", "--output", "--staged-output", "--report-output", "--approval-ref", "--source-year"):
            if i + 1 >= len(args) or not args[i + 1].strip():
                print(f"ERROR: {arg} requires a value.", file=sys.stderr)
                return 2
            value = args[i + 1]
            if arg == "--input":
                input_path = value
            elif arg == "--output":
                output_path = value
            elif arg == "--staged-output":
                staged_output = value
            elif arg == "--report-output":
                report_output = value
            elif arg == "--approval-ref":
                approval_ref = value
            else:
                try:
                    source_year = int(value)
                except ValueError:
                    print("ERROR: --source-year must be an integer.", file=sys.stderr)
                    return 2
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

    try:
        result = import_from_source(input_path, dry_run=not publish, source_year=source_year)
    except (PlannerImportError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    if publish:
        errors = validate_publish_request(
            input_path or CSV_PATH, output_path, approval_ref, confirm_approved, result
        )
        if errors:
            for error in errors:
                print(f"ERROR: {error}", file=sys.stderr)
            print("Publish rejected. No files were written.", file=sys.stderr)
            return 2
        return _publish(result, Path(output_path), approval_ref.strip())

    print_classification_summary(result)
    _write_json(Path(report_output) if report_output else STAGING_DIR / "import_report.json", result)
    _write_json(
        Path(staged_output) if staged_output else STAGING_DIR / "events.json",
        {"events": result["valid"]},
    )
    print("\nDry-run complete. Live events.json was not modified.")
    return 0
