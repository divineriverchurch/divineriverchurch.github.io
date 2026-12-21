#!/usr/bin/env python3
from __future__ import annotations

import csv
import hashlib
import json
import os
import sys
from datetime import date
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = PROJECT_ROOT / "src" / "data"
CSV_PATH = DATA_DIR / "events_2026.csv"
STAGING_DIR = DATA_DIR / "staging"
REPORT_PATH = STAGING_DIR / "import_report.json"
STAGED_EVENTS_PATH = STAGING_DIR / "events.json"
PRODUCTION_EVENTS_PATH = DATA_DIR / "events.json"
FIXTURE_APPROVAL_BYPASS_REFS = {"test", "fixture", "2026"}


def sha256_hash(data: str | bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def make_stable_id(record: dict[str, Any]) -> str:
    base = f"{record.get('date', '')}|{record.get('activity', '')}"
    return sha256_hash(base.encode("utf-8"))[:16]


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
        try:
            date.fromisoformat(date_val)
        except (ValueError, TypeError):
            missing.append("date")
            errors.append(f"date '{date_val}' is not valid ISO")
        # Only check end_date < date when date is valid
        end_date_val = record.get("end_date")
        if not end_date_val:
            missing.append("end_date")
            errors.append("end_date is missing")
        else:
            try:
                end_parsed = date.fromisoformat(end_date_val)
                if end_parsed < date.fromisoformat(date_val):
                    errors.append("end_date < date")
            except (ValueError, TypeError):
                missing.append("end_date")
                errors.append(f"end_date '{end_date_val}' not valid ISO")
    return missing, errors


CSV_PATH = DATA_DIR / "events_2026.csv"
STAGING_DIR = DATA_DIR / "staging"
REPORT_PATH = STAGING_DIR / "import_report.json"
STAGED_EVENTS_PATH = STAGING_DIR / "events.json"


def import_from_csv(
    dry_run: bool = True,
    csv_path: Path | str | None = None,
) -> dict[str, Any]:
    source_path = Path(csv_path) if csv_path is not None else CSV_PATH

    if not source_path.exists():
        print(f"ERROR: CSV not found: {source_path}", file=sys.stderr)
        sys.exit(1)

    with open(source_path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        rows = list(reader)

    total_rows = len(rows)
    valid: list[dict[str, Any]] = []
    missing_mandatory: list[tuple[int, list[str]]] = []
    invalid_dates: list[tuple[int, list[str]]] = []
    collisions: dict[str, list[int]] = {}
    source_hashes: dict[int, str] = {}

    for idx, row in enumerate(rows):
        record: dict[str, Any] = {}
        for k, v in row.items():
            if v == "":
                record[k] = None
            elif v.lower() == "true":
                record[k] = True
            elif v.lower() == "false":
                record[k] = False
            else:
                try:
                    record[k] = int(v)
                except ValueError:
                    try:
                        record[k] = float(v)
                    except ValueError:
                        record[k] = v

        source_hash = sha256_hash(json.dumps(record, sort_keys=True).encode("utf-8"))
        source_hashes[idx] = source_hash
        record["source_hash"] = source_hash
        record["source_year"] = 2026
        record["source_ref"] = f"events_2026_row_{idx+1}"

        missing, errors = validate_mandatory(record)

        if missing:
            missing_mandatory.append((idx, missing))
            continue

        try:
            date_val = date.fromisoformat(record["date"])
            end_val = date.fromisoformat(record["end_date"])
            if end_val < date_val:
                invalid_dates.append((idx, errors))
                continue
        except (ValueError, TypeError):
            invalid_dates.append((idx, errors))
            continue

        stable_id = make_stable_id(record)

        if stable_id in collisions:
            collisions[stable_id].append(idx)
        else:
            collisions[stable_id] = [idx]
            record["id"] = stable_id
            valid.append(record)

    result: dict[str, Any] = {
        "source_path": str(source_path),
        "source_sha256": sha256_hash(source_path.read_bytes()),
        "total_rows": total_rows,
        "valid": valid,
        "missing_mandatory": missing_mandatory,
        "invalid_dates": invalid_dates,
        "collisions": {
            sid: indices
            for sid, indices in collisions.items()
            if len(indices) > 1
        },
        "source_hashes_count": len(source_hashes),
        "dry_run": dry_run,
    }

    return result


def print_classification_summary(result: dict[str, Any]) -> None:
    print(f"\n=== Annual Planner Import Classification ===")
    print(f"Total rows read:        {result['total_rows']}")
    print(f"Valid events:           {len(result['valid'])}")
    print(f"Missing mandatory:      {len(result['missing_mandatory'])}")
    print(f"Invalid dates:          {len(result['invalid_dates'])}")

    collision_count = sum(len(indices) for indices in result["collisions"].values())
    print(f"Collisions (dup IDs):   {collision_count}")

    if result["missing_mandatory"]:
        print("\n--- Missing mandatory fields ---")
        for idx, fields in result["missing_mandatory"][:10]:
            print(f"  Row {idx+1}: {', '.join(fields)}")

    if result["invalid_dates"]:
        print("\n--- Invalid/bad dates ---")
        for idx, errors in result["invalid_dates"][:10]:
            print(f"  Row {idx+1}: {'; '.join(errors)}")

    if result["collisions"]:
        print("\n--- ID collisions (same date+activity) ---")
        for sid, indices in list(result["collisions"].items())[:10]:
            print(f"  ID '{sid}': rows {indices[:3]}{'...' if len(indices) > 3 else ''}")

    print("\n=== DEC-04 FLAG: His Touch 2026 date conflict ===")
    print("His Touch appears with multiple dates in source data.")
    print("Do not silently alter — flag for review before publishing.")


def write_staged_report(result: dict[str, Any], staging_dir: Path) -> None:
    staging_dir.mkdir(parents=True, exist_ok=True)
    report_path = staging_dir / "import_report.json"
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
    print(f"\nReport written to: {report_path}")


def write_staged_events(result: dict[str, Any], staging_dir: Path) -> None:
    staging_dir.mkdir(parents=True, exist_ok=True)
    staged_events_path = staging_dir / "events.json"
    with open(staged_events_path, "w", encoding="utf-8") as f:
        json.dump({"events": result["valid"]}, f, indent=2, ensure_ascii=False)
    print(f"Staged events written to: {staged_events_path}")


def validate_publish_request(
    csv_path: Path | str,
    output_path: Path | str | None,
    approval_ref: str | None,
    confirm_approved: bool,
    result: dict[str, Any],
) -> list[str]:
    errors: list[str] = []
    source_path = Path(csv_path).resolve()
    is_2026_fixture = source_path == CSV_PATH.resolve()

    ref = (approval_ref or "").strip()
    if not ref:
        errors.append(
            "--approval-ref must be a non-empty owner approval reference."
        )
    elif is_2026_fixture and ref.lower() in FIXTURE_APPROVAL_BYPASS_REFS:
        errors.append(
            f"--approval-ref '{ref}' is a fixture bypass, not an owner approval."
        )

    if not confirm_approved:
        errors.append("--confirm-approved is required after owner approval.")

    if output_path is None:
        errors.append("--output is required for --publish.")
    else:
        destination = Path(output_path).resolve()
        if is_2026_fixture and destination == PRODUCTION_EVENTS_PATH.resolve():
            errors.append(
                "The 2026 planner fixture cannot be published to production "
                f"{PRODUCTION_EVENTS_PATH}; supply an explicit fixture-test "
                "output path."
            )
        if not destination.parent.exists():
            errors.append(
                f"Output directory does not exist: {destination.parent}"
            )

    collision_count = sum(
        len(indices)
        for indices in result.get("collisions", {}).values()
    )
    if collision_count:
        errors.append(
            f"Unresolved ID collisions ({collision_count} rows); resolve "
            "before publishing."
        )

    if result.get("missing_mandatory") or result.get("invalid_dates"):
        errors.append(
            "Unverified rows are present (missing mandatory fields or invalid "
            "dates); resolve before publishing."
        )

    return errors


def main() -> int:
    args = sys.argv[1:]

    publish = False
    dry_run_requested = False
    input_path: str | None = None
    output_path: str | None = None
    approval_ref: str | None = None
    confirm_approved = False

    i = 0
    while i < len(args):
        arg = args[i]
        if arg in ("--input", "--output", "--approval-ref"):
            if i + 1 >= len(args) or not args[i + 1].strip():
                print(f"ERROR: {arg} requires a value.", file=sys.stderr)
                return 2
            value = args[i + 1]
            if arg == "--input":
                input_path = value
            elif arg == "--output":
                output_path = value
            else:
                approval_ref = value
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
        print(
            "ERROR: --publish and --dry-run cannot be combined.",
            file=sys.stderr,
        )
        return 2

    if publish:
        result = import_from_csv(dry_run=False, csv_path=input_path)
        errors = validate_publish_request(
            input_path or CSV_PATH,
            output_path,
            approval_ref,
            confirm_approved,
            result,
        )
        if errors:
            for error in errors:
                print(f"ERROR: {error}", file=sys.stderr)
            print("Publish rejected. No files were written.", file=sys.stderr)
            return 2

        destination = Path(output_path)
        events_data = {"events": result["valid"]}
        with open(destination, "w", encoding="utf-8") as f:
            json.dump(events_data, f, indent=2, ensure_ascii=False)

        print(
            f"Published {len(result['valid'])} events to: {destination}"
        )
        return 0

    result = import_from_csv(dry_run=True, csv_path=input_path)
    print_classification_summary(result)
    write_staged_report(result, STAGING_DIR)
    print(f"\nDry-run complete. No files modified beyond staging report.")
    return 0