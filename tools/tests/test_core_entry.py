"""Tests for the lazy ``tools.core`` package entry."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

_LAZINESS_SCRIPT = """
import sys
import tools.core
import tools.core.config
leaked = [
    name
    for name in ("tools.core._encoding", "tools.core.errors")
    if name in sys.modules
]
print(",".join(leaked))
"""


def test_importing_entry_does_not_load_encoding_or_errors() -> None:
    env = {**os.environ, "PYTHONPATH": str(REPO_ROOT)}
    result = subprocess.run(
        [sys.executable, "-c", _LAZINESS_SCRIPT],
        capture_output=True,
        text=True,
        env=env,
        cwd=REPO_ROOT,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == ""


def test_entry_names_are_the_module_objects() -> None:
    import tools.core
    import tools.core._encoding as encoding
    import tools.core.errors as errors

    assert tools.core.ErrorCode is errors.ErrorCode
    assert tools.core.classify_error is errors.classify_error
    assert tools.core.setup_encoding is encoding.setup_encoding


def test_unknown_attribute_raises_attribute_error() -> None:
    import tools.core

    with pytest.raises(AttributeError):
        tools.core.no_such_name  # noqa: B018
