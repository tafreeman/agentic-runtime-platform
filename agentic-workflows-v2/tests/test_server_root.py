"""Root-page behavior with and without a built dashboard."""

from __future__ import annotations

from importlib import import_module
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests._server_test_helpers import make_configured_app


def test_api_root_without_dashboard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An API-only checkout serves useful links and keeps unknown paths at 404."""
    app_module = import_module("agentic_v2.server.app")
    monkeypatch.setattr(app_module, "UI_DIST_DIR", tmp_path / "missing")
    client = TestClient(make_configured_app())

    response = client.get("/")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert 'href="/docs"' in response.text
    assert 'href="/api/health"' in response.text
    assert 'href="http://127.0.0.1:5173"' in response.text
    assert client.get("/api/health").json()["status"] == "ok"
    assert client.get("/unknown").status_code == 404
    assert "/" not in client.get("/openapi.json").json()["paths"]


def test_api_root_with_dashboard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A built dashboard still owns the root while API routes retain priority."""
    app_module = import_module("agentic_v2.server.app")
    spa_module = import_module("agentic_v2.server.spa")
    (tmp_path / "assets").mkdir()
    html = "<!doctype html><title>Built dashboard</title>"
    (tmp_path / "index.html").write_text(html, encoding="utf-8")
    monkeypatch.setattr(app_module, "UI_DIST_DIR", tmp_path)
    monkeypatch.setattr(spa_module, "UI_DIST_DIR", tmp_path)
    monkeypatch.setattr(spa_module, "UI_DIST_DIR_RESOLVED", tmp_path.resolve())
    client = TestClient(make_configured_app())

    assert client.get("/").text == html
    assert client.get("/workflows").text == html
    assert client.get("/api/health").json()["status"] == "ok"
