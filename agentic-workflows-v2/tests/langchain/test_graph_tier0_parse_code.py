"""Tests for the LangGraph adapter's deterministic ``tier0_parser`` node."""

from __future__ import annotations

import pytest

from agentic_v2.engine.code_parsing import MAX_SOURCE_CHARS, parse_code
from agentic_v2.langchain.graph_tier0 import _tier0_parse_code


def _outputs(result: dict) -> dict:
    return result["steps"]["__current__"]["outputs"]


def test_parses_python_file(tmp_path) -> None:
    source = tmp_path / "example.py"
    code = "class Foo:\n    pass\n\ndef bar():\n    pass\n"
    source.write_text(code)

    result = _tier0_parse_code({"inputs": {"code_file": str(source)}})

    parsed = _outputs(result)["parsed_ast"]
    assert (parsed["functions"], parsed["classes"]) == (["bar"], ["Foo"])
    # The steps after this one review the code, so they need all of it.
    assert _outputs(result)["source"] == code
    assert result["steps"]["__current__"]["status"] == "success"


def test_short_inline_code_is_not_read_as_a_file() -> None:
    result = _tier0_parse_code({"inputs": {"code_file": "def hello(): pass"}})

    assert _outputs(result)["source"] == "def hello(): pass"
    assert _outputs(result)["parsed_ast"]["functions"] == ["hello"]


def test_inline_code_longer_than_a_path_does_not_crash() -> None:
    """Inline code past the 255-byte name limit behaves like short inline code.

    On Linux ``Path(code).exists()`` raises ``OSError`` (ENAMETOOLONG) there.
    """
    code = "def hello():\n    return " + "1 + " * 100 + "1\n"
    assert len(code) > 300

    result = _tier0_parse_code({"inputs": {"code_file": code}})

    assert result["steps"]["__current__"]["status"] == "success"
    assert _outputs(result)["source"] == code


@pytest.mark.parametrize("path", ["missing.py", "src/shop/orders.ts", "C:/a b/x.go"])
def test_missing_file_gives_no_source(path: str) -> None:
    result = parse_code(path)

    assert result["source"] == ""
    assert result["parsed_ast"]["error"] == f"File not found: {path}"


def test_directory_gives_no_source(tmp_path) -> None:
    assert parse_code(str(tmp_path))["source"] == ""


def test_long_source_is_cut_and_says_so() -> None:
    result = parse_code("x = 1\n" * MAX_SOURCE_CHARS)

    assert result["code_metrics"]["source_truncated"] is True
    assert result["source"].endswith("more characters not shown]")
    assert len(result["source"]) < MAX_SOURCE_CHARS + 100
