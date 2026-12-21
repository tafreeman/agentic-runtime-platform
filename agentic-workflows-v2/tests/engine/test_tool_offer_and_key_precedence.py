"""Approval-gated tools are not offered when nothing can approve them.

Also pins the prompt line that makes the step's required artifact keys
win over the artifact names in a persona's examples.
"""

from __future__ import annotations

import pytest

from agentic_v2.engine.prompt_assembly import build_system_prompt
from agentic_v2.engine.tool_execution import build_tool_contracts
from agentic_v2.governance.approval import (
    get_approval_provider,
    set_approval_provider,
    tool_requires_approval,
)
from agentic_v2.models.router import ModelTier
from agentic_v2.tools import get_registry

_TOP_TIER = max(ModelTier, key=lambda t: t.value)


def _gated_names() -> set[str]:
    return {
        tool.name
        for tool in get_registry().list_tools()
        if tool.tier <= _TOP_TIER.value and tool_requires_approval(tool, tool.name)
    }


@pytest.fixture
def no_provider():
    set_approval_provider(None)
    assert get_approval_provider() is None


def test_registry_has_gated_tools() -> None:
    # Guard: the tests below mean nothing if no tool is gated.
    assert _gated_names()


def test_implicit_tool_list_drops_gated_tools_without_provider(no_provider) -> None:
    _, bound, _ = build_tool_contracts(_TOP_TIER, None)
    assert bound, "ungated tools are still offered"
    assert not (_gated_names() & set(bound))


def test_implicit_tool_list_keeps_gated_tools_with_provider(
    auto_approve_tools,
) -> None:
    _, bound, _ = build_tool_contracts(_TOP_TIER, None)
    assert _gated_names() <= set(bound)


def test_explicit_tool_list_is_never_filtered(no_provider) -> None:
    gated = sorted(_gated_names())[:2]
    _, bound, _ = build_tool_contracts(_TOP_TIER, gated)
    assert set(bound) == set(gated)


def _prompt(keys: list[str] | None) -> str:
    return build_system_prompt(
        agent_name="tier2_reviewer",
        description="Review the code.",
        all_vars={},
        expected_output_keys=keys,
        bound_tool_names=[],
        persona_prompt="<<<ARTIFACT review_report>>> example",
    )


def test_required_keys_take_precedence_over_persona_examples() -> None:
    prompt = _prompt(["review"])
    assert "blocks for: review." in prompt
    assert "take precedence over any artifact name in the examples" in prompt
    # The rule sits after the persona, so it is read last.
    assert prompt.index("take precedence") > prompt.index("review_report")


def test_no_precedence_line_without_required_keys() -> None:
    assert "take precedence" not in _prompt(None)


def test_workflow_tool_names_reach_the_native_tool_of_the_same_purpose() -> None:
    """``search_files`` and ``code_analyze`` were skipped as unknown."""
    _schemas, bound, _choice = build_tool_contracts(
        ModelTier.TIER_2, ["file_read", "search_files", "grep", "code_analyze"]
    )
    assert sorted(bound) == ["code_analysis", "file_read", "grep"]
