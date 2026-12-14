"""Backfilling ``model_used`` on old run records from the workflow config.

The backfill reads a step's ``model_override`` from the current workflow
definition. It must resolve ``env:`` references by the same rules as a run,
so it can never put a server secret, or the literal reference, into a run
record that the API returns.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from agentic_v2.server.routes import runs


def _backfill(model_override: str) -> dict[str, Any]:
    step: dict[str, Any] = {"step_name": "review", "tier": 2}
    steps_cfg = {"review": SimpleNamespace(model_override=model_override)}
    runs._infer_step_model(step, steps_cfg)
    return step


def test_backfill_resolves_a_model_named_variable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("REVIEW_MODEL", "ollama:qwen3:8b")

    step = _backfill("env:REVIEW_MODEL|gh:openai/gpt-4o")

    assert step["model_used"] == "ollama:qwen3:8b"
    assert step["metadata"]["model_inferred"] is True


@pytest.mark.parametrize(
    "override", ["env:SERVICE_SECRET_KEY", "env:SERVICE_SECRET_KEY|gh:openai/gpt-4o"]
)
def test_backfill_never_copies_a_secret_into_the_run_record(
    monkeypatch: pytest.MonkeyPatch, override: str
) -> None:
    monkeypatch.setenv(
        "SERVICE_SECRET_KEY", "sk-live-backfill-12345"  # pragma: allowlist secret
    )

    step = _backfill(override)

    assert "sk-live-backfill-12345" not in repr(step)
    assert "model_used" not in step


def test_backfill_skips_an_unset_variable_instead_of_storing_the_reference(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("UNSET_REVIEW_MODEL", raising=False)

    step = _backfill("env:UNSET_REVIEW_MODEL")

    assert "model_used" not in step


def test_backfill_skips_an_optional_override_that_is_unset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("UNSET_REVIEW_MODEL", raising=False)

    step = _backfill("env:UNSET_REVIEW_MODEL|")

    assert "model_used" not in step
