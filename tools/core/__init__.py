"""Core utilities: configuration, error handling, encoding, and caching.

Import the shared names from this package entry: ``ErrorCode``,
``classify_error`` and ``setup_encoding``. They load on first access, so
importing ``tools.core`` or ``tools.core.config`` does not pull in
``_encoding``, which rewraps stdout and stderr on Windows when imported.

Modules:
    config: Dataclass-based model and path configuration.
    errors: Canonical ``ErrorCode`` enum and heuristic classifier.
    cache: Disk-backed response cache for LLM calls.
    _encoding: Internal. Windows console UTF-8 encoding fix, reached through
        ``setup_encoding`` on this package.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from tools.core._encoding import setup_encoding
    from tools.core.errors import ErrorCode, classify_error

__all__ = ["ErrorCode", "classify_error", "setup_encoding"]


def __getattr__(name: str) -> Any:
    """Load the public names from their modules on first access."""
    if name in ("ErrorCode", "classify_error"):
        from . import errors

        return getattr(errors, name)
    if name == "setup_encoding":
        from ._encoding import setup_encoding

        return setup_encoding
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
