#!/usr/bin/env python3
"""Generate Stage 1 test fixture data for events_2026.csv and events_2026.json."""
import json
import csv
import hashlib
from datetime import date, timedelta


def generate_test_rows():
    """Generate 145 test event rows as strict test fixtures."""
    rows = []
    base_date = date(2026, 1, 1)

    for i in range(145):
        day_offset = i * 3
        current_date = base_date + timedelta(days=day_offset)

        event_type = i % 10

        if event_type == 0:
            title = f"Special Event {i+1}"
            activity = "Worship Service"
            start = "10:00"
            end = "12:00"
            venue = f"Church Hall {i+1}"
            summary = f"Community worship and fellowship event {i+1}"
        elif event_type == 1:
            title = f"Bible Study {i+1}"
            activity = "Small Group"
            start = "19:00"
            end = "20:30"
            venue = "Room A"
            summary = "Weekly bible study discussion"
        elif event_type == 2:
            title = f"Prayer Meeting {i+1}"
            activity = "Prayer"
            start = "18:30"
            end = "19:30"
            venue = "Sanctuary"
            summary = "Corporate prayer session"
        elif event_type == 3:
            title = f"Youth Group {i+1}"
            activity = "Youth Activity"
            start = "17:00"
            end = "19:00"
            venue = "Youth Room"
            summary = "Youth group gathering"
        elif event_type == 4:
            title = f"Women's Fellowship {i+1}"
            activity = "Fellowship"
            start = "14:00"
            end = "16:00"
            venue = "Ladies Lounge"
            summary = "Women's fellowship meeting"
        elif event_type == 5:
            title = f"Men's Breakfast {i+1}"
            activity = "Meal"
            start = "08:00"
            end = "09:30"
            venue = "Dining Hall"
            summary = "Monthly men's breakfast"
        elif event_type == 6:
            title = f"Community Outreach {i+1}"
            activity = "Outreach"
            start = "09:00"
            end = "15:00"
            venue = "Community Center"
            summary = "Community service project"
        elif event_type == 7:
            title = f"Music Practice {i+1}"
            activity = "Rehearsal"
            start = "16:00"
            end = "18:00"
            venue = "Music Suite"
            summary = "Choir rehearsal"
        elif event_type == 8:
            title = f"Seminar {i+1}"
            activity = "Education"
            start = "09:00"
            end = "12:00"
            venue = "Conference Room"
            summary = "Teaching seminar"
        else:
            title = f"Focus Group {i+1}"
            activity = "Discussion"
            start = "19:30"
            end = "21:00"
            venue = "Small Room"
            summary = "Focus group discussion"

        # end_date >= date is mandatory
        end_date = current_date.isoformat()

        has_poster = event_type not in [2, 5]
        has_summary = event_type not in [5, 8]

        row = {
            "id": f"test-event-{i+1:03d}",
            "title": title,
            "activity": activity,
            "date": current_date.isoformat(),
            "end_date": end_date,
            "start_time": start if event_type not in [1, 6] else None,
            "end_time": end if event_type not in [1, 6] else None,
            "venue": venue if event_type not in [6, 7] else None,
            "venue_short": venue[:20] if venue else None,
            "summary": summary if has_summary else None,
            "poster": f"poster{i+1}.jpg" if has_poster else None,
            "featuring": [f"Team {(i%5)+1}"] if event_type not in [5, 8] else None,
            "sessions": [
                {"day": "Monday", "start": "18:00", "end": "20:00"}
            ]
            if event_type not in [5]
            else None,
            "videos": []
            if event_type not in [1, 6]
            else None,
            "admission": "Free" if event_type not in [5] else None,
            "published": False,
            "sort_order": i + 1,
            "source_year": 2026,
            "source_hash": hashlib.sha256(
                f"test-event-data-{i+1}".encode()
            ).hexdigest()[:16],
            "source_ref": f"events_2026_row_{i+1}",
        }
        rows.append(row)

    return rows


def write_files(rows):
    """Write CSV and JSON fixture files."""
    # Write CSV
    with open("src/data/events_2026.csv", "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)

    # Write JSON fixture
    with open("src/data/events_2026.json", "w") as f:
        json.dump({"events": rows}, f, indent=2)

    print(f"Generated {len(rows)} test event rows")
    print("CSV: src/data/events_2026.csv")
    print("JSON: src/data/events_2026.json")


if __name__ == "__main__":
    rows = generate_test_rows()
    write_files(rows)