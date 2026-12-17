import sys
with open('build.py', 'r') as f:
    c = f.read()

insert_after = '# ============================================================'
if insert_after in c:
    new_function = """
# ============================================================
# EVENT POLICY LOADING (WP2)
# ============================================================

EVENT_POLICY_PATH = DATA_DIR / "event_policy.json"


def load_event_policy() -> dict[str, Any]:
    """Load event policy configuration."""
    if not EVENT_POLICY_PATH.exists():
        return {
            "default_publish_lead_months": 2,
            "archive_look_back_months": None,
            "timezone": "Africa/Kampala",
        }
    with open(EVENT_POLICY_PATH, "r", encoding="utf-8") as f:
        return json.load(f)

"""
    # Only insert once (the PATHS section marker appears once)
    count = c.count(insert_after)
    if count >= 1:
        # Insert after first occurrence
        c = c.replace(insert_after, insert_after + new_functions, 1)
        with open('build.py', 'w') as f:
            f.write(c)
        print('load_event_policy added')
    else:
        print('Insert point not found')
else:
    print('Insert point not found')
