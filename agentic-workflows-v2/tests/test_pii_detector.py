"""Tests for PIIDetector."""

from __future__ import annotations

import random
import re
import time

import pytest

from agentic_v2.contracts.sanitization import FindingCategory
from agentic_v2.middleware.detectors.pii import PIIDetector


@pytest.fixture
def detector() -> PIIDetector:
    return PIIDetector()


class TestEmailDetection:
    @pytest.mark.asyncio
    async def test_detects_email(self, detector: PIIDetector) -> None:
        findings = await detector.scan("Contact us at support@example.com for help")
        assert len(findings) == 1
        assert findings[0].category == FindingCategory.PII_EMAIL
        assert "[REDACTED]" in findings[0].redacted_preview

    @pytest.mark.asyncio
    async def test_detects_multiple_emails(self, detector: PIIDetector) -> None:
        findings = await detector.scan("Email alice@test.com or bob@test.com")
        email_findings = [
            f for f in findings if f.category == FindingCategory.PII_EMAIL
        ]
        assert len(email_findings) == 2


class TestPhoneDetection:
    @pytest.mark.asyncio
    async def test_detects_us_phone(self, detector: PIIDetector) -> None:
        findings = await detector.scan("Call me at 555-123-4567")
        phone_findings = [
            f for f in findings if f.category == FindingCategory.PII_PHONE
        ]
        assert len(phone_findings) >= 1

    @pytest.mark.asyncio
    async def test_detects_phone_with_area_code(self, detector: PIIDetector) -> None:
        findings = await detector.scan("Phone: (555) 123-4567")
        phone_findings = [
            f for f in findings if f.category == FindingCategory.PII_PHONE
        ]
        assert len(phone_findings) >= 1


class TestSSNDetection:
    @pytest.mark.asyncio
    async def test_detects_ssn(self, detector: PIIDetector) -> None:
        findings = await detector.scan("SSN: 123-45-6789")
        ssn_findings = [f for f in findings if f.category == FindingCategory.PII_SSN]
        assert len(ssn_findings) == 1

    @pytest.mark.asyncio
    async def test_no_false_positive_on_date(self, detector: PIIDetector) -> None:
        findings = await detector.scan("Date: 2024-01-15")
        ssn_findings = [f for f in findings if f.category == FindingCategory.PII_SSN]
        assert len(ssn_findings) == 0


class TestCleanText:
    @pytest.mark.asyncio
    async def test_no_pii_in_code(self, detector: PIIDetector) -> None:
        findings = await detector.scan(
            "def calculate_sum(a: int, b: int) -> int: return a + b"
        )
        assert len(findings) == 0


class TestEmailScanCost:
    """The scan runs on the server's event loop, so it must stay linear."""

    @pytest.mark.parametrize(
        "text",
        ["a" * 200_000, "a." * 100_000, "a" * 100_000 + "@" + "a" * 100_000],
        ids=["no_at", "dots", "no_tld"],
    )
    async def test_long_run_without_an_address_is_fast(
        self, detector: PIIDetector, text: str
    ) -> None:
        started = time.perf_counter()
        findings = await detector.scan(text)

        # Linear takes milliseconds here; quadratic takes tens of seconds.
        assert time.perf_counter() - started < 2.0
        assert findings == ()

    async def test_finds_address_that_starts_where_the_last_one_ended(
        self, detector: PIIDetector
    ) -> None:
        findings = await detector.scan("a@bb.cc.d@e.ff")

        assert [f.location for f in findings] == ["text[0:7]", "text[7:14]"]

    async def test_reports_the_same_addresses_as_a_plain_regex_search(
        self, detector: PIIDetector
    ) -> None:
        plain = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
        rng = random.Random(1234)
        for _ in range(3000):
            text = "".join(rng.choices("ab1.@-_ %+,", k=rng.randint(0, 40)))
            expected = [f"text[{m.start()}:{m.end()}]" for m in plain.finditer(text)]

            findings = await detector.scan(text)

            emails = [
                f.location for f in findings if f.matched_pattern == "email_address"
            ]
            assert emails == expected, text
