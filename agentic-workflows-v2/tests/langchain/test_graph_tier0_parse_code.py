"""Tests for the LangGraph adapter's deterministic ``tier0_parser`` node."""

from __future__ import annotations

import json

from agentic_v2.langchain.graph_tier0 import _tier0_parse_code


def _outputs(result: dict) -> dict:
    return result["steps"]["__current__"]["outputs"]


def test_parses_python_file(tmp_path) -> None:
    source = tmp_path / "example.py"
    source.write_text("class Foo:\n    pass\n\ndef bar():\n    pass\n")

    result = _tier0_parse_code({"inputs": {"code_file": str(source)}})

    parsed = json.loads(_outputs(result)["parsed_ast"])
    assert parsed == {"functions": ["bar"], "classes": ["Foo"]}
    assert result["steps"]["__current__"]["status"] == "success"


def test_short_inline_code_is_not_read_as_a_file() -> None:
    result = _tier0_parse_code({"inputs": {"code_file": "def hello(): pass"}})

    assert _outputs(result) == {"parsed_ast": "{}", "code_metrics": "{}"}


def test_inline_code_longer_than_a_path_does_not_crash() -> None:
    """Inline code past the 255-byte name limit behaves like short inline code.

    On Linux ``Path(code).exists()`` raises ``OSError`` (ENAMETOOLONG) there.
    """
    code = "def hello():\n    return " + "1 + " * 100 + "1\n"
    assert len(code) > 300

    result = _tier0_parse_code({"inputs": {"code_file": code}})

    assert result["steps"]["__current__"]["status"] == "success"
    assert _outputs(result) == {"parsed_ast": "{}", "code_metrics": "{}"}
