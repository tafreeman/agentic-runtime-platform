"""Placeholder and code-reference false positives in the inbound sanitizer.

The nightly live eval blocked on scaffolding the model wrote itself
(``postgresql://user:password@localhost``, ``API_KEY=your_api_key_here``,
``HTTPBearer``) and on a lone high-entropy identifier, which classified as
``requires_approval`` with no approval path. Every relaxation here is paired
with a case showing that a real secret of the same kind is still caught.

Real-looking values are built by concatenation so the repo's own secret
scanners do not trip on this file.
"""

from __future__ import annotations

import logging

import pytest

from agentic_v2.contracts.sanitization import Classification
from agentic_v2.middleware.detectors.secrets import SecretDetector
from agentic_v2.middleware.policy import PolicyConfig
from agentic_v2.middleware.sanitization import SanitizationMiddleware
from agentic_v2.models.router import ModelTier
from agentic_v2.models.sanitization_dispatch import sanitize_prompt

_REAL_PASSWORD = "Xk9" + "mQ2vL8pR"
_REAL_KEY = "sk_" + "live_" + "ABCDEFGHIJKLMNOPabcdefghijklmno"
_REAL_JWT = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
    "eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U"
)


async def _patterns(text: str) -> list[str]:
    return [f.matched_pattern for f in await SecretDetector().scan(text)]


# --- connection_string ------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://user:password@localhost:5432/app",
        "postgres://postgres:postgres@db:5432/app",
        "postgresql://username:password@localhost/app",
        "postgresql://<user>:<password>@localhost/app",
        "postgresql://app:${DB_PASSWORD}@db:5432/app",
        "postgresql://app:$DB_PASSWORD@db:5432/app",
        "mysql://root:changeme@db/app",
        "mysql://app:your_password_here@db/app",
        "redis://:change-me@cache:6379/0",
    ],
)
async def test_connection_string_placeholder_not_flagged(url: str) -> None:
    assert "connection_string" not in await _patterns(f"DATABASE_URL={url}")


@pytest.mark.parametrize(
    "url",
    [
        f"postgresql://app:{_REAL_PASSWORD}@db.prod:5432/app",
        f"postgresql://app:Xk9%23{_REAL_PASSWORD}@db.prod:5432/app",
        "postgres://user:pass@host:5432/db",
        "mongodb://admin:password123@localhost:27017/mydb",
        # A placeholder word with a real suffix is not a placeholder.
        "postgresql://app:password" + "Xk9mQ2@db/app",
        # A placeholder user does not excuse a real password.
        f"postgresql://user:{_REAL_PASSWORD}@db/app",
    ],
)
async def test_connection_string_real_credential_still_flagged(url: str) -> None:
    assert "connection_string" in await _patterns(f"DATABASE_URL={url}")


# --- generic_api_key --------------------------------------------------------


@pytest.mark.parametrize(
    "line",
    [
        "API_KEY=your_api_key_here",
        "API_KEY=your_api_key_here_replace_me",
        'api_key = "your-api-key-here-please"',
        "api_key = os.environ.get('STORAGE_API_KEY')",
        "api_key = os.getenv('STORAGE_API_KEY', '')",
        "apiKey: process.env.STORAGE_API_KEY_PRIMARY",
        "api_key = settings.STORAGE_API_KEY_PRIMARY",
        "api_key: ${STORAGE_API_KEY_PRIMARY}",
        "api_key=xxxxxxxxxxxxxxxxxxxx",
        "api_key = <YOUR_STORAGE_API_KEY_HERE>",
    ],
)
async def test_api_key_placeholder_or_reference_not_flagged(line: str) -> None:
    assert "generic_api_key" not in await _patterns(line)


@pytest.mark.parametrize(
    "line",
    [
        f"api_key = {_REAL_KEY}",
        "API-KEY: abcdef1234567890abcdef1234567890",
        f'api_key = "{_REAL_KEY}"',
        # A literal that merely starts like a code reference is still a literal.
        "api_key = settingsAbCdEf1234567890xyz",
        f"API_KEY=your_{_REAL_KEY}",
    ],
)
async def test_api_key_literal_still_flagged(line: str) -> None:
    assert "generic_api_key" in await _patterns(line)


# --- bearer_token -----------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "Use bearer authentication via OAuth2PasswordBearer",
        "security = HTTPBearer()",
        "from fastapi.security import HTTPBearer\nscheme = HTTPBearer(auto_error=False)",
        "The bearer token is sent in the header",
    ],
)
async def test_bearer_prose_and_identifiers_not_flagged(text: str) -> None:
    assert "bearer_token" not in await _patterns(text)


@pytest.mark.parametrize(
    "text",
    [
        f"Authorization: Bearer {_REAL_JWT}",
        f"curl -H 'authorization: bearer {_REAL_JWT}'",
        # Shortest token the pattern accepts (16 characters).
        "Authorization: Bearer abcd1234efgh5678",
    ],
)
async def test_bearer_real_token_still_flagged(text: str) -> None:
    assert "bearer_token" in await _patterns(text)


# --- high_entropy -----------------------------------------------------------

_ENTROPY_ONLY = "avatarUploadSessionIdentifierToken_Xk9fQ2LmZpR7vB3nTaYw"


async def test_lone_high_entropy_finding_is_redacted_not_requires_approval() -> None:
    result = await SanitizationMiddleware.default().process(f"id = {_ENTROPY_ONLY}")

    assert [f.matched_pattern for f in result.findings] == ["high_entropy"]
    assert result.classification == Classification.REDACTED
    assert result.is_safe


async def test_high_entropy_action_stays_configurable() -> None:
    strict = SanitizationMiddleware.with_policy(
        PolicyConfig(high_entropy_action=Classification.REQUIRES_APPROVAL)
    )

    result = await strict.process(f"id = {_ENTROPY_ONLY}")

    assert result.classification == Classification.REQUIRES_APPROVAL
    assert not result.is_safe


async def test_entropy_does_not_soften_a_real_secret_beside_it() -> None:
    result = await SanitizationMiddleware.default().process(
        f"id = {_ENTROPY_ONLY}\napi_key = {_REAL_KEY}"
    )

    assert result.classification == Classification.BLOCKED


_OPAQUE = "AKIAstyle_wJalrXUtnFEMI_K7MDENG_bPxRfiCYzEXAMPLEKEYq9"
_OPAQUE_2 = "Qz8vLm2Xk9fR7bT3nYwAeUi5HpDc4JsGo1"


async def test_inbound_redaction_masks_the_high_entropy_span() -> None:
    result = await SanitizationMiddleware.default().process(f"use secret {_OPAQUE}")

    assert result.classification == Classification.REDACTED
    assert [f.matched_pattern for f in result.findings] == ["high_entropy"]
    assert result.sanitized_text is not None
    assert _OPAQUE not in result.sanitized_text
    assert "[REDACTED:high_entropy_string]" in result.sanitized_text


async def test_inbound_redaction_preserves_surrounding_text() -> None:
    result = await SanitizationMiddleware.default().process(f"before {_OPAQUE} after")

    assert result.sanitized_text == "before [REDACTED:high_entropy_string] after"


async def test_inbound_redaction_masks_every_entropy_token() -> None:
    result = await SanitizationMiddleware.default().process(
        f"a={_OPAQUE} b={_OPAQUE_2}"
    )

    assert result.sanitized_text is not None
    assert _OPAQUE not in result.sanitized_text
    assert _OPAQUE_2 not in result.sanitized_text
    assert result.sanitized_text.count("[REDACTED:high_entropy_string]") == 2


async def test_strict_policy_leaves_text_alone_for_approval() -> None:
    strict = SanitizationMiddleware.with_policy(
        PolicyConfig(high_entropy_action=Classification.REQUIRES_APPROVAL)
    )

    result = await strict.process(f"use secret {_OPAQUE}")

    assert result.classification == Classification.REQUIRES_APPROVAL
    assert not result.is_safe


async def test_sanitize_prompt_returns_prompt_without_the_token() -> None:
    prompt = await sanitize_prompt(
        f"use secret {_OPAQUE}",
        source="test",
        tier=next(iter(ModelTier)),
        sanitization=SanitizationMiddleware.default(),
    )

    assert _OPAQUE not in prompt
    assert prompt.startswith("use secret ")


# --- whole-snippet behaviour through the default middleware -----------------

_SCAFFOLD = """\
# docker-compose.yml
services:
  db:
    image: postgres:16
    environment:
      POSTGRES_PASSWORD: postgres

# .env.example
API_KEY=your_api_key_here
DATABASE_URL=postgresql://user:password@localhost:5432/app

# app/security.py
from fastapi.security import HTTPBearer

security = HTTPBearer()  # bearer authentication for the API
api_key = os.environ.get("STORAGE_API_KEY")
"""


async def test_generated_scaffold_passes_default_middleware() -> None:
    result = await SanitizationMiddleware.default().process(_SCAFFOLD)

    assert result.is_safe, [f.matched_pattern for f in result.findings]


async def test_scaffold_with_one_real_secret_still_blocks() -> None:
    leaked = _SCAFFOLD.replace(
        "postgresql://user:password@localhost:5432/app",
        f"postgresql://app:{_REAL_PASSWORD}@db.prod:5432/app",
    )

    result = await SanitizationMiddleware.default().process(leaked)

    assert result.classification == Classification.BLOCKED
    assert [f.matched_pattern for f in result.findings if f.severity != "medium"] == [
        "connection_string"
    ]


# --- logging ----------------------------------------------------------------


async def test_block_logs_detector_and_pattern_names_never_the_secret(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING, logger="agentic_v2.middleware.base"):
        await SanitizationMiddleware.default().process(f"api_key = {_REAL_KEY}")

    text = caplog.text
    assert "secret_detector" in text
    assert "generic_api_key" in text
    assert _REAL_KEY not in text


async def test_requires_approval_logs_pattern_names_never_the_value(
    caplog: pytest.LogCaptureFixture,
) -> None:
    strict = SanitizationMiddleware.with_policy(
        PolicyConfig(high_entropy_action=Classification.REQUIRES_APPROVAL)
    )

    with caplog.at_level(logging.WARNING, logger="agentic_v2.middleware.base"):
        await strict.process(f"id = {_ENTROPY_ONLY}")

    assert "requires approval" in caplog.text
    assert "high_entropy" in caplog.text
    assert _ENTROPY_ONLY not in caplog.text
