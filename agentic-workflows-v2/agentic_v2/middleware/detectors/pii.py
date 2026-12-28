from __future__ import annotations

import re
from collections.abc import Iterator, Sequence

from agentic_v2.contracts.sanitization import (
    Finding,
    FindingCategory,
    Severity,
)
from agentic_v2.middleware.detectors.base import build_preview


class PIIDetector:
    """Detects personally identifiable information (PII) patterns."""

    name: str = "pii_detector"
    version: str = "1.0.0"

    PREVIEW_CONTEXT: int = 20

    _EMAIL_RE: re.Pattern[str] = re.compile(
        r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}"
    )
    # The same pattern, tried only where a run of local-part characters begins.
    # Searching with _EMAIL_RE restarts at every character of a run, so a long
    # run without an address costs quadratic time.
    _EMAIL_AT_RUN_START_RE: re.Pattern[str] = re.compile(
        r"(?<![a-zA-Z0-9._%+-])" + _EMAIL_RE.pattern
    )
    _PHONE_RE: re.Pattern[str] = re.compile(
        r"(?<!\d)(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}(?!\d)"
    )
    _SSN_RE: re.Pattern[str] = re.compile(r"(?<!\d)\d{3}-\d{2}-\d{4}(?!\d)")

    _PATTERNS: tuple[tuple[re.Pattern[str], FindingCategory, str], ...] = (
        (_EMAIL_RE, FindingCategory.PII_EMAIL, "email_address"),
        (_PHONE_RE, FindingCategory.PII_PHONE, "phone_number"),
        (_SSN_RE, FindingCategory.PII_SSN, "ssn"),
    )

    async def scan(self, text: str) -> Sequence[Finding]:
        findings: list[Finding] = []

        for pattern, category, pattern_name in self._PATTERNS:
            matches = (
                self._find_emails(text)
                if pattern is self._EMAIL_RE
                else pattern.finditer(text)
            )
            for match in matches:
                start, end = match.start(), match.end()
                findings.append(
                    Finding(
                        category=category,
                        severity=Severity.MEDIUM,
                        location=f"text[{start}:{end}]",
                        matched_pattern=pattern_name,
                        redacted_preview=self._build_preview(text, start, end),
                    )
                )

        return tuple(findings)

    def _find_emails(self, text: str) -> Iterator[re.Match[str]]:
        """Yield what ``_EMAIL_RE.finditer(text)`` would, in linear time.

        A match can start inside a run only where the previous match ended.
        Anywhere else, the start of the run would have matched first.
        """
        position = 0
        while match := (
            self._EMAIL_RE.match(text, position)
            or self._EMAIL_AT_RUN_START_RE.search(text, position)
        ):
            yield match
            position = match.end()

    def _build_preview(self, text: str, start: int, end: int) -> str:
        return build_preview(text, start, end, self.PREVIEW_CONTEXT, "[REDACTED]")
