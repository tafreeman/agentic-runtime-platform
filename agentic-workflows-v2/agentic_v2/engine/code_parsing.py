"""Read the source a workflow is asked about, the same way on both engines.

The ``tier0_parser`` step used to pass on only names (LangGraph) or the first
500 characters (native), so the steps after it reviewed code they never saw.
"""

from __future__ import annotations

import ast
import logging
import os
import re
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# Source longer than this is cut, and the cut is marked in the text, so one
# file cannot fill a model's whole context window.
MAX_SOURCE_CHARS = 60_000

# One line that ends in a file suffix and has none of the characters that only
# code has. ``def f(): pass`` and ``x = 1`` are inline code, not missing files.
_PATH_RE = re.compile(r"^[^\n\r=;{}\"'<>|*?]+\.[A-Za-z0-9]{1,8}$")


def _read_source(code_file: str) -> tuple[str, str | None]:
    """Return ``(source, error)`` for a file path or inline code."""
    # os.path.exists, not Path.exists: inline code longer than a file name
    # makes stat() raise ENAMETOOLONG, which only the former maps to False.
    if os.path.exists(code_file):
        path = Path(code_file)
        if path.is_dir():
            return "", f"Not a file: {code_file}"
        return path.read_text(encoding="utf-8", errors="replace"), None
    if _PATH_RE.match(code_file.strip()):
        return "", f"File not found: {code_file}"
    return code_file, None


def parse_code(code_file: str | None) -> dict[str, Any]:
    """Return ``source``, ``parsed_ast`` and ``code_metrics`` for a code input.

    ``code_file`` is a path or the code itself. A path that does not exist
    gives an empty ``source`` and the reason in ``parsed_ast``, so a step that
    requires the source fails instead of reviewing a file name.
    """
    source, error = _read_source(code_file) if code_file else ("", None)
    parsed_ast: dict[str, Any] = {}
    metrics: dict[str, Any] = {"lines": len(source.splitlines()), "chars": len(source)}
    if error is not None:
        logger.warning("Nothing to parse: %s", error)
        parsed_ast.update({"language": "unknown", "error": error})
        return {"source": "", "parsed_ast": parsed_ast, "code_metrics": metrics}

    try:
        nodes = list(ast.walk(ast.parse(source)))
    except (SyntaxError, ValueError):
        parsed_ast.update(
            {"language": "unknown", "parse_error": "Could not parse as Python"}
        )
    else:
        functions = [
            node.name
            for node in nodes
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        ]
        classes = [node.name for node in nodes if isinstance(node, ast.ClassDef)]
        imports = [
            node.module or "" for node in nodes if isinstance(node, ast.ImportFrom)
        ] + [
            alias.name
            for node in nodes
            if isinstance(node, ast.Import)
            for alias in node.names
        ]
        parsed_ast.update(
            {
                "language": "python",
                "functions": functions,
                "classes": classes,
                "imports": imports,
            }
        )
        metrics.update(
            {
                "function_count": len(functions),
                "class_count": len(classes),
                "import_count": len(imports),
            }
        )

    if len(source) > MAX_SOURCE_CHARS:
        cut = len(source) - MAX_SOURCE_CHARS
        source = f"{source[:MAX_SOURCE_CHARS]}\n[... {cut} more characters not shown]"
        metrics["source_truncated"] = True
    return {"source": source, "parsed_ast": parsed_ast, "code_metrics": metrics}
