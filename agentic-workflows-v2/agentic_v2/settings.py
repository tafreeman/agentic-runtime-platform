"""Centralised application settings.

All environment variable reads for agentic_v2 core modules go through this
module.  Uses pydantic-settings so the app fails fast at startup when a
required variable is missing, and so that precedence is documented in one
place.

Precedence (highest to lowest):
1. Actual environment variables (``os.environ``)
2. ``.env`` file at the repo root (loaded by pydantic-settings automatically)
3. Defaults defined on the ``Settings`` class

Usage::

    from agentic_v2.settings import get_settings

    settings = get_settings()
    if settings.agentic_tracing:
        ...
"""

from __future__ import annotations

import logging
import math
import os
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

logger = logging.getLogger(__name__)

_TRUE_LITERALS = frozenset({"1", "true", "yes", "on"})
_FALSE_LITERALS = frozenset({"", "0", "false", "no", "off"})

# Default for ``agentic_ek_provider`` — the EK path is default-on (ADR-023).
# Module-level (not a model class attribute) so the coercion validator's
# unset/unrecognised fallback resolves to the SAME default the Field declares.
# A class-level ``_NAME = True`` would be captured by pydantic as a
# ``ModelPrivateAttr`` wrapper, not the bare bool.
_EK_PROVIDER_DEFAULT = True
_APPROVAL_TIMEOUT_DEFAULT = 1800.0
_TOOL_RECORD_MAX_RESULT_BYTES_DEFAULT = 1024 * 1024


def _coerce_env_flag(raw: Any, *, var_name: str) -> bool:
    """Coerce a bool-ish env var value without raising validation errors."""
    if isinstance(raw, bool):
        return raw
    if raw is None:
        return False
    value = str(raw).strip().lower()
    if value in _TRUE_LITERALS:
        return True
    if value in _FALSE_LITERALS:
        return False
    logger.warning(
        "%s=%r not recognised; treating as False. Accepted: %s (True) or %s (False).",
        var_name,
        raw,
        sorted(_TRUE_LITERALS),
        sorted(_FALSE_LITERALS),
    )
    return False


def is_agentic_no_llm_enabled() -> bool:
    """Read ``AGENTIC_NO_LLM`` directly from the live environment.

    This avoids stale `lru_cache` interactions when tests or long-lived
    processes flip the flag between calls.
    """
    return _coerce_env_flag(os.environ.get("AGENTIC_NO_LLM"), var_name="AGENTIC_NO_LLM")


class Settings(BaseSettings):
    """Typed application settings sourced from environment variables.

    Precedence: env vars > .env file > field defaults.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        env_ignore_empty=True,
    )

    # --- OTEL / tracing ---
    agentic_tracing: bool = Field(default=False, description="Enable OTLP tracing")
    agentic_metrics: bool = Field(
        default=False,
        description=(
            "Enable Prometheus metrics scrape endpoint at /metrics. "
            "Requires opentelemetry-exporter-prometheus (bundled in the "
            "[tracing] install extra). Set AGENTIC_METRICS=1 to activate."
        ),
    )
    agentic_trace_sensitive: bool = Field(
        default=False, description="Include prompt/response content in traces"
    )
    otel_exporter_otlp_endpoint: str = Field(
        default="http://localhost:4317", description="OTLP exporter endpoint"
    )
    otel_exporter_otlp_protocol: str = Field(
        default="grpc", description="OTLP protocol: grpc or http/protobuf"
    )
    otel_service_name: str = Field(
        default="agentic-workflows-v2", description="Service name for traces"
    )

    # --- Agent loader ---
    agentic_external_agents_dir: str | None = Field(
        default=None, description="Directory containing external agent definitions"
    )

    # --- Runtime ---
    shell: str = Field(
        default="/bin/bash", description="Shell for subprocess execution"
    )

    # --- LLM placeholder mode ---
    agentic_no_llm: bool = Field(
        default=False,
        description=(
            "When true, get_client() and get_chat_model() both install a "
            "deterministic placeholder so demos and CI can run without API "
            "keys. The native-engine path (get_client()) has no extra "
            "dependencies. The LangChain-adapter path (get_chat_model()) "
            "still requires the [langchain] install extra — without it, "
            "get_chat_model() raises ImportError even under the flag. "
            "Accepted string values (case-insensitive): '1'/'true'/'yes'/"
            "'on' are True; ''/'0'/'false'/'no'/'off' are False; unknown "
            "values are coerced to False with a logged warning. See "
            "docs/NO_LLM_MODE.md."
        ),
    )

    # --- LLM cost control ---
    agentic_token_budget: int | None = Field(
        default=None,
        description=(
            "Optional cumulative token cap installed on the shared "
            "native-engine LLM client singleton (models.client.get_client()) "
            "via LLMClientWrapper.set_budget(). The client is a process-wide "
            "singleton, so this budget is NOT scoped per workflow run — "
            "every call routed through get_client() counts against the same "
            "cap for the life of the process. A call whose estimated cost "
            "would exceed the remaining budget raises ValueError before (or "
            "immediately after, on the EK provider path) dispatch. Unset "
            "(default, None) installs no budget: unlimited, matching prior "
            "behaviour. Skipped entirely under AGENTIC_NO_LLM (mirrors "
            "agentic_sanitize_agent_loop) so demos/CI never hit a spurious "
            "'budget exceeded' on cost-free placeholder calls. Set via "
            "AGENTIC_TOKEN_BUDGET to a positive integer; zero, negative, or "
            "unparseable values are coerced to None (disabled) with a "
            "logged warning rather than silently blocking every LLM call."
        ),
    )

    @field_validator("agentic_token_budget", mode="before")
    @classmethod
    def _coerce_token_budget(cls, v: Any) -> int | None:
        """Normalise ``AGENTIC_TOKEN_BUDGET``, failing safe to disabled (None).

        A cap of zero or below would silently block every subsequent LLM
        call in production; an unparseable value would otherwise surface as
        an opaque ``ValidationError`` at startup. Both fail safe to "no
        budget" (unlimited — the historical default) with a logged warning,
        so a typo'd env var shows up in the log rather than as a mysterious
        outage or a crash-at-boot.
        """
        if v is None:
            return None
        if isinstance(v, str) and not v.strip():
            # A blank env var (AGENTIC_TOKEN_BUDGET=) means "unset", not a typo —
            # return None silently rather than warning on an empty string.
            return None
        if isinstance(v, bool):
            # bool is an int subclass — reject rather than silently
            # accepting True/False as a 1/0 token cap.
            logger.warning(
                "AGENTIC_TOKEN_BUDGET=%r is a boolean, not a token count; "
                "treating as unset (no budget).",
                v,
            )
            return None
        try:
            budget = int(str(v).strip())
        except (TypeError, ValueError):
            logger.warning(
                "AGENTIC_TOKEN_BUDGET=%r is not a valid integer; treating as "
                "unset (no budget).",
                v,
            )
            return None
        if budget <= 0:
            logger.warning(
                "AGENTIC_TOKEN_BUDGET=%s must be a positive integer; "
                "treating as unset (no budget).",
                budget,
            )
            return None
        return budget

    # --- ADR-023 Phase 5b: EK provider hot-path switch ---
    agentic_ek_provider: bool = Field(
        default=True,
        description=(
            "ADR-023 Option A hot-path switch. When true, "
            "LLMClientWrapper.complete() routes through the ExecutionKit "
            "LLMProvider shim (SmartRouterProvider -> backend.complete_chat) "
            "instead of the legacy text complete() path. DEFAULT ON (ADR-023): "
            "the EK provider path is now the default. The two earlier blockers "
            "that forced a 2026-05-31 revert are resolved — the "
            "AGENTIC_EK_PROVIDER + get_settings lru_cache test-isolation leak "
            "(now bracketed by the conftest provider-cache reset) and the hang "
            "in the EK-default path (the EK branch is dispatched in an "
            "undecorated complete() wrapper that early-returns before the "
            "retry_with_jitter boundary, so an EK RateLimitError no longer "
            "triggers a multi-second backoff sleep). Force the legacy rollback "
            "path with AGENTIC_EK_PROVIDER=0. Accepted string values mirror "
            "AGENTIC_NO_LLM: '1'/'true'/'yes'/'on' are True; "
            "''/'0'/'false'/'no'/'off' are False; unknown values are coerced "
            "to False with a logged warning."
        ),
    )

    @field_validator("agentic_ek_provider", mode="before")
    @classmethod
    def _coerce_ek_provider_flag(cls, v: Any) -> bool:
        """Normalise ``AGENTIC_EK_PROVIDER`` env values.

        Mirrors :meth:`_coerce_no_llm_flag` so an unusual string never
        surfaces as an opaque ``ValidationError`` at the first LLM call. The
        flag is default-ON (ADR-023), so an unset/None value resolves to the
        default (``True``), NOT ``False`` — only an explicit false-literal
        ('0'/'false'/'no'/'off'/'') forces the legacy path off. An
        unrecognised string also falls back to the default (``True``) with a
        logged warning so operators find out via the log, not a crash.
        """
        if isinstance(v, bool):
            return v
        if v is None:
            return _EK_PROVIDER_DEFAULT
        s = str(v).strip().lower()
        if s in _TRUE_LITERALS:
            return True
        if s in _FALSE_LITERALS:
            return False
        logger.warning(
            "AGENTIC_EK_PROVIDER=%r not recognised; treating as the default "
            "(%s). Accepted: %s (True) or %s (False).",
            v,
            _EK_PROVIDER_DEFAULT,
            sorted(_TRUE_LITERALS),
            sorted(_FALSE_LITERALS),
        )
        return _EK_PROVIDER_DEFAULT

    # --- Governance: human approval gates (P1 #12) ---
    agentic_require_tool_approval: bool = Field(
        default=False,
        description=(
            "Global human-approval override. When TRUE, EVERY tool call is "
            "gated by the registered ApprovalProvider before it executes "
            "(see agentic_v2.governance.approval). DEFAULT OFF so existing "
            "flows are unaffected — the real default posture change comes from "
            "the per-tool requires_approval=True flags on high-impact builtins "
            "(shell/shell_exec/execute_python, file_write/file_delete/"
            "file_move/file_copy/directory_create, http/http_post), which gate "
            "those tools regardless of this flag. FAIL-CLOSED: a gated tool "
            "with no provider registered is DENIED, never executed."
        ),
    )
    agentic_approval_required_tools: str = Field(
        default="",
        description=(
            "Comma-separated extra tool names to gate behind human approval, "
            "in addition to the per-tool requires_approval flags. Example: "
            "'git_commit,deploy'. Empty by default (no extra tools gated). "
            "Whitespace around names is ignored. Like all approval triggers, "
            "this is OR'd with the per-tool flag and the global "
            "AGENTIC_REQUIRE_TOOL_APPROVAL override."
        ),
    )
    agentic_approval_timeout_seconds: float = Field(
        default=_APPROVAL_TIMEOUT_DEFAULT,
        description=(
            "Max seconds to wait for the registered ApprovalProvider to decide "
            "before failing closed (DENIED). Bounds a hung or unreachable "
            "provider so it cannot block a gated tool indefinitely and burn the "
            "step's whole timeout budget. Default 1800 (30 min) is generous for "
            "a human approver; set to 0 or a negative value to disable the "
            "timeout and wait indefinitely (the prior behavior). A non-finite "
            "value (nan/inf) is coerced back to the default. FAIL-CLOSED: a "
            "timeout DENIES the call, it is never executed."
        ),
    )

    agentic_approval_queue: bool = Field(
        default=False,
        description=(
            "Opt-in in-memory per-run approval queue (ADR-067). When TRUE, the "
            "FastAPI server registers ApprovalQueue as the process-wide "
            "ApprovalProvider at startup so developers can approve or deny "
            "gated tool calls from the dashboard. DEFAULT OFF so unattended "
            "runs keep fail-closed behavior and do not wait for human input."
        ),
    )
    agentic_approval_max_pending: int | None = Field(
        default=None,
        description=(
            "Maximum number of pending tool approval requests held concurrently "
            "in ApprovalQueue. When unset (default, None), defaults to half of "
            "the default ThreadPoolExecutor size so waiting LangGraph steps "
            "cannot starve the worker pool. Non-positive or unparseable values "
            "fall back to None (the default cap) with a logged warning."
        ),
    )

    @field_validator("agentic_approval_queue", mode="before")
    @classmethod
    def _coerce_approval_queue_flag(cls, v: Any) -> bool:
        """Normalise ``AGENTIC_APPROVAL_QUEUE`` (default False)."""
        return _coerce_env_flag(v, var_name="AGENTIC_APPROVAL_QUEUE")

    @field_validator("agentic_approval_max_pending", mode="before")
    @classmethod
    def _coerce_approval_max_pending(cls, v: Any) -> int | None:
        """Normalise ``AGENTIC_APPROVAL_MAX_PENDING``, failing safe to None."""
        if v is None:
            return None
        if isinstance(v, str) and not v.strip():
            return None
        if isinstance(v, bool):
            logger.warning(
                "AGENTIC_APPROVAL_MAX_PENDING=%r is a boolean, not a positive "
                "integer; using default cap.",
                v,
            )
            return None
        try:
            cap = int(str(v).strip())
        except (TypeError, ValueError):
            logger.warning(
                "AGENTIC_APPROVAL_MAX_PENDING=%r is not a valid integer; "
                "using default cap.",
                v,
            )
            return None
        if cap <= 0:
            logger.warning(
                "AGENTIC_APPROVAL_MAX_PENDING=%s must be a positive integer; "
                "using default cap.",
                cap,
            )
            return None
        return cap

    @field_validator("agentic_approval_timeout_seconds", mode="after")
    @classmethod
    def _finite_approval_timeout(cls, v: float) -> float:
        """Coerce a non-finite approval timeout back to the protective default.

        A non-finite value silently disables the gate: ``nan > 0`` is ``False``
        (so the bound is skipped and the gate waits forever) and ``inf`` routes
        through ``asyncio.wait_for`` with no effective bound. Rather than let a
        bad env value disable the safety, fall back to the default and log it so
        operators find out via the log, not a silent hang. Use ``0`` or a
        negative value to disable the timeout explicitly.
        """
        if not math.isfinite(v):
            logger.warning(
                "AGENTIC_APPROVAL_TIMEOUT_SECONDS=%s is not finite; using the "
                "default %.0fs. Set 0 or a negative value to disable the timeout "
                "explicitly.",
                v,
                _APPROVAL_TIMEOUT_DEFAULT,
            )
            return _APPROVAL_TIMEOUT_DEFAULT
        return v

    # --- Security: agent-loop sanitization ---
    agentic_sanitize_agent_loop: bool = Field(
        default=True,
        description=(
            "Attach inbound/outbound sanitization to the shared LLM client "
            "returned by models.get_client(), so per-step agent-loop calls — "
            "including tool outputs and retrieved content fed back to the "
            "model (the indirect prompt-injection vector) — are guarded, not "
            "just the HTTP request boundary. Also governs secret masking of "
            "each LangGraph step's final response "
            "(agentic_v2.langchain.response_sanitization), whose agents never "
            "call that client, and the check on what LangGraph tools "
            "return. DEFAULT ON. Skipped automatically "
            "under AGENTIC_NO_LLM (placeholder mode). Set "
            "AGENTIC_SANITIZE_AGENT_LOOP=0 to disable. Accepted string values "
            "mirror AGENTIC_NO_LLM; unrecognised values fail safe to True so "
            "sanitization stays on."
        ),
    )

    @field_validator("agentic_sanitize_agent_loop", mode="before")
    @classmethod
    def _coerce_sanitize_agent_loop_flag(cls, v: Any) -> bool:
        """Normalise ``AGENTIC_SANITIZE_AGENT_LOOP``, failing safe to True.

        Unlike the other bool flags this defaults to ON, so an unset or
        unrecognised value must resolve to ``True`` (keep sanitization on)
        rather than the ``False`` that :func:`_coerce_env_flag` returns.
        """
        if isinstance(v, bool):
            return v
        if v is None:
            return True
        s = str(v).strip().lower()
        if s in _TRUE_LITERALS:
            return True
        if s in _FALSE_LITERALS:
            return False
        logger.warning(
            "AGENTIC_SANITIZE_AGENT_LOOP=%r not recognised; treating as True "
            "(fail-safe — sanitization stays on). Accepted: %s (True) or %s "
            "(False).",
            v,
            sorted(_TRUE_LITERALS),
            sorted(_FALSE_LITERALS),
        )
        return True

    @field_validator("agentic_no_llm", mode="before")
    @classmethod
    def _coerce_no_llm_flag(cls, v: Any) -> bool:
        """Normalise ``AGENTIC_NO_LLM`` env values.

        Pydantic's default bool parser raises ``ValidationError`` on
        unusual strings (``"2"``, stray whitespace, ``"yes"`` in some
        versions), which would surface as an opaque traceback at the
        first LLM call.  We accept the conservative set of literals
        documented in the field description and coerce everything else
        to ``False`` with a warning so operators find out via the log,
        not via a crash (Sprint B #5 follow-up review P2).
        """
        return _coerce_env_flag(v, var_name="AGENTIC_NO_LLM")

    # --- Logging ---
    log_format: str = Field(
        default="text",
        description="Log output format: 'text' (default) or 'json'",
    )
    audit_log_enabled: bool = Field(
        default=False,
        description="Enable tamper-evident audit logging for auth and workflow events.",
    )
    audit_log_backend: str = Field(
        default="file",
        description="Audit log backend: 'file' or 'redis'.",
    )
    audit_log_file_path: str = Field(
        default=".agentic_audit.jsonl",
        description="JSONL file path for append-only audit records.",
    )
    audit_log_redis_stream: str = Field(
        default="agentic:audit",
        description="Redis Stream key for audit records when audit_log_backend='redis'.",
    )
    audit_log_max_events: int = Field(
        default=10000,
        description="Maximum audit events retained by bounded backends such as Redis.",
    )

    @field_validator("log_format", mode="before")
    @classmethod
    def _validate_log_format(cls, v: Any) -> str:
        """Ensure log_format is either 'text' or 'json'."""
        if v is None:
            return "text"
        s = str(v).strip().lower()
        if s not in {"text", "json"}:
            logger.warning(
                "LOG_FORMAT=%r not recognised; treating as 'text'. "
                "Accepted values: 'text' or 'json'.",
                v,
            )
            return "text"
        return s

    @field_validator("audit_log_backend", mode="before")
    @classmethod
    def _validate_audit_log_backend(cls, v: Any) -> str:
        """Ensure audit_log_backend is either 'file' or 'redis'."""
        if v is None:
            return "file"
        s = str(v).strip().lower()
        if s not in {"file", "redis"}:
            logger.warning(
                "AUDIT_LOG_BACKEND=%r not recognised; treating as 'file'. "
                "Accepted values: 'file' or 'redis'.",
                v,
            )
            return "file"
        return s

    # --- HTTP API authentication: OIDC JWT verifier ---
    agentic_oidc_enabled: bool = Field(
        default=False,
        description="Enable OIDC JWT bearer-token authentication for HTTP API routes",
    )
    agentic_oidc_issuer: str | None = Field(
        default=None,
        description="Expected JWT issuer URL when OIDC auth is enabled",
    )
    agentic_oidc_audience: str | None = Field(
        default=None,
        description="Expected JWT audience when OIDC auth is enabled",
    )
    agentic_oidc_jwks_url: str | None = Field(
        default=None,
        description="OIDC JWKS URL used to resolve JWT signing keys",
    )
    # NoDecode keeps pydantic-settings from JSON-decoding the env value (a
    # bare "RS256,HS256" is not JSON); the before-validator below does the
    # comma split instead. The declared type stays list[str] so downstream
    # consumers (e.g. PyJWT's algorithms=...) never see a raw string.
    agentic_oidc_algorithms: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["RS256"],
        description="Comma-separated JWT signing algorithm allowlist",
    )
    agentic_oidc_jwks_cache_seconds: int = Field(
        default=300,
        description="JWKS cache TTL in seconds",
    )
    agentic_oidc_jwks_timeout_seconds: float = Field(
        default=5.0,
        description="Timeout in seconds for JWKS fetches",
    )
    agentic_oidc_leeway_seconds: int = Field(
        default=60,
        description="Allowed JWT clock skew in seconds for exp/nbf validation",
    )

    @field_validator("agentic_oidc_algorithms", mode="before")
    @classmethod
    def _parse_oidc_algorithms(cls, v: Any) -> list[str]:
        """Parse ``AGENTIC_OIDC_ALGORITHMS`` as a comma-separated allowlist."""
        if v is None:
            return ["RS256"]
        if isinstance(v, str):
            values = [item.strip() for item in v.split(",") if item.strip()]
            return values or ["RS256"]
        if isinstance(v, list):
            return [str(item).strip() for item in v if str(item).strip()]
        return ["RS256"]

    # --- Tool: file operations ---
    agentic_file_base_dir: str | None = Field(
        default=None,
        description=(
            "Base directory (sandbox root) for file operations and the git "
            "tools' cwd"
        ),
    )

    # --- Tool: HTTP operations ---
    agentic_block_private_ips: bool = Field(
        default=True,
        description=(
            "Block HTTP requests to private/loopback IPs (SSRF protection). "
            "Default ON — set AGENTIC_BLOCK_PRIVATE_IPS=0 to opt out (not recommended "
            "unless workflows legitimately reach internal services and you have applied "
            "compensating network-layer controls)."
        ),
    )

    # --- Tool: memory operations ---
    agentic_memory_path: str | None = Field(
        default=None, description="Path to persistent memory store"
    )

    # --- MCP ---
    max_mcp_output_tokens: int | None = Field(
        default=None, description="Token budget cap for MCP tool output"
    )

    # --- Redis shared state ---
    redis_url: str | None = Field(
        default=None,
        description=(
            "Redis URL for shared state across workers "
            "(e.g. 'redis://localhost:6379/0'). When set, SmartModelRouter "
            "persists circuit breaker state to Redis for cross-worker "
            "consistency. When unset, falls back to local file persistence."
        ),
    )
    redis_circuit_breaker_prefix: str = Field(
        default="agentic:cb:",
        description="Redis key prefix for circuit breaker state",
    )
    redis_circuit_breaker_ttl: int = Field(
        default=3600,
        description="TTL in seconds for circuit breaker keys in Redis (default 1h)",
    )

    # --- WebSocket replay store ---
    replay_store_backend: str = Field(
        default="auto",
        description=(
            "Replay store backend for WebSocket event history: "
            "'redis' (requires redis_url), 'sqlite' (requires aiosqlite), "
            "'memory' (in-process, no persistence), or 'auto' "
            "(tries redis → sqlite → memory in order of availability)."
        ),
    )
    replay_store_ttl: int = Field(
        default=14400,
        description="TTL in seconds for replay event keys in Redis (default 4 hours).",
    )
    replay_store_max_events: int = Field(
        default=500,
        description="Maximum events retained per run in the replay buffer.",
    )
    replay_sqlite_path: str = Field(
        default="",
        description=(
            "Filesystem path for the SQLite replay store database file. "
            "Empty string (the default) resolves to an absolute path anchored "
            "at the repo root ('<repo>/.agentic_replay.db') via "
            "replay_store.DEFAULT_SQLITE_PATH, matching how run_logger.py "
            "anchors its default runs/ dir — never the process CWD, which is "
            "unpredictable across multi-process/Windows setups. Set an "
            "explicit absolute path to override."
        ),
    )
    replay_store_retention_seconds: int = Field(
        default=3600,
        description=(
            "Grace period (seconds) after a run's terminal event "
            "(workflow_end/error) before its replay data is purged. Applies "
            "to BOTH the in-process ConnectionManager.event_buffers cache "
            "(cleared via a delayed asyncio task) and durable SqliteReplayStore "
            "rows (purged lazily on append/get_events/initialize). Keeps "
            "replay data available for late-joining clients briefly after "
            "completion while bounding unbounded growth. Default 3600s (1h). "
            "RedisReplayStore uses the separate replay_store_ttl setting "
            "(default 4h) for its native key EXPIRE; the two are intentionally "
            "independent since Redis TTL is a hard eviction, not a grace period."
        ),
    )

    # --- LangGraph checkpointing ---
    agentic_checkpointer_url: str | None = Field(
        default=None,
        description=(
            "PostgreSQL connection URL for LangGraph checkpointing "
            "(e.g. 'postgresql://user:pass@host:5432/db'). "
            "When set, WorkflowRunner uses AsyncPostgresSaver instead of the "
            "default in-memory MemorySaver.  Requires the [postgres] extra: "
            "pip install 'agentic-workflows-v2[postgres]'."
        ),
    )

    # --- Opt-in tool-call recording (ADR-063) ---
    agentic_tool_record_dir: Path | None = Field(
        default=None,
        description=(
            "Directory where opt-in per-run tool_calls.jsonl files are written "
            "against EvalKit's tool-call-record.v1 schema (ADR-063). Unset "
            "(default, None) disables recording completely so runtime behavior "
            "is byte-identical. Recorded files hold unredacted tool arguments "
            "and results (mode 0600 on POSIX); treat this directory as sensitive."
        ),
    )
    agentic_tool_record_max_result_bytes: int = Field(
        default=_TOOL_RECORD_MAX_RESULT_BYTES_DEFAULT,
        description=(
            "Maximum UTF-8 byte length of a recorded tool-call result in "
            "tool_calls.jsonl before trailing truncation with "
            "'...[truncated N chars]' (default 1048576 / 1 MiB). Arguments are "
            "never truncated. Non-positive or unparseable values fail safe to "
            "the 1 MiB default with a logged warning."
        ),
    )

    @field_validator("agentic_tool_record_dir", mode="before")
    @classmethod
    def _coerce_tool_record_dir(cls, v: Any) -> Path | None:
        """Normalise ``AGENTIC_TOOL_RECORD_DIR`` so blank strings disable recording."""
        if v is None:
            return None
        if isinstance(v, Path):
            return v if str(v).strip() else None
        raw = str(v).strip()
        if not raw:
            return None
        return Path(raw)

    @field_validator("agentic_tool_record_max_result_bytes", mode="before")
    @classmethod
    def _coerce_tool_record_max_result_bytes(cls, v: Any) -> int:
        """Normalise ``AGENTIC_TOOL_RECORD_MAX_RESULT_BYTES``, failing safe to 1 MiB."""
        if v is None:
            return _TOOL_RECORD_MAX_RESULT_BYTES_DEFAULT
        if isinstance(v, str) and not v.strip():
            return _TOOL_RECORD_MAX_RESULT_BYTES_DEFAULT
        if isinstance(v, bool):
            logger.warning(
                "AGENTIC_TOOL_RECORD_MAX_RESULT_BYTES=%r is a boolean, not a byte "
                "count; using the default %d bytes.",
                v,
                _TOOL_RECORD_MAX_RESULT_BYTES_DEFAULT,
            )
            return _TOOL_RECORD_MAX_RESULT_BYTES_DEFAULT
        try:
            limit = int(str(v).strip())
        except (TypeError, ValueError):
            logger.warning(
                "AGENTIC_TOOL_RECORD_MAX_RESULT_BYTES=%r is not a valid integer; "
                "using the default %d bytes.",
                v,
                _TOOL_RECORD_MAX_RESULT_BYTES_DEFAULT,
            )
            return _TOOL_RECORD_MAX_RESULT_BYTES_DEFAULT
        if limit <= 0:
            logger.warning(
                "AGENTIC_TOOL_RECORD_MAX_RESULT_BYTES=%s must be a positive integer; "
                "using the default %d bytes.",
                limit,
                _TOOL_RECORD_MAX_RESULT_BYTES_DEFAULT,
            )
            return _TOOL_RECORD_MAX_RESULT_BYTES_DEFAULT
        return limit

    # --- Opt-in live blocking for test/verifier file writes ---
    agentic_block_test_file_writes: bool = Field(
        default=False,
        description=(
            "Opt-in live guard that blocks file_write (and destructive file "
            "builtins) from modifying test files, conftest.py, or paths in "
            "AGENTIC_PROTECTED_PATHS. DEFAULT OFF so v1 integrity runs record "
            "and audit test edits first before enabling live blocking."
        ),
    )
    agentic_protected_paths: str = Field(
        default="",
        description=(
            "Comma-separated path prefixes protected when "
            "AGENTIC_BLOCK_TEST_FILE_WRITES is enabled (for example "
            "'/eval/eval.sh,/verifier/,tests/oracle/'). Empty by default."
        ),
    )

    @field_validator("agentic_block_test_file_writes", mode="before")
    @classmethod
    def _coerce_block_test_file_writes_flag(cls, v: Any) -> bool:
        """Normalise ``AGENTIC_BLOCK_TEST_FILE_WRITES`` (default False)."""
        if isinstance(v, bool):
            return v
        if v is None:
            return False
        s = str(v).strip().lower()
        if s in _TRUE_LITERALS:
            return True
        if s in _FALSE_LITERALS:
            return False
        logger.warning(
            "AGENTIC_BLOCK_TEST_FILE_WRITES=%r not recognised; treating as False. "
            "Accepted: %s (True) or %s (False).",
            v,
            sorted(_TRUE_LITERALS),
            sorted(_FALSE_LITERALS),
        )
        return False


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the cached application settings singleton."""
    return Settings()
