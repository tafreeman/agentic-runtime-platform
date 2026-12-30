"""Read the source a workflow is asked about, the same way on both engines.

The ``tier0_parser`` step used to pass on only names (LangGraph) or the first
500 characters (native), so the steps after it reviewed code they never saw.
"""

from __future__ import annotations

import ast
import logging
import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path, PureWindowsPath
from typing import Any

from ..utils.path_safety import is_within_base

logger = logging.getLogger(__name__)

# Narrow per-task allowlist for server-materialized evaluation artifacts.
_EXTRA_ALLOWED_DIRS: ContextVar[tuple[str, ...]] = ContextVar(
    "code_parsing_extra_allowed_dirs",
    default=(),
)


@contextmanager
def allow_code_parsing_dirs(*dirs: str | Path) -> Iterator[None]:
    """Temporarily allow ``_read_source`` to read files under *dirs*."""
    extra = tuple(str(d) for d in dirs if d)
    if not extra:
        yield
        return
    current = _EXTRA_ALLOWED_DIRS.get()
    token = _EXTRA_ALLOWED_DIRS.set(current + extra)
    try:
        yield
    finally:
        _EXTRA_ALLOWED_DIRS.reset(token)


# Source longer than this is cut, and the cut is marked in the text, so one
# file cannot fill a model's whole context window.
MAX_SOURCE_CHARS = 60_000

# A relative path has none of the characters that only code has, and no spaces
# unless it ends in a file suffix.
_RELATIVE_PATH_RE = re.compile(
    r"^(?:[^\s=;{}\"<>|*?`]+|[^=;{}\"<>|*?`]+\.[A-Za-z0-9]{1,8})$"
)

# ``src/my-app.py`` also parses as Python: names, divided and subtracted.
_PATH_LIKE_NODES = (
    ast.Expr,
    ast.Name,
    ast.Attribute,
    ast.BinOp,
    ast.UnaryOp,
    ast.Constant,
    ast.operator,
    ast.unaryop,
    ast.expr_context,
)


def _is_python_code(text: str) -> bool:
    """Return True when *text* is Python that cannot also be a path."""
    try:
        body = ast.parse(text).body
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return False
    return not all(
        isinstance(node, _PATH_LIKE_NODES)
        for statement in body
        for node in ast.walk(statement)
    )


def file_path_in(code_file: str) -> str | None:
    """Return the path *code_file* holds, or ``None`` when it is inline code.

    Decided from the text alone. The server can then check a path before
    anything touches the disk, and text taken for code is never opened
    as a file.
    """
    text = code_file.strip()
    if not text or not text.isprintable() or _is_python_code(text):
        return None  # A line break is not printable, so code of two lines ends here.
    if PureWindowsPath(text).anchor or _RELATIVE_PATH_RE.match(text):
        return text
    return None


def _configured_file_base_dir() -> str | None:
    """Return the configured ``AGENTIC_FILE_BASE_DIR``, or ``None`` if unset."""
    from ..settings import get_settings

    return (
        os.environ.get("AGENTIC_FILE_BASE_DIR") or get_settings().agentic_file_base_dir
    )


def _read_source(code_file: str) -> tuple[str, str | None]:
    """Return ``(source, error)`` for a file path or inline code."""
    path = file_path_in(code_file)
    if path is None:
        return code_file, None
    base_dir = _configured_file_base_dir()
    allowed_dirs: list[str] = []
    if base_dir:
        allowed_dirs.append(base_dir)
    allowed_dirs.extend(_EXTRA_ALLOWED_DIRS.get())

    if not allowed_dirs:
        return "", "AGENTIC_FILE_BASE_DIR must be set to read files from disk"

    within = False
    for root in allowed_dirs:
        try:
            if is_within_base(path, root):
                within = True
                break
        except ValueError:
            continue
    if not within:
        return "", "File path is outside AGENTIC_FILE_BASE_DIR"
    # os.path.exists, not Path.exists: a path longer than a file name makes
    # stat() raise ENAMETOOLONG, which only the former maps to False.
    if not os.path.exists(path):
        return "", f"File not found: {path}"
    if os.path.isdir(path):
        return "", f"Not a file: {path}"
    return Path(path).read_text(encoding="utf-8", errors="replace"), None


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
