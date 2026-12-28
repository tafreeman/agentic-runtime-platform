from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Sequence

from agentic_v2.contracts.sanitization import (
    Finding,
    FindingCategory,
    Severity,
)
from agentic_v2.middleware.detectors.base import SecretPattern, build_preview

# Words that mark a value as a stand-in rather than a credential. A value is a
# placeholder only when every word in it is listed here ("your_password_here"),
# so "password123" and "passwordXk9mQ2" are still treated as secrets. "pass" is
# deliberately absent: "user:pass@host" is in the positive corpus.
PLACEHOLDER_WORDS: frozenset[str] = frozenset(
    {
        "password",
        "passwd",
        "pwd",
        "postgres",
        "postgresql",
        "mysql",
        "user",
        "username",
        "changeme",
        "change",
        "me",
        "secret",
        "example",
        "your",
        "here",
        "replace",
        "placeholder",
        "redacted",
        "dummy",
        "sample",
        "please",
        "api",
        "key",
        "apikey",
        "token",
        "insert",
    }
)

# Patterns whose ``value`` group is skipped when it is a placeholder.
_PLACEHOLDER_AWARE: frozenset[str] = frozenset({"connection_string", "generic_api_key"})

_TEMPLATE_VALUE_RE = re.compile(
    r"^(?:\$\{[^}]+\}|\$[A-Z][A-Z0-9_]*|<[^<>\s]+>|\{\{[^}]*\}\}|%\([^)]+\)s)$"
)
_MASK_VALUE_RE = re.compile(r"^[xX*#._-]{3,}$")
# Code that reads a credential at run time instead of containing one.
_CODE_REFERENCE_RE = re.compile(
    r"^(?:os\.environ|os\.getenv|getenv\(|process\.env\b|import\.meta\.env\b"
    r"|settings\.|config\.|self\.(?:settings|config)\.)"
)
# An unquoted attribute named after the credential it holds, such as
# ``credentials.credentials`` or ``form.password``. Only the whole value counts.
_CREDENTIAL_ATTRIBUTE_RE = re.compile(
    r"^(?:[A-Za-z_]\w{0,39}\.){1,4}"
    r"(?:\w{0,30}_)?(?:password|passwd|secret|token|credentials?|api_key)$"
)
# A call whose name can only be code: dotted or snake_case, or one of the
# FastAPI/Pydantic field helpers. ``summer(2024)`` is still a password.
_CODE_CALL_RE = re.compile(
    r"^(?:(?=\w*[._])[A-Za-z_]\w{0,39}(?:\.[A-Za-z_]\w{0,39}){0,4}"
    r"|Depends|Header|Field|Column|Query|Form|Body|Cookie|Security|mapped_column)\("
)
_VALUE_EDGE_CHARS = "\"'`,;)"
_QUOTES = ('"', "'", "`")


def is_code_reference(value: str) -> bool:
    """True when *value* is code that reads a credential, not the credential."""
    if value[:1] in _QUOTES:
        return False  # A quoted value is a literal, whatever it looks like.
    cleaned = value.strip(_VALUE_EDGE_CHARS)
    return any(
        pattern.match(cleaned)
        for pattern in (_CODE_REFERENCE_RE, _CODE_CALL_RE, _CREDENTIAL_ATTRIBUTE_RE)
    )


def is_placeholder_value(value: str) -> bool:
    """True when *value* is a template, mask, code reference or placeholder text."""
    cleaned = value.strip(_VALUE_EDGE_CHARS)
    if not cleaned:
        return True
    if _TEMPLATE_VALUE_RE.match(cleaned) or _MASK_VALUE_RE.match(cleaned):
        return True
    if _CODE_REFERENCE_RE.match(cleaned):
        return True
    words = [w for w in re.split(r"[^a-z0-9]+", cleaned.lower()) if w]
    return bool(words) and all(w in PLACEHOLDER_WORDS for w in words)


class SecretDetector:
    """Detects secrets and API keys via regex patterns and entropy analysis."""

    name: str = "secret_detector"
    # 1.1.0: masks end at a JSON string terminator; connection URLs need
    # userinfo and accept more schemes (ADR-061).
    # 1.2.0: placeholder and code-reference values are skipped for
    # connection_string and generic_api_key; bearer_token needs a real token.
    # 1.3.0: env_secret skips code that reads a credential (a lookup, a call or
    # a credential attribute): masking it broke generated source files.
    version: str = "1.3.0"

    ENTROPY_THRESHOLD: float = 4.5
    MIN_ENTROPY_LENGTH: int = 20
    PREVIEW_CONTEXT: int = 20

    PATTERNS: tuple[SecretPattern, ...] = (
        SecretPattern.from_raw(
            "aws_access_key",
            r"AKIA[0-9A-Z]{16}",
            Severity.CRITICAL,
            FindingCategory.API_KEY,
        ),
        SecretPattern.from_raw(
            "aws_secret_key",
            r"(?i)aws_secret_access_key\s*[=:]\s*\S{20,}",
            Severity.CRITICAL,
            FindingCategory.API_KEY,
        ),
        SecretPattern.from_raw(
            "github_token",
            r"gh[pousr]_[A-Za-z0-9_]{36,}",
            Severity.CRITICAL,
            FindingCategory.API_KEY,
        ),
        SecretPattern.from_raw(
            "bearer_token",
            # Not preceded by a word character, so HTTPBearer and
            # OAuth2PasswordBearer are identifiers rather than a scheme, and
            # the token must be at least 16 characters, so prose such as
            # "bearer authentication" does not match.
            r"(?i)(?<![A-Za-z0-9_])bearer\s+[A-Za-z0-9\-._~+/]{16,}=*",
            Severity.HIGH,
            FindingCategory.BEARER_TOKEN,
        ),
        SecretPattern.from_raw(
            "generic_api_key",
            r"(?i)(?:api[_-]?key|apikey)\s*[=:]\s*(?P<value>\S{16,})",
            Severity.HIGH,
            FindingCategory.API_KEY,
        ),
        SecretPattern.from_raw(
            "private_key_header",
            r"-----BEGIN\s+(?:RSA |EC |DSA |OPENSSH )?PRIVATE KEY-----",
            Severity.CRITICAL,
            FindingCategory.PRIVATE_KEY,
        ),
        SecretPattern.from_raw(
            "env_secret",
            r"(?i)(?:password|secret|token|credential)\s*[=:]\s*(?P<value>\S{8,})",
            Severity.MEDIUM,
            FindingCategory.ENV_VARIABLE,
        ),
        SecretPattern.from_raw(
            "connection_string",
            # Scheme variants seen in generated code: postgresql://,
            # driver suffixes (postgresql+asyncpg://, mysql+pymysql://),
            # mongodb+srv:// and TLS redis (rediss://). The credential must
            # be the URL's userinfo (user:password@ before the host), so a
            # port colon and an "@" later in the path or query do not count.
            # The user may be empty, as in redis://:password@host.
            r"(?i)(?:mongodb(?:\+srv)?|postgres(?:ql)?|mysql|mariadb|rediss?)"
            r"(?:\+\w+)?://[^\s/?#@:]*:(?P<value>[^\s/?#@]+)@\S+",
            Severity.HIGH,
            FindingCategory.PASSWORD,
        ),
    )

    # A double quote preceded by an even number (possibly zero) of backslashes.
    _UNESCAPED_QUOTE_RE: re.Pattern[str] = re.compile(r'(?<!\\)(?:\\\\)*"')

    _HIGH_ENTROPY_RE: re.Pattern[str] = re.compile(
        r"(?<![A-Za-z0-9])[A-Za-z0-9+/=_\-]{20,}(?![A-Za-z0-9])"
    )

    async def scan(self, text: str) -> Sequence[Finding]:
        """Detect secrets / high-entropy tokens.

        Returns findings (no mutation).
        """
        return tuple(finding for _start, _end, finding in self._detect(text))

    async def scan_and_mask(self, text: str) -> tuple[str, Sequence[Finding]]:
        """Detect *and* redact secrets in a single pass.

        Returns ``(masked_text, findings)`` where every matched span in
        ``masked_text`` has been replaced by a ``[REDACTED:<category>]``
        placeholder. ``findings`` are identical to :meth:`scan`. Text with no
        findings is returned byte-for-byte unchanged.
        """
        return self.scan_and_mask_sync(text)

    def scan_and_mask_sync(self, text: str) -> tuple[str, Sequence[Finding]]:
        """Synchronous form of :meth:`scan_and_mask`, for callers with no event loop.

        Detection is pure CPU (regex and entropy), so the async method
        is a thin wrapper over this one and the two cannot drift.
        """
        detections = self._detect(text)
        findings = tuple(finding for _start, _end, finding in detections)
        spans = [
            (start, end, finding.category.value) for start, end, finding in detections
        ]
        return self._apply_masks(text, spans), findings

    def mask_high_entropy(self, text: str) -> str:
        """Mask only the high-entropy spans, as ``scan_and_mask`` does.

        Used on the inbound path, where a REDACTED classification must
        not pass an opaque token through. Named-pattern spans are left
        alone.
        """
        spans = [
            (start, end, finding.category.value)
            for start, end, finding in self._detect(text)
            if finding.category == FindingCategory.HIGH_ENTROPY_STRING
        ]
        return self._apply_masks(text, spans)

    def _detect(self, text: str) -> list[tuple[int, int, Finding]]:
        """Locate secret and high-entropy spans in detection order.

        Returns ``(start, end, Finding)`` tuples so both :meth:`scan` (findings
        only) and :meth:`scan_and_mask` (span-accurate redaction) share one
        detection pass. Pattern matches come first, then non-overlapping
        high-entropy tokens — the same order findings were emitted before.
        """
        detections: list[tuple[int, int, Finding]] = []
        matched_ranges: list[tuple[int, int]] = []

        # Phase 1: Pattern matching
        for secret_pattern in self.PATTERNS:
            for match in secret_pattern.pattern.finditer(text):
                if secret_pattern.name in _PLACEHOLDER_AWARE and is_placeholder_value(
                    match.group("value")
                ):
                    continue
                if secret_pattern.name == "env_secret" and is_code_reference(
                    match.group("value")
                ):
                    continue
                start = match.start()
                end = self._span_end(secret_pattern.pattern, text, start, match.end())
                matched_ranges.append((start, end))
                detections.append(
                    (
                        start,
                        end,
                        Finding(
                            category=secret_pattern.category,
                            severity=secret_pattern.severity,
                            location=f"text[{start}:{end}]",
                            matched_pattern=secret_pattern.name,
                            redacted_preview=self._build_preview(text, start, end),
                        ),
                    )
                )

        # Phase 2: Entropy analysis for unmatched tokens
        for match in self._HIGH_ENTROPY_RE.finditer(text):
            start, end = match.start(), match.end()
            if self._overlaps_any(start, end, matched_ranges):
                continue
            token = match.group()
            if len(token) >= self.MIN_ENTROPY_LENGTH:
                entropy = self._shannon_entropy(token)
                if entropy >= self.ENTROPY_THRESHOLD:
                    detections.append(
                        (
                            start,
                            end,
                            Finding(
                                category=FindingCategory.HIGH_ENTROPY_STRING,
                                severity=Severity.LOW,
                                location=f"text[{start}:{end}]",
                                matched_pattern="high_entropy",
                                redacted_preview=self._build_preview(text, start, end),
                            ),
                        )
                    )

        return detections

    @classmethod
    def _span_end(
        cls, pattern: re.Pattern[str], text: str, start: int, end: int
    ) -> int:
        """End the secret span at a JSON string terminator when one is in it.

        The value patterns run to the next whitespace (``\\S+``), so in
        JSON-encoded text a match such as ``Password=pw\\"",`` also covers
        the string's closing quote and the member's comma, and masking it
        corrupts the JSON (ADR-061). Inside a JSON string the first unescaped
        ``"`` is the terminator, so the span stops before it when the text
        up to it is still a full match of the same pattern. Otherwise the
        span is left as matched, so no detection masks less than before.
        """
        quote = cls._UNESCAPED_QUOTE_RE.search(text, start, end)
        if quote is not None:
            cut = quote.end() - 1
            if pattern.fullmatch(text, start, cut):
                return cut
        return end

    @staticmethod
    def _apply_masks(text: str, spans: list[tuple[int, int, str]]) -> str:
        """Replace each span with ``[REDACTED:<category>]``; returns new text.

        Overlapping or adjacent spans are merged (first-seen category wins) so a
        region covered by several patterns yields a single placeholder and byte
        offsets never shift mid-rebuild. Immutable: a new string is returned and
        empty ``spans`` returns ``text`` unchanged.
        """
        if not spans:
            return text
        ordered = sorted(spans, key=lambda span: (span[0], -span[1]))
        merged: list[tuple[int, int, str]] = []
        for start, end, category in ordered:
            if merged and start <= merged[-1][1]:
                prev_start, prev_end, prev_category = merged[-1]
                merged[-1] = (prev_start, max(prev_end, end), prev_category)
            else:
                merged.append((start, end, category))

        parts: list[str] = []
        cursor = 0
        for start, end, category in merged:
            parts.append(text[cursor:start])
            parts.append(f"[REDACTED:{category}]")
            cursor = end
        parts.append(text[cursor:])
        return "".join(parts)

    def _build_preview(self, text: str, start: int, end: int) -> str:
        return build_preview(text, start, end, self.PREVIEW_CONTEXT, "[REDACTED]")

    @staticmethod
    def _shannon_entropy(data: str) -> float:
        if not data:
            return 0.0
        counts = Counter(data)
        length = len(data)
        return -sum(
            (count / length) * math.log2(count / length) for count in counts.values()
        )

    @staticmethod
    def _overlaps_any(start: int, end: int, ranges: list[tuple[int, int]]) -> bool:
        return any(not (end <= r_start or start >= r_end) for r_start, r_end in ranges)
