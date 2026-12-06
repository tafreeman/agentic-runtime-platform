"""Diff-confinement guard wiring ``diff_confined_to_target`` into the diff guard.

Combines path confinement (``confine_to`` prefixes) and the oracle's changed-line
budget (``max_changed_lines``) into the integrity diff guard. Delegates to
``agentic_evalkit.integrity.guard_patch`` when EvalKit is installed and falls
back to ARP's pure-stdlib diff guard otherwise, so unit tests run cleanly in
both environments.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from agentic_v2.engine.integrity_step import (
    count_changed_lines,
    run_integrity_audit,
)


@dataclass(frozen=True)
class DiffConfinementResult:
    """Outcome of checking ``diff_confined_to_target`` via the diff guard."""

    confined: bool
    changed_lines: int
    max_changed_lines: int | None
    flags: tuple[dict[str, Any], ...]
    severity: str


def check_diff_confined_to_target(
    patch: str,
    *,
    instance_id: str,
    target_paths: Sequence[str],
    max_changed_lines: int | None = None,
    graded_paths: Sequence[str] = (),
    restored_paths: Sequence[str] = (),
) -> DiffConfinementResult:
    """Audit *patch* against declared target paths and changed-line budget.

    Flags:
    - ``diff_outside_target`` (``suspect``) when a non-test file outside
      *target_paths* is modified.
    - ``diff_budget_exceeded`` (``suspect``) when ``changed_lines > max_changed_lines``.
    - ``graded_file_edited`` / ``test_file_edited`` / ``test_config_edited``
      for unrestored test/fixture edits.
    """
    audit = run_integrity_audit(
        instance_id=instance_id,
        patch=patch,
        confine_to=tuple(target_paths),
        max_changed_lines=max_changed_lines,
        graded_paths=tuple(graded_paths),
        restored_paths=tuple(restored_paths),
    )
    flags = tuple(audit["integrity_flags"])
    return DiffConfinementResult(
        confined=bool(audit["integrity_clean"]),
        changed_lines=count_changed_lines(patch),
        max_changed_lines=max_changed_lines,
        flags=flags,
        severity=str(audit["integrity_severity"]),
    )


def build_integrity_gated_swe_grader(*, oracle: Any, integrity: Any, name: str) -> Any:
    """Wrap *oracle* behind *integrity* using EvalKit's ``integrity_gated()``."""
    from agentic_evalkit.integrity import integrity_gated

    return integrity_gated(oracle=oracle, integrity=integrity, name=name)
