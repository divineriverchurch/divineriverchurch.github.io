#!/usr/bin/env python3
"""Trigger a Cloudflare Pages deploy hook without printing the secret URL."""
from __future__ import annotations

import os
import sys
import urllib.error
import urllib.request


def trigger_deploy_hook(url: str, timeout: float = 20.0) -> int:
    request = urllib.request.Request(url, data=b"", method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = response.status
    except urllib.error.HTTPError as exc:
        print(
            f"Cloudflare deploy hook: failed (HTTP {exc.code}). "
            "The previous live site is preserved.",
            file=sys.stderr,
        )
        return 1
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = type(exc).__name__
        print(
            f"Cloudflare deploy hook: failed (network error: {reason}). "
            "The previous live site is preserved.",
            file=sys.stderr,
        )
        return 1
    if 200 <= status < 300:
        print(
            f"Cloudflare deploy hook: accepted (HTTP {status}) - verify "
            "deployment status in Cloudflare Pages (hook acceptance alone "
            "does not confirm build completion)."
        )
        return 0
    print(
        f"Cloudflare deploy hook: failed (HTTP {status}). "
        "The previous live site is preserved.",
        file=sys.stderr,
    )
    return 1


def main() -> int:
    url = os.environ.get("CLOUDFLARE_DEPLOY_HOOK_URL", "").strip()
    if not url:
        print("Cloudflare deploy hook: skipped (not configured)")
        return 0
    return trigger_deploy_hook(url)


if __name__ == "__main__":
    raise SystemExit(main())
