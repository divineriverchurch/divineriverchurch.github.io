#!/usr/bin/env python3
from __future__ import annotations

import contextlib
import http.server
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import scripts.trigger_deploy_hook as hook

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SECRET_PATH = "SECRET-HOOK-TOKEN-9X"


@contextlib.contextmanager
def mock_server(status: int):
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            self.send_response(status)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/{SECRET_PATH}"
    finally:
        server.shutdown()
        thread.join(timeout=5)


def test_task7_missing_hook_reports_skip(monkeypatch, capsys):
    monkeypatch.delenv("CLOUDFLARE_DEPLOY_HOOK_URL", raising=False)
    assert hook.main() == 0
    assert "skipped (not configured)" in capsys.readouterr().out


def test_task7_hook_acceptance_disclaims_build_completion(
    monkeypatch, capsys
):
    with mock_server(200) as url:
        monkeypatch.setenv("CLOUDFLARE_DEPLOY_HOOK_URL", url)
        assert hook.main() == 0
        out = capsys.readouterr()
        assert "accepted (HTTP 200)" in out.out
        assert "does not confirm build completion" in out.out
        assert SECRET_PATH not in out.out
        assert SECRET_PATH not in out.err


def test_task7_hook_failure_is_sanitized(monkeypatch, capsys):
    with mock_server(500) as url:
        monkeypatch.setenv("CLOUDFLARE_DEPLOY_HOOK_URL", url)
        assert hook.main() == 1
        out = capsys.readouterr()
        assert "failed (HTTP 500)" in out.err
        assert SECRET_PATH not in out.out
        assert SECRET_PATH not in out.err


def test_task7_hook_network_failure_is_sanitized(monkeypatch, capsys):
    monkeypatch.setenv(
        "CLOUDFLARE_DEPLOY_HOOK_URL", f"http://127.0.0.1:1/{SECRET_PATH}"
    )
    assert hook.trigger_deploy_hook(
        "http://127.0.0.1:1/" + SECRET_PATH, timeout=1
    ) == 1
    out = capsys.readouterr()
    assert "network error" in out.err
    assert SECRET_PATH not in out.out
    assert SECRET_PATH not in out.err


def test_task7_refresh_workflow_is_guarded_and_secret_safe():
    yaml = pytest.importorskip("yaml")
    path = PROJECT_ROOT / ".github" / "workflows" / "event-lifecycle-refresh.yml"
    text = path.read_text(encoding="utf-8")
    workflow = yaml.safe_load(text)

    triggers = workflow.get("on", workflow.get(True))
    assert "schedule" in triggers
    assert "workflow_dispatch" in triggers
    assert workflow["concurrency"]["cancel-in-progress"] is False
    assert "refs/heads/main" in text
    assert "scripts/trigger_deploy_hook.py" in text
    assert "git commit" not in text
    assert "git push" not in text
    assert "CLOUDFLARE_DEPLOY_HOOK_URL" in text
    assert "echo $CLOUDFLARE_DEPLOY_HOOK_URL" not in text
    assert "GITHUB_STEP_SUMMARY" in text
