"""Base middleware chain that processes content through an ordered detector pipeline."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Sequence

    from ..core.protocols import DetectorProtocol

from ..contracts.sanitization import (
    Classification,
    Finding,
    FindingCategory,
    SanitizationResult,
)
from .policy import ClassificationPolicy

logger = logging.getLogger(__name__)


def _pattern_names(findings: Sequence[Finding]) -> str:
    """Sorted, de-duplicated pattern names; never the matched text."""
    return ", ".join(sorted({f.matched_pattern or f.category.value for f in findings}))


class SanitizationDetectorError(RuntimeError):
    """Raised when a sanitizer detector fails during scanning."""


class TextSanitizer(Protocol):
    """Rewrites text before the detectors scan it."""

    @property
    def name(self) -> str: ...

    @property
    def version(self) -> str: ...

    async def sanitize(self, text: str) -> tuple[str, Sequence[Finding]]: ...


class MiddlewareChain:
    """Ordered chain of detectors.

    Processes content through each, aggregates findings.
    """

    def __init__(
        self,
        detectors: Sequence[DetectorProtocol],
        policy: ClassificationPolicy | None = None,
        unicode_sanitizer: TextSanitizer | None = None,
    ) -> None:
        """
        Args:
            detectors: Objects with async scan(text) -> Sequence[Finding].
            policy: Classification policy. Defaults to ClassificationPolicy().
            unicode_sanitizer: If provided, must have async sanitize(text) -> (str, findings).
                             Used for text normalization before scanning.
        """
        self._detectors = tuple(detectors)
        self._policy = policy or ClassificationPolicy()
        self._unicode_sanitizer = unicode_sanitizer

    async def process(
        self, content: str, context: dict[str, object] | None = None
    ) -> SanitizationResult:
        """Run all detectors.

        Short-circuit on BLOCKED classification.
        """
        all_findings: list[Finding] = []
        current_text = content
        detector_versions: dict[str, str] = {}

        # Step 1: Unicode normalization (if sanitizer provided)
        if self._unicode_sanitizer is not None:
            current_text, unicode_findings = await self._unicode_sanitizer.sanitize(
                current_text
            )
            all_findings.extend(unicode_findings)
            detector_versions[self._unicode_sanitizer.name] = (
                self._unicode_sanitizer.version
            )

        # Step 2: Run each detector
        for detector in self._detectors:
            try:
                findings = await detector.scan(current_text)
                all_findings.extend(findings)
                detector_versions[detector.name] = detector.version
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                detector_name = getattr(detector, "name", "unknown")
                logger.exception(
                    "Detector %s failed during sanitization", detector_name
                )
                raise SanitizationDetectorError(
                    f"Sanitization detector {detector_name} failed"
                ) from exc

            # Early exit check: if current findings already warrant blocking
            interim_classification = self._policy.classify(tuple(all_findings))
            if interim_classification == Classification.BLOCKED:
                logger.warning(
                    "Content blocked by %s (patterns: %s)",
                    detector.name,
                    _pattern_names(all_findings),
                )
                return SanitizationResult(
                    classification=Classification.BLOCKED,
                    findings=tuple(all_findings),
                    sanitized_text=None,
                    original_hash=SanitizationResult.compute_hash(content),
                    detector_versions=detector_versions,
                )

        # Step 3: Final classification
        final_classification = self._policy.classify(tuple(all_findings))

        if final_classification == Classification.REQUIRES_APPROVAL:
            logger.warning(
                "Content requires approval (patterns: %s)",
                _pattern_names(all_findings),
            )

        # Step 4: Apply redactions if needed
        sanitized_text: str | None = current_text
        if final_classification == Classification.BLOCKED:
            sanitized_text = None
        elif final_classification == Classification.REDACTED and any(
            f.category == FindingCategory.HIGH_ENTROPY_STRING for f in all_findings
        ):
            # REDACTED must not pass an opaque token to the model. Mask the
            # high-entropy spans (same format as the response path, ADR-046);
            # other REDACTED-class findings keep their existing behaviour.
            for detector in self._detectors:
                mask = getattr(detector, "mask_high_entropy", None)
                if mask is not None:
                    sanitized_text = mask(sanitized_text)

        return SanitizationResult(
            classification=final_classification,
            findings=tuple(all_findings),
            sanitized_text=sanitized_text,
            original_hash=SanitizationResult.compute_hash(content),
            detector_versions=detector_versions,
        )
