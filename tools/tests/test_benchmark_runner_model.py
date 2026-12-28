"""The benchmark runner needs a named model before it runs anything."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from tools.agents.benchmarks import runner, runner_commands


@pytest.fixture
def runs(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """Collect the configurations that reach ``run_benchmark``."""
    started: list[Any] = []

    def record(config: Any) -> dict[str, Any]:
        started.append(config)
        return {}

    monkeypatch.setattr(runner, "run_benchmark", record)
    monkeypatch.setattr(runner_commands, "run_benchmark", record)
    # Preset overrides are applied in place, so give each test its own preset.
    preset = replace(runner.PRESET_CONFIGS["quick-test"])
    monkeypatch.setitem(runner.PRESET_CONFIGS, "quick-test", preset)
    return started


def _run_cli(monkeypatch: pytest.MonkeyPatch, *args: str) -> None:
    monkeypatch.setattr("sys.argv", ["runner", *args])
    runner.main()


@pytest.mark.parametrize(
    "selection", [["--benchmark", "humaneval"], ["--preset", "quick-test"]]
)
def test_run_without_a_model_stops_with_an_error(
    selection: list[str],
    runs: list[Any],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _run_cli(monkeypatch, *selection)

    assert runs == []
    assert "No model given" in capsys.readouterr().out


@pytest.mark.parametrize(
    "selection", [["--benchmark", "humaneval"], ["--preset", "quick-test"]]
)
def test_run_uses_the_named_model(
    selection: list[str], runs: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    _run_cli(monkeypatch, *selection, "--model", "ollama:test")

    assert [config.model for config in runs] == ["ollama:test"]
