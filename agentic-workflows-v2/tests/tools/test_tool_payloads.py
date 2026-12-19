"""Pin the tool result payload helpers.

These tests import through ``agentic_v2.engine.tool_execution`` so they pin the
public path callers use, before and after the helpers moved to
``agentic_v2.tools.tool_payloads``.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

from agentic_v2.engine import tool_execution
from agentic_v2.engine.tool_execution import (
    MAX_TOOL_RESULT_CHARS,
    call_id_for,
    serialize_tool_result,
    tool_result_to_payload,
    truncate_tool_result,
)


def test_call_id_for_ignores_dict_key_order() -> None:
    first = call_id_for("read_file", {"path": "a.txt", "mode": "r"})
    second = call_id_for("read_file", {"mode": "r", "path": "a.txt"})
    assert first == second


def test_call_id_for_fixed_value() -> None:
    assert (
        call_id_for("read_file", {"path": "a.txt", "mode": "r"})
        == "tool-386741c30d2edad5"
    )


def test_call_id_for_differs_by_name_and_args() -> None:
    base = call_id_for("read_file", {"path": "a.txt"})
    assert base != call_id_for("write_file", {"path": "a.txt"})
    assert base != call_id_for("read_file", {"path": "b.txt"})


def test_truncate_keeps_text_at_the_limit() -> None:
    text = "x" * MAX_TOOL_RESULT_CHARS
    assert truncate_tool_result(text) == text


def test_truncate_cuts_one_over_the_limit() -> None:
    text = "x" * (MAX_TOOL_RESULT_CHARS + 1)
    out = truncate_tool_result(text)
    assert out == "x" * MAX_TOOL_RESULT_CHARS + "\n[truncated]"


def test_payload_defaults_for_bare_object() -> None:
    assert tool_result_to_payload(SimpleNamespace()) == {
        "success": False,
        "data": None,
        "error": None,
        "metadata": {},
        "execution_time_ms": 0.0,
        "tool_name": "",
    }


def test_serialize_uses_default_str_for_non_json_values() -> None:
    result = SimpleNamespace(success=True, data={"v": {1, 2}}, tool_name="t")
    decoded = json.loads(serialize_tool_result(result))
    assert decoded["data"]["v"] == "{1, 2}"
    assert decoded["success"] is True


def test_serialize_truncates_large_payload() -> None:
    result = SimpleNamespace(success=True, data="y" * (MAX_TOOL_RESULT_CHARS * 2))
    assert serialize_tool_result(result).endswith("\n[truncated]")


def test_module_exposes_moved_names() -> None:
    for name in (
        "MAX_TOOL_RESULT_CHARS",
        "call_id_for",
        "truncate_tool_result",
        "tool_result_to_payload",
        "serialize_tool_result",
    ):
        assert hasattr(tool_execution, name)


def test_engine_names_are_the_tool_payloads_objects() -> None:
    from agentic_v2.tools import tool_payloads

    for name in (
        "MAX_TOOL_RESULT_CHARS",
        "call_id_for",
        "truncate_tool_result",
        "tool_result_to_payload",
        "serialize_tool_result",
    ):
        assert getattr(tool_execution, name) is getattr(tool_payloads, name)
