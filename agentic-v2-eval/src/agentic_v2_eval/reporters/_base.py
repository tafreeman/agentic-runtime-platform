"""Shared base class and helpers for evaluation reporters.

Provides :class:`_BaseReporter`, which implements common file-writing
logic on top of subclass :meth:`to_string` implementations, and
:func:`_generate_with_default` for convenience wrapper functions.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from pathlib import Path
from typing import Any


class _BaseReporter(ABC):
    """Base class for evaluation reporters that write UTF-8 report files."""

    @abstractmethod
    def to_string(
        self,
        results: list[dict[str, Any]],
        metadata: dict[str, Any] | None = None,
    ) -> str:
        """Render evaluation results as a formatted report string."""
        ...

    def generate(
        self,
        results: list[dict[str, Any]],
        output_path: str | Path,
        metadata: dict[str, Any] | None = None,
    ) -> Path:
        """Generate a report file on disk.

        Args:
            results: List of evaluation results.
            output_path: Path for output file.
            metadata: Optional additional metadata.

        Returns:
            Path to generated report.
        """
        output_path = Path(output_path)
        content = self.to_string(results, metadata)

        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(content, encoding="utf-8")

        return output_path


def _generate_with_default(
    reporter_cls: Callable[[], _BaseReporter],
    results: list[dict[str, Any]],
    output_file: str | Path,
) -> None:
    """Instantiate a reporter with default config and write the report file."""
    reporter = reporter_cls()
    reporter.generate(results, output_file)
