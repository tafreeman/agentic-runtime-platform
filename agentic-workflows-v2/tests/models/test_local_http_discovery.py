"""Unit tests for shared local HTTP discovery helpers."""

from __future__ import annotations

import logging
from typing import Any

import pytest

from agentic_v2.models._local_http_discovery import (
    iter_model_entries,
    probe_json,
    resolve_base_url,
)


class _FakeResponse:
    def __init__(self, payload: Any, *, raise_error: Exception | None = None) -> None:
        self._payload = payload
        self._raise_error = raise_error

    def raise_for_status(self) -> None:
        if self._raise_error is not None:
            raise self._raise_error

    def json(self) -> Any:
        return self._payload


@pytest.mark.unit
def test_resolve_base_url_uses_default_and_strips_trailing_slash(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("TEST_LOCAL_PROBE_URL", raising=False)
    assert (
        resolve_base_url("TEST_LOCAL_PROBE_URL", "http://127.0.0.1:8080/")
        == "http://127.0.0.1:8080"
    )

    monkeypatch.setenv("TEST_LOCAL_PROBE_URL", "http://localhost:9999///")
    assert (
        resolve_base_url("TEST_LOCAL_PROBE_URL", "http://127.0.0.1:8080")
        == "http://localhost:9999"
    )


@pytest.mark.unit
def test_probe_json_returns_dict_and_forwards_timeout() -> None:
    seen_calls: list[tuple[str, float]] = []

    def _fake_get(url: str, *, timeout: float) -> _FakeResponse:
        seen_calls.append((url, timeout))
        return _FakeResponse({"data": []})

    result = probe_json(
        "http://localhost:1234/v1/models",
        provider_label="TestProvider",
        timeout=3.5,
        http_get=_fake_get,
    )
    assert result == {"data": []}
    assert seen_calls == [("http://localhost:1234/v1/models", 3.5)]


@pytest.mark.unit
def test_probe_json_returns_none_for_non_dict_payload() -> None:
    result = probe_json(
        "http://localhost:1234/v1/models",
        provider_label="TestProvider",
        timeout=5.0,
        http_get=lambda _url, timeout: _FakeResponse(["not-a-dict"]),
    )
    assert result is None


@pytest.mark.unit
def test_probe_json_logs_debug_and_returns_none_on_error(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def _failing_get(_url: str, *, timeout: float) -> _FakeResponse:
        return _FakeResponse({}, raise_error=RuntimeError("boom"))

    with caplog.at_level(logging.DEBUG):
        result = probe_json(
            "http://localhost:1234/v1/models",
            provider_label="SampleRuntime",
            timeout=5.0,
            http_get=_failing_get,
        )

    assert result is None
    assert "SampleRuntime probe failed for http://localhost:1234/v1/models: boom" in (
        caplog.text
    )


@pytest.mark.unit
def test_iter_model_entries_extracts_normalizes_and_deduplicates() -> None:
    payload = {
        "models": [
            "skip-non-dict",
            {"id": "", "name": "alpha"},
            {"id": 123, "name": "beta"},
            {"id": "demo:alpha"},  # already prefixed duplicate of alpha
            {"name": ""},  # empty
            {"alias": "gamma", "extra": True},
        ]
    }
    entries = list(
        iter_model_entries(payload, prefix="demo:", id_keys=("id", "name", "alias"))
    )
    assert entries == [
        ("demo:alpha", "alpha", {"id": "", "name": "alpha"}),
        ("demo:beta", "beta", {"id": 123, "name": "beta"}),
        ("demo:gamma", "gamma", {"alias": "gamma", "extra": True}),
    ]


@pytest.mark.unit
def test_iter_model_entries_ignores_non_list_container() -> None:
    assert (
        list(iter_model_entries({"data": "invalid"}, prefix="p:", id_keys=("id",)))
        == []
    )
