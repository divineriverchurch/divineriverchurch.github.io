with open('build.py', 'r') as f:
    c = f.read()

# Add _resolve_build_now after load_event_policy
marker = 'def load_event_policy() -> dict[str, Any]:'
if marker in c:
    new_func = '''

def _resolve_build_now() -> datetime:
    """Resolve the build clock: BUILD_NOW env var or now() in Kampala tz."""
    build_now_str = os.getenv("BUILD_NOW")
    if build_now_str:
        try:
            return datetime.fromisoformat(build_now_str)
        except (ValueError, TypeError):
            pass
    return datetime.now(ZoneInfo("Africa/Kampala"))

'''
    c = c.replace(marker, marker + new_func, 1)
    with open('build.py', 'w') as f:
        f.write(c)
    print('_resolve_build_now added')
else:
    print('Marker not found')
