with open('build.py', 'r') as f:
    c = f.read()

# Add load_event_policy after the load_json function definition
# Find: def load_json(filename: str) -> dict[str, Any]:
# And insert after its closing:
#     return data

marker = "    return data\n"
if marker in c:
    new_func = '''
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

'''
    c = c.replace(marker, marker + new_func, 1)
    with open('build.py', 'w') as f:
        f.write(c)
    print('Added load_event_policy')
else:
    print('Marker not found')
