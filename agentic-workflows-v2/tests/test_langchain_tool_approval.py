"""Approval gate on the LangChain-native ``@tool`` functions.

The default engine hands these functions to its agents, so every one of them has
to honour the same approval triggers as the native ``BaseTool`` system: the
tool's own high-impact flag, the global override, and the per-name list.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from agentic_v2.governance.approval import (
    ApprovalDecision,
    ApprovalRequest,
    CallbackApprovalProvider,
    set_approval_provider,
)
from agentic_v2.langchain import tools as lc_tools
from agentic_v2.settings import get_settings

_ARGS: dict[str, dict[str, Any]] = {
    "file_read": {"path": "a.txt"},
    "file_write": {"path": "b.txt", "content": "x"},
    "file_list": {"directory": "."},
    "code_analyze": {"code": "x = 1"},
    "shell_run": {"command": "echo hi"},
    "search_files": {"directory": ".", "query": "x"},
    "web_search": {"query": "x"},
    "context_store": {"key": "k", "value": "v"},
    "http_get": {"url": "https://example.com"},
}
_HIGH_IMPACT = {"file_write", "shell_run"}


@pytest.fixture(autouse=True)
def sandbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Keep every tool inside ``tmp_path``, offline, with no provider."""

    def _no_network(*_args: Any, **_kwargs: Any) -> Any:
        raise ValueError("network disabled in this test")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AGENTIC_FILE_BASE_DIR", str(tmp_path))
    monkeypatch.delenv("AGENTIC_REQUIRE_TOOL_APPROVAL", raising=False)
    monkeypatch.delenv("AGENTIC_APPROVAL_REQUIRED_TOOLS", raising=False)
    monkeypatch.setattr(lc_tools, "_http_get_with_redirect_guard", _no_network)
    (tmp_path / "a.txt").write_text("hello", encoding="utf-8")
    get_settings.cache_clear()
    set_approval_provider(None)
    yield tmp_path
    set_approval_provider(None)
    get_settings.cache_clear()


def _require(monkeypatch: pytest.MonkeyPatch, name: str, value: str) -> None:
    monkeypatch.setenv(name, value)
    get_settings.cache_clear()


def test_every_tool_has_sample_arguments() -> None:
    """A new tool must be added here, so it cannot skip the gate tests."""
    assert {t.name for t in lc_tools.ALL_TOOLS} == set(_ARGS)


@pytest.mark.parametrize("name", sorted(_ARGS))
def test_global_override_gates_every_tool(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _require(monkeypatch, "AGENTIC_REQUIRE_TOOL_APPROVAL", "1")
    tool = lc_tools.get_tools_by_name([name])[0]

    result = tool.invoke(_ARGS[name])

    assert result.startswith(f"ERROR: Tool '{name}' requires approval")


@pytest.mark.parametrize("name", sorted(set(_ARGS) - _HIGH_IMPACT))
def test_listed_tool_is_gated(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    _require(monkeypatch, "AGENTIC_APPROVAL_REQUIRED_TOOLS", name)
    tool = lc_tools.get_tools_by_name([name])[0]

    result = tool.invoke(_ARGS[name])

    assert result.startswith(f"ERROR: Tool '{name}' requires approval")


@pytest.mark.parametrize("name", sorted(_HIGH_IMPACT))
def test_high_impact_tool_is_gated_by_default(name: str) -> None:
    tool = lc_tools.get_tools_by_name([name])[0]

    result = tool.invoke(_ARGS[name])

    assert result.startswith(f"ERROR: Tool '{name}' requires approval")


def test_read_only_tool_runs_without_a_provider_by_default() -> None:
    assert lc_tools.file_read.invoke({"path": "a.txt"}) == "hello"


def test_provider_sees_the_call_and_can_allow_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[ApprovalRequest] = []

    def _approve(request: ApprovalRequest) -> ApprovalDecision:
        seen.append(request)
        return ApprovalDecision.APPROVED

    set_approval_provider(CallbackApprovalProvider(_approve))
    _require(monkeypatch, "AGENTIC_APPROVAL_REQUIRED_TOOLS", "file_read")

    assert lc_tools.file_read.invoke({"path": "a.txt"}) == "hello"
    assert [(r.tool_name, r.tool_args) for r in seen] == [
        ("file_read", {"path": "a.txt"})
    ]


def test_direct_func_call_is_gated(monkeypatch: pytest.MonkeyPatch) -> None:
    _require(monkeypatch, "AGENTIC_REQUIRE_TOOL_APPROVAL", "1")

    result = lc_tools.file_read.func("a.txt")

    assert result.startswith("ERROR: Tool 'file_read' requires approval")
