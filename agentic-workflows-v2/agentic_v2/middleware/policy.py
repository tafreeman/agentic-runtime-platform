"""Classification policy that maps detector findings to sanitization outcomes."""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import BaseModel

if TYPE_CHECKING:
    from collections.abc import Sequence

from ..contracts.sanitization import (
    Classification,
    Finding,
    FindingCategory,
    Severity,
)

# Severity is a string enum, so its members compare by spelling; rank them here.
_SEVERITY_RANK = {
    Severity.LOW: 0,
    Severity.MEDIUM: 1,
    Severity.HIGH: 2,
    Severity.CRITICAL: 3,
}


class PolicyConfig(BaseModel):
    """Configurable severity-to-classification mapping."""

    critical_action: Classification = Classification.BLOCKED
    high_action: Classification = Classification.BLOCKED
    medium_action: Classification = Classification.REDACTED
    low_action: Classification = Classification.CLEAN
    # A lone high-entropy match is a LOW-severity heuristic that fires on
    # identifiers and paths. REQUIRES_APPROVAL is unsafe and the prompt path has
    # no approval step, so it was a hard block. Set it back to
    # REQUIRES_APPROVAL for a stricter deployment.
    high_entropy_action: Classification = Classification.REDACTED

    model_config = {"frozen": True}


class ClassificationPolicy:
    """Aggregates findings from all detectors into a single classification."""

    def __init__(self, config: PolicyConfig | None = None) -> None:
        self._config = config or PolicyConfig()
        # PolicyConfig is frozen, so the severity -> action map is built once.
        self._severity_actions = {
            Severity.CRITICAL: self._config.critical_action,
            Severity.HIGH: self._config.high_action,
            Severity.MEDIUM: self._config.medium_action,
            Severity.LOW: self._config.low_action,
        }

    def classify(self, findings: Sequence[Finding]) -> Classification:
        """Determine the overall classification based on all findings."""
        if not findings:
            return Classification.CLEAN

        max_severity = max(
            (f.severity for f in findings), key=_SEVERITY_RANK.__getitem__
        )

        # High-entropy strings are LOW severity but escalate on their own.
        if max_severity == Severity.LOW and any(
            f.category == FindingCategory.HIGH_ENTROPY_STRING for f in findings
        ):
            return self._config.high_entropy_action
        return self._severity_actions.get(max_severity, Classification.CLEAN)

    @property
    def config(self) -> PolicyConfig:
        return self._config
