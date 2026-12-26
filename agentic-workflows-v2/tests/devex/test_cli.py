"""The ``agentic devex`` commands: what they print and how they exit."""

from __future__ import annotations

import socket
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from agentic_v2.devex import cli

VALID = """
name: demo
steps:
  - name: one
    agent: tier1_researcher
    description: Does a thing
    outputs: [result]
"""


def _run(*args: str) -> tuple[int, str]:
    result = CliRunner().invoke(cli.devex_app, args)
    return result.exit_code, result.output


def test_port_guard_exits_1_when_a_port_is_taken() -> None:
    with socket.socket() as taken, socket.socket() as other:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        other.bind(("127.0.0.1", 0))
        free = other.getsockname()[1]
        other.close()
        ports = ("--frontend-port", str(free))
        busy = str(taken.getsockname()[1])
        code, output = _run("port-guard", "--backend-port", busy, *ports)
        assert (code, "Port conflict" in output) == (1, True)
    code, output = _run("port-guard", "--backend-port", busy, *ports)
    assert (code, "All ports free" in output) == (0, True)


def test_workflow_linter_takes_a_file_or_a_name(tmp_path: Path) -> None:
    good, bad = tmp_path / "good.yaml", tmp_path / "bad.yaml"
    good.write_text(VALID)
    bad.write_text(VALID + "    depends_on: [missing]\n")
    assert _run("workflow-linter", str(good))[0] == 0
    code, output = _run("workflow-linter", str(bad))
    assert code == 1
    assert "1 violation(s) found" in output and "missing" in output
    assert _run("workflow-linter", "code_review")[0] == 0
    assert _run("workflow-linter", "no_such_workflow")[0] == 1


@pytest.mark.parametrize("passed", [True, False])
def test_workspace_runner_passes_its_options_on(
    passed: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(cli, "run_all", lambda **kw: calls.append(kw) or passed)
    package = cli._PACKAGE_NAMES[0]
    code, _ = _run("workspace-test-runner", "--coverage", "--package", package)
    assert code == (0 if passed else 1)
    assert calls == [
        {"skip_integration": True, "coverage": True, "package_filter": package}
    ]


def test_workspace_runner_refuses_an_unknown_package() -> None:
    code, output = _run("workspace-test-runner", "--package", "nope")
    assert (code, "Unknown package 'nope'" in output) == (1, True)
