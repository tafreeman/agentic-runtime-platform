"""Runtime-mutable UI settings store.

Persists the settings the web UI manages at runtime — provider endpoint
configurations, model-tier reranking overrides, and model capability tags —
as a small JSON document. Environment variables and
``config/defaults/model_registry.yaml`` remain the deployment-time source of
truth; this store layers user edits on top without touching either.

Secrets never live here: provider entries reference the *name* of an
environment variable (``api_key_env``), not the credential itself.

The default location is ``<repo>/.agentic_ui_settings.json`` (anchored at the
repo root like ``run_logger`` and the SQLite replay store — never the process
CWD). Override with ``AGENTIC_UI_SETTINGS_PATH`` (used by tests).
"""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, field_validator, model_validator

logger = logging.getLogger(__name__)

_DEFAULT_SETTINGS_PATH = (
    Path(__file__).resolve().parents[2] / ".agentic_ui_settings.json"
)

_PROVIDER_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")

# api_key_env must be an environment variable NAME, never the credential.
_ENV_VAR_NAME_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")

# Well-known credential shapes (mirrors server/routes/chat.py). A value that
# *looks* like a token is rejected even when it happens to be a valid env-var
# name — GitHub's ``ghp_...`` tokens, for example, are legal shell identifiers.
_SECRET_SHAPE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^sk-[A-Za-z0-9_-]{8,}$"),
    re.compile(r"^gh[pousr]_[A-Za-z0-9]{16,}$"),
    re.compile(r"^github_pat_[A-Za-z0-9_]{20,}$"),
    re.compile(r"^hf_[A-Za-z0-9]{34,}$"),
    re.compile(r"^nvapi-[A-Za-z0-9_-]{16,}$"),
    re.compile(r"^AIza[0-9A-Za-z_-]{30,}$"),
    re.compile(r"^[0-9a-fA-F]{32,}$"),
)

# Option keys that suggest a raw credential is being smuggled into the store.
_FORBIDDEN_OPTION_KEYS = frozenset({"api_key", "apikey", "token", "secret", "password"})

ProviderType = Literal[
    "openai",
    "anthropic",
    "gh",
    "ollama",
    "foundry_local",
    "custom",
]

# Capability tags the UI offers for model capability editing.
KNOWN_MODEL_CAPABILITIES: tuple[str, ...] = (
    "fast",
    "balanced",
    "reasoning",
    "local",
    "vision",
    "audio",
    "tools",
    "long-context",
)


class ProviderConfig(BaseModel):
    """A single user-configured provider endpoint.

    Attributes:
        id: Stable slug identifying this entry (unique within the store).
        type: Provider family; drives which model-id prefix and builder apply.
        label: Display name shown in the UI.
        base_url: Endpoint URL override (Ollama host, custom OpenAI-compatible
            endpoint, Foundry Local port, ...). None uses the builder default.
        api_key_env: Name of the environment variable holding the credential.
            The credential itself is never persisted.
        default_model: Preferred model id for this provider, or None.
        enabled: Whether the provider participates in routing UI hints.
        options: Non-secret extra properties (org id, API version, default
            sampling params, ...).
    """

    id: str
    type: ProviderType
    label: str = ""
    base_url: str | None = None
    api_key_env: str | None = None
    default_model: str | None = None
    enabled: bool = True
    options: dict[str, Any] = Field(default_factory=dict)

    @field_validator("id")
    @classmethod
    def _validate_id(cls, value: str) -> str:
        if not _PROVIDER_ID_PATTERN.fullmatch(value):
            raise ValueError(
                "Provider id must be a lowercase slug "
                "(letters, digits, '-', '_'; max 64 chars)."
            )
        return value

    @field_validator("base_url")
    @classmethod
    def _validate_base_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().rstrip("/")
        parsed = urlsplit(cleaned)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("Provider base_url must be an absolute HTTP(S) URL.")
        if parsed.username or parsed.password:
            raise ValueError("Provider base_url must not contain credentials.")
        return cleaned

    @field_validator("options")
    @classmethod
    def _reject_secret_options(cls, value: dict[str, Any]) -> dict[str, Any]:
        forbidden = sorted(
            key
            for key in value
            if key.lower().replace("-", "_") in _FORBIDDEN_OPTION_KEYS
        )
        if forbidden:
            raise ValueError(
                f"Provider options must not contain credentials: {forbidden}. "
                "Reference an environment variable via api_key_env instead."
            )
        return value


class ModelPackRef(BaseModel):
    """Immutable reference to one model-pack version."""

    id: str
    version: int = Field(ge=1)

    @field_validator("id")
    @classmethod
    def _validate_id(cls, value: str) -> str:
        if not _PROVIDER_ID_PATTERN.fullmatch(value):
            raise ValueError(
                "Model pack id must be a lowercase slug "
                "(letters, digits, '-', '_'; max 64 chars)."
            )
        return value


class ModelPack(BaseModel):
    """One immutable, versioned routing configuration.

    Updating a logical pack appends another ``ModelPack`` record with the same
    ``id`` and a higher ``version``. Historical records and run provenance
    therefore never depend on mutable current settings.
    """

    id: str
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=500)
    version: int = Field(default=1, ge=1)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    archived: bool = False
    tier_chains: dict[int, list[str]] = Field(default_factory=dict)
    allowed_providers: list[str] = Field(default_factory=list)
    capability_requirements: dict[int, list[str]] = Field(default_factory=dict)
    model_capabilities: dict[str, list[str]] = Field(default_factory=dict)
    judge_model: str | None = Field(default=None, max_length=200)
    source: Literal["effective", "defaults", "explicit", "duplicate", "imported"] = (
        "explicit"
    )

    @field_validator("id")
    @classmethod
    def _validate_id(cls, value: str) -> str:
        if not _PROVIDER_ID_PATTERN.fullmatch(value):
            raise ValueError(
                "Model pack id must be a lowercase slug "
                "(letters, digits, '-', '_'; max 64 chars)."
            )
        return value

    @field_validator("tier_chains", "capability_requirements")
    @classmethod
    def _validate_tier_map(cls, value: dict[int, list[str]]) -> dict[int, list[str]]:
        for tier, entries in value.items():
            if not 0 <= tier <= 5:
                raise ValueError(f"Tier must be between 0 and 5, got {tier}.")
            if any(
                not isinstance(entry, str) or not entry.strip() for entry in entries
            ):
                raise ValueError(f"Tier {tier} contains an empty value.")
            if len(entries) != len(set(entries)):
                raise ValueError(f"Tier {tier} contains duplicate entries.")
        return value

    @field_validator("allowed_providers")
    @classmethod
    def _validate_allowed_providers(cls, value: list[str]) -> list[str]:
        cleaned = [provider.strip() for provider in value]
        if any(not provider for provider in cleaned):
            raise ValueError("Allowed providers must not contain an empty value.")
        if len(cleaned) != len(set(cleaned)):
            raise ValueError("Allowed providers must be unique.")
        return cleaned


class UiSettings(BaseModel):
    """The full persisted UI settings document."""

    version: int = 1
    providers: list[ProviderConfig] = Field(default_factory=list)
    tier_overrides: dict[int, list[str]] = Field(default_factory=dict)
    model_capabilities: dict[str, list[str]] = Field(default_factory=dict)
    model_packs: list[ModelPack] = Field(default_factory=list)
    active_model_pack: ModelPackRef | None = None
    workflow_model_packs: dict[str, ModelPackRef] = Field(default_factory=dict)

    @field_validator("providers")
    @classmethod
    def _unique_provider_ids(cls, value: list[ProviderConfig]) -> list[ProviderConfig]:
        seen: set[str] = set()
        for provider in value:
            if provider.id in seen:
                raise ValueError(f"Duplicate provider id: {provider.id!r}")
            seen.add(provider.id)
        return value

    @field_validator("tier_overrides")
    @classmethod
    def _validate_tiers(cls, value: dict[int, list[str]]) -> dict[int, list[str]]:
        for tier, models in value.items():
            if not 0 <= tier <= 5:
                raise ValueError(f"Tier must be between 0 and 5, got {tier}.")
            if any(not isinstance(m, str) or not m.strip() for m in models):
                raise ValueError(f"Tier {tier} override contains an empty model id.")
        return value

    @model_validator(mode="after")
    def _validate_model_pack_refs(self) -> UiSettings:
        keys = [(pack.id, pack.version) for pack in self.model_packs]
        if len(keys) != len(set(keys)):
            raise ValueError("Duplicate model pack id/version record.")
        known = set(keys)
        refs = [self.active_model_pack, *self.workflow_model_packs.values()]
        for ref in refs:
            if ref is not None and (ref.id, ref.version) not in known:
                raise ValueError(
                    f"Unknown model pack reference: {ref.id!r} version {ref.version}."
                )
        return self


# The provider probe sends ``api_key_env``'s value as a bearer token to the
# provider's ``base_url``, and both come from the settings API. A deny-list of
# known secrets cannot cover every variable a host carries (DATABASE_URL,
# SLACK_BOT_TOKEN...), so a key may only go where the operator already sends
# it, or to a variable the operator reserved for custom endpoints:
#
# - any key to a loopback endpoint (localhost, 127.0.0.0/8, ::1): it never
#   leaves the machine;
# - a vendor key such as MISTRAL_API_KEY to the host the operator set in the
#   matching MISTRAL_BASE_URL / _ENDPOINT / _HOST variable, the pairing
#   .env.example documents (an https endpoint may not be downgraded);
# - an ARP_PROVIDER_* variable to any endpoint.
#
# The server's own AGENTIC_* variables are never bindable.
CUSTOM_ENDPOINT_KEY_PREFIX = "ARP_PROVIDER_"
_SERVER_SECRET_ENV_PREFIX = "AGENTIC_"  # pragma: allowlist secret (env name prefix)
# Longest first, so MISTRAL_API_KEY pairs with MISTRAL_*, not MISTRAL_API_*.
_KEY_NAME_SUFFIXES = ("_API_TOKEN", "_API_KEY", "_TOKEN", "_KEY")
_ENDPOINT_NAME_SUFFIXES = ("_BASE_URL", "_ENDPOINT", "_HOST")


def _is_loopback_endpoint(base_url: str) -> bool:
    """Return True for a literal loopback host (never decided by DNS)."""
    host = (urlsplit(base_url).hostname or "").lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _is_operator_endpoint_for(env: str, base_url: str) -> bool:
    """Return True when ``base_url`` is the endpoint set for ``env``'s vendor.

    ``MISTRAL_API_KEY`` pairs with ``MISTRAL_BASE_URL``, ``MISTRAL_ENDPOINT``
    or ``MISTRAL_HOST`` in the server's own environment; an endpoint without
    a scheme (``NVIDIA_NIM_HOST=host:8000``) is compared by host only.
    """
    name = env.upper()
    vendor = next(
        (
            name[: -len(suffix)]
            for suffix in _KEY_NAME_SUFFIXES
            if name.endswith(suffix) and len(name) > len(suffix)
        ),
        None,
    )
    if vendor is None:
        return False
    target = urlsplit(base_url)
    target_host = (target.hostname or "").lower()
    for suffix in _ENDPOINT_NAME_SUFFIXES:
        configured = os.environ.get(vendor + suffix, "").strip()
        if not configured:
            continue
        has_scheme = "://" in configured
        endpoint = urlsplit(configured if has_scheme else f"//{configured}")
        if (endpoint.hostname or "").lower() != target_host:
            continue
        if has_scheme and endpoint.scheme == "https" and target.scheme != "https":
            continue
        return True
    return False


def api_key_env_binding_error(provider: ProviderConfig) -> str | None:
    """Return why ``provider`` may not use its ``api_key_env``, or ``None``.

    Without a custom ``base_url`` the built-in endpoint applies and any name
    is allowed except the server's own ``AGENTIC_*`` variables (compared
    case-insensitively, as Windows resolves environment names). With one,
    the key must go to a loopback host, to the endpoint the operator set for
    that vendor, or come from a :data:`CUSTOM_ENDPOINT_KEY_PREFIX` variable.
    """
    env = provider.api_key_env
    if env is None:
        return None
    if env.upper().startswith(_SERVER_SECRET_ENV_PREFIX):
        return (
            f"Provider {provider.id!r}: api_key_env {env!r} names one of the "
            f"server's own {_SERVER_SECRET_ENV_PREFIX}* variables, which a "
            "provider can never use."
        )
    base_url = provider.base_url
    if (
        not base_url
        or env.startswith(CUSTOM_ENDPOINT_KEY_PREFIX)
        or _is_loopback_endpoint(base_url)
        or _is_operator_endpoint_for(env, base_url)
    ):
        return None
    return (
        f"Provider {provider.id!r}: {env!r} can't be sent to {base_url!r}. "
        "A key may go to a localhost endpoint, or to the endpoint set for its "
        "vendor in the server environment (MISTRAL_API_KEY to the host in "
        "MISTRAL_BASE_URL, MISTRAL_ENDPOINT or MISTRAL_HOST). For any other "
        f"endpoint, read the key from a variable named "
        f"{CUSTOM_ENDPOINT_KEY_PREFIX}<NAME> (for example "
        f"{CUSTOM_ENDPOINT_KEY_PREFIX}LAB_KEY)."
    )


def is_valid_api_key_env(value: str) -> bool:
    """Return True when ``value`` is a plausible environment variable NAME.

    Rejects anything failing the shell-identifier shape, and additionally
    rejects values matching well-known credential shapes: a pasted GitHub
    token is a valid identifier but is still a secret, not a name.
    """
    if not _ENV_VAR_NAME_PATTERN.fullmatch(value):
        return False
    return not any(pattern.match(value) for pattern in _SECRET_SHAPE_PATTERNS)


def _sanitize_loaded_provider(provider: ProviderConfig) -> ProviderConfig:
    """Null out a legacy ``api_key_env`` value that is not an env-var name.

    Reads stay lenient: a pre-hardening store may carry a raw credential in
    this field. It must never crash loads nor echo back through the API, so
    the field is cleared with a warning. The value itself is deliberately
    not logged — it may be the secret.
    """
    if provider.api_key_env is None or is_valid_api_key_env(provider.api_key_env):
        return provider
    logger.warning(
        "Provider %r: api_key_env does not look like an environment variable "
        "name; clearing it. Store the credential in an env var and reference "
        "it by name instead.",
        provider.id,
    )
    cleared: ProviderConfig = provider.model_copy(update={"api_key_env": None})
    return cleared


def get_ui_settings_path() -> Path:
    """Resolve the settings file path (env override wins)."""
    override = (os.environ.get("AGENTIC_UI_SETTINGS_PATH") or "").strip()
    if override:
        return Path(override)
    return _DEFAULT_SETTINGS_PATH


def load_ui_settings(path: Path | None = None) -> UiSettings:
    """Load the settings document, returning defaults when absent or invalid.

    A corrupt file is logged and treated as empty rather than failing
    the request path — the UI can always re-save a clean document.
    Legacy ``api_key_env`` values that look like raw credentials are
    cleared (with a warning) rather than served back to clients.
    """
    settings_path = path or get_ui_settings_path()
    if not settings_path.exists():
        return UiSettings()
    try:
        data = json.loads(settings_path.read_text(encoding="utf-8"))
        settings: UiSettings = UiSettings.model_validate(data)
    except (OSError, ValueError) as exc:
        logger.warning("Ignoring invalid UI settings at %s: %s", settings_path, exc)
        return UiSettings()
    providers = [_sanitize_loaded_provider(p) for p in settings.providers]
    if providers == settings.providers:
        return settings
    sanitized: UiSettings = settings.model_copy(update={"providers": providers})
    return sanitized


def save_ui_settings(settings: UiSettings, path: Path | None = None) -> Path:
    """Atomically persist the settings document and return its path."""
    settings_path = path or get_ui_settings_path()
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(settings.model_dump(mode="json"), indent=2, sort_keys=False)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(settings_path.parent), prefix=settings_path.name, suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        os.replace(tmp_name, settings_path)
    except OSError:
        try:
            os.unlink(tmp_name)
        except FileNotFoundError:
            pass
        raise
    return settings_path


def get_model_pack(
    ref: ModelPackRef,
    settings: UiSettings | None = None,
) -> ModelPack | None:
    """Return the exact immutable pack version referenced by ``ref``."""
    current = settings or load_ui_settings()
    return next(
        (
            pack
            for pack in current.model_packs
            if pack.id == ref.id and pack.version == ref.version
        ),
        None,
    )


def latest_model_pack(
    pack_id: str, settings: UiSettings | None = None
) -> ModelPack | None:
    """Return the latest version of ``pack_id``, including archived versions."""
    current = settings or load_ui_settings()
    versions = [pack for pack in current.model_packs if pack.id == pack_id]
    return max(versions, key=lambda pack: pack.version, default=None)


def resolve_model_pack(
    *,
    workflow_name: str,
    requested: ModelPackRef | None = None,
    settings: UiSettings | None = None,
) -> tuple[ModelPack | None, Literal["run", "workflow", "global", "default"]]:
    """Resolve a run's pack without changing deployment/env precedence.

    The returned source is recorded in run provenance. Archived pack
    versions remain readable for historical evidence but cannot be
    selected for a new run.
    """
    current = settings or load_ui_settings()
    candidates: tuple[
        tuple[ModelPackRef | None, Literal["run", "workflow", "global"]], ...
    ] = (
        (requested, "run"),
        (current.workflow_model_packs.get(workflow_name), "workflow"),
        (current.active_model_pack, "global"),
    )
    for ref, source in candidates:
        if ref is None:
            continue
        pack = get_model_pack(ref, current)
        if pack is None:
            raise ValueError(f"Unknown model pack {ref.id!r} version {ref.version}.")
        if pack.archived:
            raise ValueError(
                f"Model pack {ref.id!r} version {ref.version} is archived."
            )
        return pack, source
    return None, "default"


_RUN_MODEL_PACK: ContextVar[ModelPack | None] = ContextVar(
    "agentic_run_model_pack", default=None
)


@contextmanager
def model_pack_routing(pack: ModelPack | None) -> Iterator[None]:
    """Apply ``pack`` to one async execution context, never process-global state."""
    token = _RUN_MODEL_PACK.set(pack)
    try:
        yield
    finally:
        _RUN_MODEL_PACK.reset(token)


def tier_override_models(tier: int) -> list[str]:
    """Return the UI-configured model ranking for a tier (empty when unset).

    Used by the LangChain model dispatch layer between the env-var
    override and the probed tier default.
    """
    pack = _RUN_MODEL_PACK.get()
    if pack is not None and tier in pack.tier_chains:
        return list(pack.tier_chains[tier])
    return list(load_ui_settings().tier_overrides.get(tier, []))
