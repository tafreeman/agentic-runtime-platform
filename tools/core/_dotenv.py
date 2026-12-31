"""Dependency-free ``.env`` file discovery and loading helpers."""

from __future__ import annotations

import os
from pathlib import Path


def find_nearest_dotenv(start: Path, max_depth: int = 10) -> Path | None:
    """Walk upward from ``start`` to find the nearest ``.env`` file.

    Args:
        start: Starting directory (or file, in which case its parent is used).
        max_depth: Maximum number of directories to inspect, including ``start``.

    Returns:
        Path to the nearest ``.env`` file, or ``None`` if not found.
    """
    search = start.resolve()
    if search.is_file():
        search = search.parent

    for _ in range(max_depth):
        candidate = search / ".env"
        if candidate.is_file():
            return candidate
        if search.parent == search:
            break
        search = search.parent
    return None


def load_dotenv_file(
    path: Path,
    *,
    allow_export: bool = True,
    ignore_read_errors: bool = False,
    encoding_errors: str = "ignore",
) -> None:
    """Load key/value pairs from a ``.env`` file into ``os.environ``.

    Existing environment variables are never overwritten. Missing paths and
    directories are treated as clean no-ops.

    Args:
        path: Path to the ``.env`` file.
        allow_export: When ``True``, strip a leading ``export `` prefix from
            assignment lines.
        ignore_read_errors: When ``True``, return cleanly if reading ``path``
            raises an exception.
        encoding_errors: Error handler passed to ``Path.read_text`` (e.g.
            ``"ignore"``, ``"replace"``, or ``"strict"``).
    """
    if not path.is_file():
        return

    try:
        text = path.read_text(encoding="utf-8", errors=encoding_errors)
    except Exception:
        if ignore_read_errors:
            return
        raise

    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if allow_export and line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key:
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        os.environ.setdefault(key, value)
