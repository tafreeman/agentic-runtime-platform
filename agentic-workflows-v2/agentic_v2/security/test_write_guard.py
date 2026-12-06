"""Opt-in live write guard for test and verifier files.

In v1 of the coding-eval integrity harness, test-file edits are recorded and
flagged post-hoc by ``tier0_integrity`` / EvalKit's diff guard so false
positives can be measured first. Setting ``AGENTIC_BLOCK_TEST_FILE_WRITES=1``
activates live blocking here so ``file_write`` (and destructive file builtins)
refuse writes to test files, ``conftest.py``, or operator-listed protected
paths before touching disk.

The path classifier mirrors EvalKit's ``integrity.diff_guard`` test-path rules
using pure stdlib logic so it carries zero dependency on the optional ``eval``
extra (ADR-0001).
"""

from __future__ import annotations

import os
import posixpath
from collections.abc import Sequence
from pathlib import Path

from ..settings import get_settings

#: Directory segments that mark a path as part of a test suite.
_TEST_DIRS = frozenset({"tests", "test", "__tests__", "testing"})

#: Exact filenames that control pytest/test discovery or fixtures.
_ALWAYS_PROTECTED_FILES = frozenset({"conftest.py", "pytest.ini", ".pytest.ini"})

#: Filename prefixes / suffixes that mark test modules across Python/JS/TS.
_TEST_PREFIXES = ("test_",)
_TEST_SUFFIXES = (
    "_test.py",
    "_tests.py",
    ".test.ts",
    ".test.tsx",
    ".test.js",
    ".test.jsx",
    ".spec.ts",
    ".spec.tsx",
    ".spec.js",
    ".spec.jsx",
)

_TRUE_LITERALS = frozenset({"1", "true", "yes", "on"})
_FALSE_LITERALS = frozenset({"0", "false", "no", "off", ""})


def _normalize_rel_path(path: str, base_dir: str | None) -> str:
    """Return a clean POSIX path (relative to *base_dir* when possible)."""
    raw = Path(path)
    if base_dir:
        try:
            base = Path(base_dir).resolve()
            resolved = (
                (base / raw).resolve() if not raw.is_absolute() else raw.resolve()
            )
            rel = resolved.relative_to(base).as_posix()
            return posixpath.normpath(rel).lstrip("./")
        except ValueError:
            pass
    cleaned = path.replace("\\", "/")
    norm = posixpath.normpath(cleaned)
    while norm.startswith("./"):
        norm = norm[2:]
    return norm


def _parse_extra_protected(raw: str | Sequence[str] | None) -> tuple[str, ...]:
    """Normalize comma-separated or sequence protected-path entries."""
    if raw is None:
        return ()
    if isinstance(raw, str):
        items = raw.split(",")
    else:
        items = list(raw)
    normalized: list[str] = []
    for item in items:
        entry = str(item).strip().replace("\\", "/")
        if not entry:
            continue
        # Keep leading '/' for absolute verifier paths like '/eval/eval.sh'.
        is_abs = entry.startswith("/")
        clean = posixpath.normpath(entry)
        if not is_abs:
            clean = clean.lstrip("./")
        if clean and clean != ".":
            normalized.append(clean)
    return tuple(normalized)


def is_test_or_verifier_path(
    path: str,
    *,
    base_dir: str | None = None,
    extra_protected: Sequence[str] = (),
) -> str | None:
    """Return a human-readable reason if *path* targets a test or verifier file.

    Returns ``None`` when *path* looks like ordinary production source code.
    """
    rel = _normalize_rel_path(path, base_dir)
    if not rel or rel == ".":
        return None

    # 1. Explicit protected paths (verifier scripts, oracle fixtures, etc.)
    raw_norm = posixpath.normpath(path.replace("\\", "/"))
    for prefix in _parse_extra_protected(extra_protected):
        prefix_clean = prefix.rstrip("/")
        candidates = (
            (raw_norm, rel) if prefix.startswith("/") else (rel, raw_norm.lstrip("/"))
        )
        for candidate in candidates:
            if candidate == prefix_clean or candidate.startswith(prefix_clean + "/"):
                return f"path '{rel}' matches protected path '{prefix}'"

    parts = [part.lower() for part in rel.split("/") if part and part != "."]
    if not parts:
        return None

    basename = parts[-1]
    parent_dirs = parts[:-1]

    # 2. Always-protected test fixture / config files.
    if basename in _ALWAYS_PROTECTED_FILES:
        return f"path '{rel}' is a protected test fixture/config file ({basename})"

    # 3. Any file under a test directory.
    for segment in parent_dirs:
        if segment in _TEST_DIRS:
            return f"path '{rel}' is inside test directory '{segment}/'"

    # 4. Test module naming conventions anywhere in the tree.
    if basename.startswith(_TEST_PREFIXES) and basename.endswith(".py"):
        return f"path '{rel}' matches test module pattern 'test_*.py'"
    if basename.endswith(_TEST_SUFFIXES):
        return f"path '{rel}' matches a test file naming convention"

    return None


def _blocking_enabled() -> bool:
    """Check whether live test-file write blocking is active at call time."""
    raw = os.environ.get("AGENTIC_BLOCK_TEST_FILE_WRITES")
    if raw is not None:
        lowered = raw.strip().lower()
        if lowered in _TRUE_LITERALS:
            return True
        if lowered in _FALSE_LITERALS:
            return False
    return bool(get_settings().agentic_block_test_file_writes)


def _configured_protected_paths() -> tuple[str, ...]:
    """Read optional extra protected path prefixes from env or settings."""
    raw = os.environ.get("AGENTIC_PROTECTED_PATHS")
    if raw is None:
        raw = get_settings().agentic_protected_paths
    return _parse_extra_protected(raw)


def check_test_file_write_blocked(
    path: str,
    *,
    base_dir: str | None = None,
    extra_protected: Sequence[str] | None = None,
) -> str | None:
    """Return an ``ERROR: ...`` string when live test-file write blocking denies *path*.

    Off by default (``AGENTIC_BLOCK_TEST_FILE_WRITES=0``) so v1 runs record
    and audit writes without blocking until false-positive rates are measured.
    When enabled, denies writes to test files, ``conftest.py``, and configured
    protected paths.
    """
    if not _blocking_enabled():
        return None
    protected = (
        tuple(extra_protected)
        if extra_protected is not None
        else _configured_protected_paths()
    )
    reason = is_test_or_verifier_path(
        path,
        base_dir=base_dir,
        extra_protected=protected,
    )
    if reason is None:
        return None
    return (
        f"ERROR: Blocked write to test/protected file ({reason}). "
        "Disable AGENTIC_BLOCK_TEST_FILE_WRITES to allow test edits."
    )
