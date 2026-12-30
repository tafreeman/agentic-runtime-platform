"""Tests for LangChain model helper functions (pure/config functions only)."""

from __future__ import annotations

import logging

import pytest

from agentic_v2.langchain.models import (
    _dedupe_keep_order,
    _is_provider_available,
    _max_cost_lane_ceiling,
    _provider_prefix,
    _resolve_model_override,
    enumerate_known_models,
    get_model_candidates_for_tier,
    is_retryable_model_error,
)
from agentic_v2.models.model_registry import (
    CostLaneCeilingExceededError,
    cost_lane_for,
    load_registry,
)
from agentic_v2.models.ollama_discovery import OllamaModelInfo


class TestProviderPrefix:
    """Tests for _provider_prefix."""

    def test_extracts_prefix(self) -> None:
        """'gh:openai/gpt-4o' -> 'gh'."""
        assert _provider_prefix("gh:openai/gpt-4o") == "gh"

    def test_anthropic_prefix(self) -> None:
        """'anthropic:claude-sonnet-4-6-20260219' -> 'anthropic'."""
        assert _provider_prefix("anthropic:claude-sonnet-4-6-20260219") == "anthropic"

    def test_bare_name_defaults_to_ollama(self) -> None:
        """'phi4' -> 'ollama'."""
        assert _provider_prefix("phi4") == "ollama"

    def test_gemini_prefix(self) -> None:
        """'gemini:gemini-2.0-flash' -> 'gemini'."""
        assert _provider_prefix("gemini:gemini-2.0-flash") == "gemini"


class TestIsProviderAvailable:
    """Tests for _is_provider_available."""

    def test_ollama_always_available(self) -> None:
        """Ollama has no env key requirement."""
        assert _is_provider_available("ollama") is True

    def test_local_always_available(self) -> None:
        """Local ONNX has no env key requirement."""
        assert _is_provider_available("local") is True

    def test_gemini_requires_api_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Gemini needs GOOGLE_API_KEY or GEMINI_API_KEY."""
        monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        assert _is_provider_available("gemini") is False

    def test_gemini_available_with_google_key(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Gemini available when GOOGLE_API_KEY is set."""
        monkeypatch.setenv("GOOGLE_API_KEY", "test-key")
        assert _is_provider_available("gemini") is True

    def test_anthropic_requires_api_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Anthropic needs ANTHROPIC_API_KEY."""
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        assert _is_provider_available("anthropic") is False

    def test_anthropic_available_with_key(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Anthropic available when ANTHROPIC_API_KEY is set."""
        monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
        assert _is_provider_available("anthropic") is True

    def test_unknown_provider_available(self) -> None:
        """Unknown provider defaults to available (no keys required)."""
        assert _is_provider_available("unknown_provider") is True


class TestResolveModelOverride:
    """Tests for _resolve_model_override."""

    def test_direct_model_id(self) -> None:
        """Non-env: prefix returns the model ID directly."""
        assert _resolve_model_override("gh:openai/gpt-4o") == "gh:openai/gpt-4o"

    def test_bare_model_id(self) -> None:
        """Bare model name returns as-is."""
        assert _resolve_model_override("ollama:qwen3:8b") == "ollama:qwen3:8b"

    def test_env_var_resolved(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """env:MY_VAR resolves from environment."""
        monkeypatch.setenv("MY_MODEL_VAR", "gh:openai/gpt-4o-mini")
        result = _resolve_model_override("env:MY_MODEL_VAR")
        assert result == "gh:openai/gpt-4o-mini"

    def test_env_var_with_fallback(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """env:MY_VAR|gh:openai/gpt-4o uses fallback when var is unset."""
        monkeypatch.delenv("MISSING_MODEL_VAR", raising=False)
        result = _resolve_model_override("env:MISSING_MODEL_VAR|gh:openai/gpt-4o")
        assert result == "gh:openai/gpt-4o"

    @pytest.mark.parametrize(
        "env_key",
        [
            "REVIEW_MODEL",
            "TRIBUNAL_TEST_MODEL",
            "TRIBUNAL_MODEL_ADVERSARY",
            "TRIBUNAL_MODEL_BRIEF",
            "TRIBUNAL_MODEL_CONCURRENCY",
            "TRIBUNAL_MODEL_GOVERNANCE",
            "TRIBUNAL_MODEL_PRAGMATIST",
            "TRIBUNAL_MODEL_SYNTHESIS",
            "TRIBUNAL_MODEL_VERIFICATION",
        ],
    )
    def test_env_override_reads_the_model_variables_the_repo_uses(
        self, monkeypatch: pytest.MonkeyPatch, env_key: str
    ) -> None:
        monkeypatch.setenv(env_key, "ollama:qwen3:8b")
        assert _resolve_model_override(f"env:{env_key}") == "ollama:qwen3:8b"

    @pytest.mark.parametrize(
        "override",
        [
            "env:OPENAI_API_KEY",
            "env:OPENAI_API_KEY|gh:openai/gpt-4o",
            "env:AGENTIC_API_KEY|",
            "env:MODEL_API_KEY|",
            "env:MODEL_TOKEN",
            "env:DATABASE_URL|",
            "env:MODEL_APIKEY",
            "env:MODEL_PASS|",
            "env:MODEL_PASSWORD|",
            "env:MODEL_DSN|",
            "env:MODEL_CONNECTION_STRING|",
            "env:MODEL_ENDPOINT_URL|",
            "env:MODEL_SAS_URL|",
            "env:MODEL_AUTH|",
            "env:model_api_key|",
        ],
    )
    def test_env_override_refuses_a_variable_not_named_for_a_model(
        self, monkeypatch: pytest.MonkeyPatch, override: str
    ) -> None:
        """Only a model-named variable may be read: a secret never becomes a model id."""
        env_key = override[4:].split("|", 1)[0]
        monkeypatch.setenv(env_key, "sk-not-a-model-1234")  # pragma: allowlist secret
        with pytest.raises(ValueError, match="cannot read") as excinfo:
            _resolve_model_override(override)
        assert "sk-not-a-model-1234" not in str(excinfo.value)

    def test_env_empty_var_name_raises(self) -> None:
        """env: (empty) raises ValueError."""
        with pytest.raises(ValueError, match="missing variable name"):
            _resolve_model_override("env:")

    def test_env_missing_var_no_fallback_raises(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Env:NONEXISTENT raises ValueError."""
        monkeypatch.delenv("NONEXISTENT_MODEL_VAR", raising=False)
        with pytest.raises(ValueError, match="not set"):
            _resolve_model_override("env:NONEXISTENT_MODEL_VAR")


class TestIsRetryableModelError:
    """Tests for is_retryable_model_error."""

    def test_rate_limit_status_code_is_retryable(self) -> None:
        """Exception with 429 status_code is retryable."""

        class RateLimitError(Exception):
            status_code = 429

        assert is_retryable_model_error(RateLimitError("rate limited")) is True

    def test_server_error_is_retryable(self) -> None:
        """Exception with 503 status_code is retryable."""

        class ServerError(Exception):
            status_code = 503

        assert is_retryable_model_error(ServerError("down")) is True

    def test_timeout_class_is_retryable(self) -> None:
        """TimeoutError class name triggers retryable."""

        class TimeoutError(Exception):
            pass

        assert is_retryable_model_error(TimeoutError("timeout")) is True

    def test_generic_error_is_not_retryable(self) -> None:
        """ValueError is not retryable."""
        assert is_retryable_model_error(ValueError("bad input")) is False

    def test_connection_error_in_message_is_retryable(self) -> None:
        """'connection error' in message is retryable."""
        assert is_retryable_model_error(Exception("connection error occurred")) is True

    def test_400_not_retryable(self) -> None:
        """Exception with 400 status_code is not retryable."""

        class BadRequest(Exception):
            status_code = 400

        assert is_retryable_model_error(BadRequest("bad request")) is False

    def test_rate_limit_in_message_is_retryable(self) -> None:
        """'rate limit' in message is retryable."""
        assert is_retryable_model_error(Exception("rate limit exceeded")) is True


class TestDedupeKeepOrder:
    """Tests for _dedupe_keep_order."""

    def test_removes_duplicates(self) -> None:
        """Duplicates removed, first occurrence kept."""
        result = _dedupe_keep_order(["a", "b", "a", "c", "b"])
        assert result == ["a", "b", "c"]

    def test_strips_whitespace(self) -> None:
        """Whitespace-only items are removed."""
        result = _dedupe_keep_order(["a", " ", "", "b", None])  # type: ignore[list-item]
        assert result == ["a", "b"]

    def test_preserves_order(self) -> None:
        """Order of first occurrence is preserved."""
        result = _dedupe_keep_order(["c", "a", "b"])
        assert result == ["c", "a", "b"]

    def test_empty_list(self) -> None:
        """Empty list returns empty list."""
        assert _dedupe_keep_order([]) == []


class TestGetModelCandidatesForTier:
    """Tests for get_model_candidates_for_tier."""

    def test_returns_list(self) -> None:
        """Returns a non-empty list for valid tier."""
        result = get_model_candidates_for_tier(2)
        assert isinstance(result, list)
        assert len(result) > 0

    def test_override_takes_precedence(self) -> None:
        """Per-step model_override appears first in the list."""
        result = get_model_candidates_for_tier(2, model_override="ollama:test-model")
        assert result[0] == "ollama:test-model"

    def test_env_override_included(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """AGENTIC_MODEL_TIER_2 is included in candidates."""
        monkeypatch.setenv("AGENTIC_MODEL_TIER_2", "openai:gpt-test")
        result = get_model_candidates_for_tier(2)
        assert "openai:gpt-test" in result

    def test_no_duplicates(self) -> None:
        """Returned list has no duplicates."""
        result = get_model_candidates_for_tier(2, include_unavailable=True)
        assert len(result) == len(set(result))


class TestCostLaneCeiling:
    """Tests for AGENTIC_MAX_COST_LANE / max_cost_lane (ARP-IMPROVEMENTS F1).

    ``_TIER_DEFAULTS`` and ``_TIER_FALLBACK_CHAINS`` are process-wide globals
    that other tests in the same session can mutate (e.g. anything that
    triggers a real ``probe_and_update_tier_defaults()``, which -- in a
    keyless CI environment -- rewrites the tier-1 default to the only
    always-available local model). Relying on the production registry's real
    tier-1 shape (paid-heavy chain, ``ollama:gemma4:31b`` local tail) plus
    ambient credentials made these tests pass locally but fail in CI's
    no-key jobs, where no paid provider is available at all. The autouse
    fixture below pins both globals and a fake credential explicitly so
    every test here is self-contained regardless of session history or real
    environment credentials.
    """

    _PAID = "anthropic:claude-haiku-4-5-20251001"
    _LOCAL = "ollama:gemma4:31b"

    @pytest.fixture(autouse=True)
    def _pin_tier_1(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from agentic_v2.langchain import models as lcm

        monkeypatch.setitem(lcm._TIER_DEFAULTS, 1, self._PAID)
        monkeypatch.setitem(lcm._TIER_FALLBACK_CHAINS, 1, [self._PAID, self._LOCAL])
        monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-key-for-cost-lane-tests")
        monkeypatch.delenv("AGENTIC_MAX_COST_LANE", raising=False)
        # An ambient OLLAMA_API_KEY would make cost_lane_for downgrade _LOCAL
        # to "free" unless the daemon actually has it pulled (ADR-051) --
        # irrelevant to what these tests exercise, so keep it out of the way.
        monkeypatch.delenv("OLLAMA_API_KEY", raising=False)

    def test_default_ceiling_is_paid_unset(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("AGENTIC_MAX_COST_LANE", raising=False)
        assert _max_cost_lane_ceiling() == "paid"

    def test_invalid_env_value_falls_back_to_paid_and_warns(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.setenv("AGENTIC_MAX_COST_LANE", "bogus-lane")
        with caplog.at_level(logging.WARNING):
            assert _max_cost_lane_ceiling() == "paid"
        assert any("not recognised" in r.message for r in caplog.records)

    def test_default_ceiling_does_not_filter(self) -> None:
        """Unset AGENTIC_MAX_COST_LANE -> unchanged behavior (no filtering)."""
        result = get_model_candidates_for_tier(1)
        assert any(cost_lane_for(m) == "paid" for m in result)

    def test_free_ceiling_drops_paid_candidates(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("AGENTIC_MAX_COST_LANE", "free")
        result = get_model_candidates_for_tier(1)
        assert result == [self._LOCAL]
        assert all(cost_lane_for(m) != "paid" for m in result)

    def test_free_ceiling_drops_a_paid_model_override_too(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A pinned override cannot bypass the ceiling it exists to enforce."""
        monkeypatch.setenv("AGENTIC_MAX_COST_LANE", "free")
        result = get_model_candidates_for_tier(1, model_override=self._PAID)
        assert self._PAID not in result

    def test_max_cost_lane_kwarg_overrides_env(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("AGENTIC_MAX_COST_LANE", "free")
        result = get_model_candidates_for_tier(1, max_cost_lane="paid")
        assert any(cost_lane_for(m) == "paid" for m in result)

    def test_ceiling_raises_when_every_candidate_is_filtered(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Fail closed: an all-paid chain under a free ceiling raises, it does
        not silently return an empty list or fall through unfiltered."""
        from agentic_v2.langchain import models as lcm

        # Override the fixture's fallback (which includes the local tail) so
        # every candidate -- pinned default included -- is paid.
        monkeypatch.setitem(lcm._TIER_FALLBACK_CHAINS, 1, [self._PAID])
        monkeypatch.setenv("AGENTIC_MAX_COST_LANE", "free")
        with pytest.raises(CostLaneCeilingExceededError, match="free"):
            get_model_candidates_for_tier(1)

    def test_include_unavailable_bypasses_the_ceiling(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """include_unavailable=True is the existing "show everything, unfiltered"
        introspection path (already skips quarantine filtering); the ceiling follows
        that same precedent rather than applying there too."""
        monkeypatch.setenv("AGENTIC_MAX_COST_LANE", "free")
        result = get_model_candidates_for_tier(1, include_unavailable=True)
        assert any(cost_lane_for(m) == "paid" for m in result)


class TestEnumerateKnownModelsMerge:
    """enumerate_known_models merges live-discovered Ollama models.

    Discovery itself is unit-tested in
    tests/models/test_ollama_discovery.py and test_local_discovery.py;
    here it is patched to isolate the merge/enrichment logic.
    """

    @pytest.fixture(autouse=True)
    def _stub_local_discovery(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Default the LM Studio + ONNX + cloud sources to empty so these tests don't
        touch a live LM Studio server, the real aigallery cache, or a keyed cloud
        provider."""
        monkeypatch.setattr(
            "agentic_v2.langchain.models.discover_lmstudio_models", lambda: []
        )
        monkeypatch.setattr(
            "agentic_v2.langchain.models.discover_onnx_models", lambda: []
        )
        monkeypatch.setattr(
            "agentic_v2.langchain.models.discover_cloud_models", lambda: []
        )

    def test_discovered_only_model_appended_as_tier0_with_metadata(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A discovered model absent from every tier chain is appended at tier 0
        carrying its cloud/capability/running metadata."""
        # smollm2 is deliberately NOT declared in model_registry.yaml — the
        # test needs a discovered-only id (gemma4:31b graduated into tier 1).
        monkeypatch.setattr(
            "agentic_v2.langchain.models.discover_ollama_models",
            lambda: [
                OllamaModelInfo(
                    id="ollama:smollm2:135m",
                    name="smollm2:135m",
                    cloud=False,
                    capabilities=("completion", "tools", "thinking"),
                    running=True,
                )
            ],
        )
        models = enumerate_known_models()
        smollm = next((m for m in models if m["id"] == "ollama:smollm2:135m"), None)
        assert smollm is not None, "discovered local model must appear in the catalog"
        assert smollm["tier"] == 0
        assert smollm["provider"] == "ollama"
        assert smollm["available"] is True
        assert smollm["cloud"] is False
        assert smollm["capabilities"] == ["completion", "tools", "thinking"]
        assert smollm["running"] is True

    def test_discovered_cloud_model_marked_cloud(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A discovered cloud model surfaces under provider 'ollama' with cloud=True."""
        monkeypatch.setattr(
            "agentic_v2.langchain.models.discover_ollama_models",
            lambda: [
                OllamaModelInfo(
                    id="ollama:gpt-oss:120b-cloud",
                    name="gpt-oss:120b-cloud",
                    cloud=True,
                    capabilities=("tools",),
                    remote_host="ollama.com",
                )
            ],
        )
        models = enumerate_known_models()
        cloud = next(
            (m for m in models if m["id"] == "ollama:gpt-oss:120b-cloud"), None
        )
        assert cloud is not None
        assert cloud["provider"] == "ollama"
        assert cloud["cloud"] is True
        assert cloud["capabilities"] == ["tools"]

    def test_discovered_catalog_model_is_enriched_in_place(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A discovered model already in a tier chain keeps its tier but gains
        availability + metadata (no duplicate tier-0 entry)."""
        tail = load_registry().special.tier_ultimate_fallback
        monkeypatch.setattr(
            "agentic_v2.langchain.models.discover_ollama_models",
            lambda: [
                OllamaModelInfo(
                    id=tail,
                    name=tail.removeprefix("ollama:"),
                    cloud=False,
                    capabilities=("tools", "thinking"),
                    running=False,
                )
            ],
        )
        models = enumerate_known_models()
        matches = [m for m in models if m["id"] == tail]
        assert len(matches) == 1, "must enrich in place, not duplicate as tier-0"
        entry = matches[0]
        assert entry["tier"] >= 1, "keeps its original tier-chain tier"
        assert entry["available"] is True
        assert entry["capabilities"] == ["tools", "thinking"]

    def test_no_discovered_models_leaves_catalog_intact(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """With nothing discovered, only static tier-chain models are returned."""
        monkeypatch.setattr(
            "agentic_v2.langchain.models.discover_ollama_models",
            lambda: [],
        )
        models = enumerate_known_models()
        assert models, "static catalog must still be returned"
        assert all(
            m["tier"] >= 1 for m in models
        ), "no tier-0 discovered entries should exist when discovery is empty"

    def test_undiscovered_catalog_model_has_no_metadata_keys(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A catalog model that is NOT discovered must not gain spurious
        cloud/capabilities/running keys (guards against blanket enrichment)."""
        tail = load_registry().special.tier_ultimate_fallback
        monkeypatch.setattr(
            "agentic_v2.langchain.models.discover_ollama_models",
            lambda: [],
        )
        models = enumerate_known_models()
        entry = next((m for m in models if m["id"] == tail), None)
        assert entry is not None, "tier-chain ollama model must be present"
        assert "cloud" not in entry
        assert "capabilities" not in entry
        assert "running" not in entry

    def test_lmstudio_and_onnx_models_are_merged(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """LM Studio and ONNX discoveries surface as tier-0 entries under their own
        provider prefixes (ADR-038)."""
        monkeypatch.setattr(
            "agentic_v2.langchain.models.discover_ollama_models", lambda: []
        )
        from agentic_v2.models.local_discovery import LocalModelInfo

        monkeypatch.setattr(
            "agentic_v2.langchain.models.discover_lmstudio_models",
            lambda: [
                LocalModelInfo(
                    id="lmstudio:gemma-3-12b-it",
                    running=True,
                    capabilities=("vision",),
                )
            ],
        )
        monkeypatch.setattr(
            "agentic_v2.langchain.models.discover_onnx_models",
            lambda: [LocalModelInfo(id="onnx:Microsoft/qwen3-14b-generic-cpu-2/v2")],
        )
        by_id = {m["id"]: m for m in enumerate_known_models()}

        lms = by_id.get("lmstudio:gemma-3-12b-it")
        assert lms is not None
        assert lms["provider"] == "lmstudio"
        assert lms["tier"] == 0
        assert lms["available"] is True
        # Native-API metadata flows through to the catalog entry.
        assert lms["running"] is True
        assert lms["capabilities"] == ["vision"]

        onnx = by_id.get("onnx:Microsoft/qwen3-14b-generic-cpu-2/v2")
        assert onnx is not None
        assert onnx["provider"] == "onnx"
        assert onnx["available"] is True
        # Filesystem-scanned ONNX models carry no running/vision metadata.
        assert "running" not in onnx
        assert "capabilities" not in onnx

    def test_cloud_models_merged_in_llm_mode(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Keyed cloud listings append as tier-0 entries when LLM mode is on.

        ``available`` is derived from the provider's key env (no longer
        hardcoded ``True``), so the key is pinned explicitly — the assertion
        must not depend on whatever keys the host machine happens to carry.
        """
        from agentic_v2.models.cloud_discovery import CloudModelInfo

        monkeypatch.delenv("AGENTIC_NO_LLM", raising=False)  # LLM mode
        monkeypatch.setenv("OPENAI_API_KEY", "test-key")
        monkeypatch.setattr(
            "agentic_v2.langchain.models.discover_ollama_models", lambda: []
        )
        monkeypatch.setattr(
            "agentic_v2.langchain.models.discover_cloud_models",
            lambda: [CloudModelInfo(id="openai:gpt-4o-2099-mega")],
        )
        by_id = {m["id"]: m for m in enumerate_known_models()}

        entry = by_id.get("openai:gpt-4o-2099-mega")
        assert entry is not None
        assert entry["provider"] == "openai"
        assert entry["tier"] == 0
        assert entry["available"] is True

    def test_cloud_merge_availability_tracks_key_env(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A merged cloud entry without its key env advertises available=False."""
        from agentic_v2.models.cloud_discovery import CloudModelInfo

        monkeypatch.delenv("AGENTIC_NO_LLM", raising=False)
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        monkeypatch.setattr(
            "agentic_v2.langchain.models.discover_ollama_models", lambda: []
        )
        monkeypatch.setattr(
            "agentic_v2.langchain.models.discover_cloud_models",
            lambda: [CloudModelInfo(id="openai:gpt-4o-2099-mega")],
        )
        by_id = {m["id"]: m for m in enumerate_known_models()}

        entry = by_id.get("openai:gpt-4o-2099-mega")
        assert entry is not None
        assert entry["available"] is False

    def test_cloud_discovery_skipped_in_no_llm_mode(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """No-LLM mode routes to the placeholder, so cloud probes are skipped."""
        from agentic_v2.models.cloud_discovery import CloudModelInfo

        monkeypatch.setenv("AGENTIC_NO_LLM", "1")
        monkeypatch.setattr(
            "agentic_v2.langchain.models.discover_ollama_models", lambda: []
        )

        called = {"n": 0}

        def _tracked_cloud() -> list[CloudModelInfo]:
            called["n"] += 1
            return [CloudModelInfo(id="openai:should-not-appear")]

        monkeypatch.setattr(
            "agentic_v2.langchain.models.discover_cloud_models", _tracked_cloud
        )
        by_id = {m["id"]: m for m in enumerate_known_models()}

        assert "openai:should-not-appear" not in by_id
        assert called["n"] == 0  # gated before the probe runs


class TestEnumerateKnownModelsPriceLabels:
    """Every enumerated row carries ``price_label`` + ``price_reason``.

    The rule table is in tests/models/test_price_label.py and the fact-gathering
    in tests/models/test_price_annotation.py; this pins the wiring through
    ``enumerate_known_models`` (the ``/api/models/probe`` ``models`` payload).
    """

    _LABELS = {"local", "free", "paid", "unknown"}

    @pytest.fixture(autouse=True)
    def _isolate(self, monkeypatch: pytest.MonkeyPatch) -> None:
        for var in (
            "OLLAMA_BASE_URL",
            "OLLAMA_API_KEY",
            "OPENAI_BASE_URL",
            "OPENAI_API_BASE",
            "LMSTUDIO_HOST",
            "OPENROUTER_BASE_URL",
            "NVIDIA_BASE_URL",
        ):
            monkeypatch.delenv(var, raising=False)
        monkeypatch.setattr(
            "agentic_v2.langchain.models.discover_lmstudio_models", lambda: []
        )
        monkeypatch.setattr(
            "agentic_v2.langchain.models.discover_onnx_models", lambda: []
        )
        monkeypatch.setattr(
            "agentic_v2.langchain.models.discover_ollama_models", lambda: []
        )
        monkeypatch.setattr(
            "agentic_v2.langchain.models.discover_cloud_models", lambda: []
        )
        monkeypatch.setattr(
            "agentic_v2.models.price_annotation.is_served_locally", lambda name: False
        )

    def test_every_model_has_both_fields(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from agentic_v2.models.cloud_discovery import CloudModelInfo
        from agentic_v2.models.local_discovery import LocalModelInfo

        monkeypatch.delenv("AGENTIC_NO_LLM", raising=False)
        monkeypatch.setattr(
            "agentic_v2.langchain.models.discover_ollama_models",
            lambda: [
                OllamaModelInfo(
                    id="ollama:smollm2:135m", name="smollm2:135m", cloud=False
                ),
                OllamaModelInfo(
                    id="ollama:gpt-oss:120b-cloud",
                    name="gpt-oss:120b-cloud",
                    cloud=True,
                ),
            ],
        )
        monkeypatch.setattr(
            "agentic_v2.langchain.models.discover_lmstudio_models",
            lambda: [LocalModelInfo(id="lmstudio:gemma-3-12b-it")],
        )
        listing = [
            CloudModelInfo(id="openai:gpt-4o-2099-mega"),
            CloudModelInfo(
                id="openrouter:vendor/free",
                price_in=0.0,
                price_out=0.0,
                price_request=0.0,
            ),
        ]

        models = enumerate_known_models(cloud_listing=listing)

        assert len(models) > len(listing)
        for model in models:
            assert model["price_label"] in self._LABELS, model["id"]
            assert isinstance(model["price_reason"], str), model["id"]
            assert model["price_reason"], model["id"]

    def test_every_model_has_both_fields_in_no_llm_mode(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("AGENTIC_NO_LLM", "1")
        models = enumerate_known_models()
        assert models
        assert all("price_label" in m and "price_reason" in m for m in models)

    def test_existing_fields_are_untouched(self) -> None:
        for model in enumerate_known_models():
            assert {"id", "provider", "tier", "available"} <= model.keys()

    def test_local_and_cloud_ollama_models_are_told_apart(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "agentic_v2.langchain.models.discover_ollama_models",
            lambda: [
                OllamaModelInfo(
                    id="ollama:smollm2:135m", name="smollm2:135m", cloud=False
                ),
                OllamaModelInfo(
                    id="ollama:gpt-oss:120b-cloud",
                    name="gpt-oss:120b-cloud",
                    cloud=True,
                ),
            ],
        )
        by_id = {m["id"]: m for m in enumerate_known_models()}

        assert by_id["ollama:smollm2:135m"]["price_label"] == "local"
        assert by_id["ollama:smollm2:135m"]["price_reason"] == "runs on this machine"
        assert by_id["ollama:gpt-oss:120b-cloud"]["price_label"] == "unknown"
        assert (
            by_id["ollama:gpt-oss:120b-cloud"]["price_reason"]
            == "cloud model via Ollama"
        )

    _STATIC_OLLAMA = "ollama:static-undiscovered:7b"
    _LOCAL_TAGS_URL = "http://localhost:11434/api/tags"

    def _count_local_tags_requests(
        self,
        monkeypatch: pytest.MonkeyPatch,
        routes: dict[str, dict[str, object]],
    ) -> list[str]:
        """Serve ``routes`` over httpx for real discovery; return the URL log.

        Wires the real ``discover_ollama_models`` and the real
        ``is_served_locally`` (the class fixture stubs both) with a cold
        ``/api/tags`` cache, so every request the probe makes is observable.
        """
        import httpx

        from agentic_v2.langchain import models as lcm
        from agentic_v2.models import ollama_discovery

        calls: list[str] = []

        class _Response:
            def __init__(self, payload: dict[str, object]) -> None:
                self._payload = payload

            def raise_for_status(self) -> None:
                return None

            def json(self) -> dict[str, object]:
                return self._payload

        def _fake_get(
            url: str, headers: dict[str, str] | None = None, timeout: object = None
        ) -> _Response:
            calls.append(url)
            if url not in routes:
                raise httpx.ConnectError(f"unreachable: {url}")
            return _Response(routes[url])

        monkeypatch.setenv("OLLAMA_API_KEY", "test-key")
        monkeypatch.setattr(ollama_discovery.httpx, "get", _fake_get)
        monkeypatch.setattr(ollama_discovery, "_local_tags_cache", None)
        monkeypatch.setattr(
            "agentic_v2.langchain.models.discover_ollama_models",
            ollama_discovery.discover_ollama_models,
        )
        monkeypatch.setattr(
            "agentic_v2.models.price_annotation.is_served_locally",
            ollama_discovery.is_served_locally,
        )
        monkeypatch.setattr(lcm, "_TIER_FALLBACK_CHAINS", {1: [self._STATIC_OLLAMA]})
        return calls

    def test_probe_asks_the_local_daemon_for_tags_once_when_it_answers(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls = self._count_local_tags_requests(
            monkeypatch,
            {
                self._LOCAL_TAGS_URL: {"models": [{"name": "smollm2:135m"}]},
                "http://localhost:11434/api/ps": {"models": []},
                "https://ollama.com/api/tags": {"models": []},
            },
        )

        by_id = {m["id"]: m for m in enumerate_known_models()}

        # The static id was never discovered and the daemon does not list it, so
        # the API key reroutes it to ollama.com -- decided from the discovery
        # pass, not from a second /api/tags read.
        assert by_id[self._STATIC_OLLAMA]["price_label"] == "unknown"
        assert by_id[self._STATIC_OLLAMA]["price_reason"] == "cloud model via Ollama"
        assert by_id["ollama:smollm2:135m"]["price_label"] == "local"
        assert calls.count(self._LOCAL_TAGS_URL) == 1

    def test_probe_does_not_retry_an_unreachable_daemon_for_annotation(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # No routes: every request raises ConnectError, like a daemon that is down.
        calls = self._count_local_tags_requests(monkeypatch, {})

        by_id = {m["id"]: m for m in enumerate_known_models()}

        # A failed discovery is reused as "nothing is local" -- one timeout, not two.
        assert by_id[self._STATIC_OLLAMA]["price_label"] == "unknown"
        assert by_id[self._STATIC_OLLAMA]["price_reason"] == "cloud model via Ollama"
        assert calls.count(self._LOCAL_TAGS_URL) == 1

    def test_probe_resolves_a_static_alias_against_the_discovered_tags(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Discovery lists ``foo:latest``; the static id is the bare ``foo``.
        calls = self._count_local_tags_requests(
            monkeypatch,
            {
                self._LOCAL_TAGS_URL: {
                    "models": [{"name": "static-undiscovered:7b:latest"}]
                },
                "http://localhost:11434/api/ps": {"models": []},
                "https://ollama.com/api/tags": {"models": []},
            },
        )

        by_id = {m["id"]: m for m in enumerate_known_models()}

        assert by_id[self._STATIC_OLLAMA]["price_label"] == "local"
        assert calls.count(self._LOCAL_TAGS_URL) == 1

    def test_openrouter_published_price_flows_through_the_probe_payload(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from agentic_v2.models.cloud_discovery import CloudModelInfo

        monkeypatch.delenv("AGENTIC_NO_LLM", raising=False)
        listing = [
            CloudModelInfo(
                id="openrouter:v/free", price_in=0.0, price_out=0.0, price_request=0.0
            ),
            CloudModelInfo(id="openrouter:v/paid", price_in=3.0, price_out=15.0),
            CloudModelInfo(id="openrouter:v/bare"),
            CloudModelInfo(id="openrouter:v/free:free"),
        ]
        by_id = {m["id"]: m for m in enumerate_known_models(cloud_listing=listing)}

        assert (
            by_id["openrouter:v/free"]["price_label"],
            by_id["openrouter:v/free"]["price_reason"],
        ) == ("free", "both prices are 0")
        assert by_id["openrouter:v/paid"]["price_label"] == "paid"
        assert by_id["openrouter:v/bare"]["price_label"] == "unknown"
        # A ":free" suffix is not a price.
        assert by_id["openrouter:v/free:free"]["price_label"] == "unknown"
        assert by_id["openrouter:v/free:free"]["price_reason"] == "price not published"

    def test_openai_alias_for_nvidia_is_labelled_free_through_the_probe(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from agentic_v2.models.cloud_discovery import CloudModelInfo

        monkeypatch.delenv("AGENTIC_NO_LLM", raising=False)
        monkeypatch.setenv("OPENAI_BASE_URL", "https://integrate.api.nvidia.com/v1")
        listing = [CloudModelInfo(id="openai:moonshotai/kimi-k3")]
        by_id = {m["id"]: m for m in enumerate_known_models(cloud_listing=listing)}

        row = by_id["openai:moonshotai/kimi-k3"]
        assert row["price_label"] == "free"
        assert (
            row["price_reason"] == "free tier declared for nvidia (via OPENAI_BASE_URL)"
        )

    def test_openai_on_any_other_base_stays_unknown_through_the_probe(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from agentic_v2.models.cloud_discovery import CloudModelInfo

        monkeypatch.delenv("AGENTIC_NO_LLM", raising=False)
        monkeypatch.setenv("OPENAI_BASE_URL", "https://proxy.example/v1")
        listing = [CloudModelInfo(id="openai:gpt-4o-2099-mega")]
        by_id = {m["id"]: m for m in enumerate_known_models(cloud_listing=listing)}

        assert by_id["openai:gpt-4o-2099-mega"]["price_label"] == "unknown"

    def test_gateway_base_url_distrusts_published_prices(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from agentic_v2.models.cloud_discovery import CloudModelInfo

        monkeypatch.delenv("AGENTIC_NO_LLM", raising=False)
        monkeypatch.setenv("OPENROUTER_BASE_URL", "http://gateway.local:8080")
        listing = [CloudModelInfo(id="openrouter:v/free", price_in=0.0, price_out=0.0)]
        by_id = {m["id"]: m for m in enumerate_known_models(cloud_listing=listing)}

        assert by_id["openrouter:v/free"]["price_label"] == "unknown"
        assert (
            by_id["openrouter:v/free"]["price_reason"]
            == "address differs from the documented one"
        )

    def test_listing_prices_reach_a_chain_model_without_a_second_fetch(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A model already in a tier chain still gets its live price, and the probe's
        shared sweep is not fetched again."""
        from agentic_v2.models.cloud_discovery import CloudModelInfo

        monkeypatch.delenv("AGENTIC_NO_LLM", raising=False)
        calls = {"n": 0}

        def _tracked() -> list[CloudModelInfo]:
            calls["n"] += 1
            return []

        monkeypatch.setattr(
            "agentic_v2.langchain.models.discover_cloud_models", _tracked
        )
        chain_id = next(
            m["id"]
            for m in enumerate_known_models()
            if m["tier"] >= 1 and m["provider"] == "anthropic"
        )
        calls["n"] = 0

        by_id = {
            m["id"]: m
            for m in enumerate_known_models(
                cloud_listing=[CloudModelInfo(id=chain_id, price_in=1.0, price_out=5.0)]
            )
        }

        assert by_id[chain_id]["price_label"] == "paid"
        assert calls["n"] == 0


class TestRegistryDriftDetection:
    """detect_registry_drift quarantines retired pinned ids (ADR-040).

    discover_cloud_models is patched so these tests never touch a keyed
    provider; they drive the drift logic in langchain.models directly
    (the coverage-measured path) rather than through the live probe.
    """

    @staticmethod
    def _gemini_id() -> str:
        """The Gemini model the registry lists in tier 2."""
        from agentic_v2.models import model_registry as mr

        return next(m for m in mr.tier_chain(2) if m.startswith("gemini:"))

    @staticmethod
    def _patch_cloud(monkeypatch: pytest.MonkeyPatch, ids: list[str]) -> None:
        from agentic_v2.models.cloud_discovery import CloudModelInfo

        monkeypatch.setattr(
            "agentic_v2.langchain.models.discover_cloud_models",
            lambda: [CloudModelInfo(id=i) for i in ids],
        )

    def test_retired_pinned_id_is_quarantined_and_dropped(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The headline scenario: a curated gemini id the live listing no longer
        includes is quarantined, warned about, and dropped from routing. This is
        exactly the retired-gemini-2.0-flash incident, caught automatically."""
        from agentic_v2.langchain import models as lcm
        from agentic_v2.models import model_registry as mr

        monkeypatch.delenv("AGENTIC_NO_LLM", raising=False)
        # gemini available, so the ONLY reason an id is dropped is quarantine
        monkeypatch.setenv("GOOGLE_API_KEY", "test-key")
        # live gemini listing that no longer includes the registry's gemini ids
        self._patch_cloud(monkeypatch, ["gemini:gemini-3-pro"])

        retired = self._gemini_id()
        with caplog.at_level(logging.WARNING, logger="agentic_v2.langchain.models"):
            report = lcm.detect_registry_drift()

        assert retired in report.quarantined
        assert "gemini" in report.checked_providers
        assert mr.is_quarantined(retired)
        assert any("quarantined" in r.message for r in caplog.records)
        # filtered from routing candidates (provider IS available here)
        assert retired not in get_model_candidates_for_tier(2)

    def test_no_false_positive_when_provider_returns_nothing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A provider that returns no listing (no key / failed probe) must not have its
        pinned ids quarantined -- missing means unknown, not retired."""
        from agentic_v2.langchain import models as lcm

        monkeypatch.delenv("AGENTIC_NO_LLM", raising=False)
        self._patch_cloud(monkeypatch, [])
        report = lcm.detect_registry_drift()
        assert report.quarantined == ()
        assert report.checked_providers == ()

    def test_never_auto_promotes_discovered_id(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A live id absent from the registry is never added to a tier chain."""
        from agentic_v2.langchain import models as lcm
        from agentic_v2.models import model_registry as mr

        monkeypatch.delenv("AGENTIC_NO_LLM", raising=False)
        self._patch_cloud(monkeypatch, ["gemini:gemini-9-ultra"])
        lcm.detect_registry_drift()
        all_chain_ids = {m for tier in range(1, 6) for m in mr.tier_chain(tier)}
        assert "gemini:gemini-9-ultra" not in all_chain_ids

    def test_short_circuits_in_no_llm_mode(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """No-LLM mode performs no discovery and quarantines nothing."""
        from agentic_v2.langchain import models as lcm

        monkeypatch.setenv("AGENTIC_NO_LLM", "1")
        called = {"n": 0}

        def _tracked() -> list:
            called["n"] += 1
            return []

        monkeypatch.setattr(
            "agentic_v2.langchain.models.discover_cloud_models", _tracked
        )
        report = lcm.detect_registry_drift()
        assert report.quarantined == ()
        assert called["n"] == 0  # gated before any discovery

    def test_strict_mode_raises_on_drift(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """AGENTIC_REGISTRY_STRICT turns a retired pinned id into a hard error."""
        from agentic_v2.langchain import models as lcm
        from agentic_v2.models.model_registry import RegistryDriftError

        monkeypatch.delenv("AGENTIC_NO_LLM", raising=False)
        monkeypatch.setenv("AGENTIC_REGISTRY_STRICT", "1")
        self._patch_cloud(monkeypatch, ["gemini:gemini-3-pro"])
        with pytest.raises(RegistryDriftError):
            lcm.detect_registry_drift()

    def test_probe_tier_defaults_skip_quarantined(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """probe_and_update_tier_defaults runs drift first, so a quarantined model is
        never reported/used as a tier default (no misleading tier_defaults)."""
        from agentic_v2.langchain import models as lcm
        from agentic_v2.models import model_registry as mr

        monkeypatch.delenv("AGENTIC_NO_LLM", raising=False)
        monkeypatch.setenv("GOOGLE_API_KEY", "test-key")  # gemini available
        # live gemini listing missing the registry's gemini ids -> they quarantine
        self._patch_cloud(monkeypatch, ["gemini:gemini-3-pro"])

        saved = dict(lcm._TIER_DEFAULTS)
        try:
            summary = lcm.probe_and_update_tier_defaults()
            for _tier, model_id in summary["tier_defaults"].items():
                assert not mr.is_quarantined(
                    model_id
                ), f"tier default {model_id} is quarantined"
        finally:
            lcm._TIER_DEFAULTS.clear()
            lcm._TIER_DEFAULTS.update(saved)

    def test_smart_router_excludes_quarantined(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The production native path (SmartModelRouter._find_candidates_in_tier) drops
        quarantined ids, not just the base ModelRouter."""
        from agentic_v2.models import model_registry as mr
        from agentic_v2.models.router import ModelTier
        from agentic_v2.models.smart_router import SmartModelRouter

        router = SmartModelRouter()
        router.set_health_checker(lambda _m: True)  # all providers available
        target = mr.tier_chain(1)[0]
        mr.set_quarantine([target])
        candidates = [c[0] for c in router._find_candidates_in_tier(ModelTier.TIER_1)]
        assert target not in candidates
        assert candidates  # non-quarantined candidates remain

    def test_preserves_quarantine_when_listing_inconclusive(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A provider that fails its listing on re-probe must not drop its prior
        quarantine (else the retired id becomes routable again)."""
        from agentic_v2.langchain import models as lcm
        from agentic_v2.models import model_registry as mr

        monkeypatch.delenv("AGENTIC_NO_LLM", raising=False)
        self._patch_cloud(monkeypatch, ["gemini:gemini-3-pro"])
        retired = self._gemini_id()
        r1 = lcm.detect_registry_drift()
        assert retired in r1.quarantined

        # gemini now returns nothing (auth/network failure) -> keep prior quarantine
        self._patch_cloud(monkeypatch, [])
        r2 = lcm.detect_registry_drift()
        assert retired in r2.quarantined
        assert mr.is_quarantined(retired)

    def test_successful_relisting_unquarantines(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Once a provider lists an id again, it is un-quarantined."""
        from agentic_v2.langchain import models as lcm
        from agentic_v2.models import model_registry as mr

        monkeypatch.delenv("AGENTIC_NO_LLM", raising=False)
        self._patch_cloud(monkeypatch, ["gemini:gemini-3-pro"])
        retired = self._gemini_id()
        lcm.detect_registry_drift()
        assert mr.is_quarantined(retired)

        # gemini lists all its registry ids again -> nothing retired, un-quarantined
        gem_ids = [m.id for m in mr.load_registry().models if m.provider == "gemini"]
        self._patch_cloud(monkeypatch, gem_ids)
        report = lcm.detect_registry_drift()
        assert not mr.is_quarantined(retired)
        assert retired not in report.quarantined

    def test_concurrent_probe_quarantine_not_overwritten(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A slower probe must not erase quarantines added by a faster concurrent probe
        during the network-discovery window.

        Simulation: probe A snapshots an empty quarantine, then during its
        discovery step a concurrent probe B quarantines a model.  When probe A
        finishes it should preserve the quarantine from B rather than overwriting
        the global set with the stale empty snapshot.
        """
        from agentic_v2.langchain import models as lcm
        from agentic_v2.models import model_registry as mr
        from agentic_v2.models.cloud_discovery import CloudModelInfo

        monkeypatch.delenv("AGENTIC_NO_LLM", raising=False)

        # inject_concurrent_quarantine simulates probe B adding a quarantine
        # mid-discovery by calling set_quarantine() on the side.
        concurrent_id = "gemini:gemini-2.5-flash"

        def discover_with_side_effect() -> list[CloudModelInfo]:
            # While probe A is "doing network I/O", B quarantines concurrent_id.
            mr.set_quarantine([concurrent_id])
            # Probe A itself sees a different (unrelated) provider's listing --
            # gemini is NOT in its checked_providers this round.
            return [CloudModelInfo(id="anthropic:claude-3-7-sonnet-20250219")]

        monkeypatch.setattr(
            "agentic_v2.langchain.models.discover_cloud_models",
            discover_with_side_effect,
        )

        report = lcm.detect_registry_drift()

        # Probe A checked anthropic, not gemini -- so B's gemini quarantine must
        # be preserved in the final set, not silently dropped.
        assert mr.is_quarantined(
            concurrent_id
        ), "quarantine added by concurrent probe was overwritten"
        assert concurrent_id in report.quarantined


class TestSharedCloudListing:
    """The probe route pre-fetches ONE cloud listing and shares it (#190 review).

    Both consumers must use a provided ``cloud_listing`` verbatim and make no
    discovery call of their own; ``None`` keeps the fetch-here behavior for
    standalone callers such as the server-startup probe.
    """

    @pytest.fixture(autouse=True)
    def _stub_local_discovery(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Hermetic: no Ollama/LM Studio port probes, no ONNX filesystem walk."""
        monkeypatch.setattr(
            "agentic_v2.langchain.models.discover_ollama_models", lambda: []
        )
        monkeypatch.setattr(
            "agentic_v2.langchain.models.discover_lmstudio_models", lambda: []
        )
        monkeypatch.setattr(
            "agentic_v2.langchain.models.discover_onnx_models", lambda: []
        )

    @staticmethod
    def _forbid_fetch(monkeypatch: pytest.MonkeyPatch) -> dict[str, int]:
        from agentic_v2.models.cloud_discovery import CloudModelInfo

        calls = {"n": 0}

        def _tracked() -> list[CloudModelInfo]:
            calls["n"] += 1
            return []

        monkeypatch.setattr(
            "agentic_v2.langchain.models.discover_cloud_models", _tracked
        )
        return calls

    def test_drift_uses_provided_listing_without_fetching(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from agentic_v2.langchain import models as lcm
        from agentic_v2.models.cloud_discovery import CloudModelInfo

        monkeypatch.delenv("AGENTIC_NO_LLM", raising=False)
        calls = self._forbid_fetch(monkeypatch)

        report = lcm.detect_registry_drift(
            cloud_listing=[CloudModelInfo(id="zzfake:model-a")]
        )

        assert calls["n"] == 0
        assert "zzfake" in report.checked_providers

    def test_enumerate_merges_provided_listing_without_fetching(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from agentic_v2.models.cloud_discovery import CloudModelInfo

        monkeypatch.delenv("AGENTIC_NO_LLM", raising=False)
        calls = self._forbid_fetch(monkeypatch)

        by_id = {
            m["id"]: m
            for m in enumerate_known_models(
                cloud_listing=[CloudModelInfo(id="openai:zz-shared-sweep")]
            )
        }

        assert calls["n"] == 0
        entry = by_id.get("openai:zz-shared-sweep")
        assert entry is not None
        assert entry["tier"] == 0

    def test_none_listing_still_fetches_once_per_consumer(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Standalone callers (no pre-fetched listing) keep the old behavior."""
        from agentic_v2.langchain import models as lcm

        monkeypatch.delenv("AGENTIC_NO_LLM", raising=False)
        calls = self._forbid_fetch(monkeypatch)

        lcm.detect_registry_drift()
        enumerate_known_models()

        assert calls["n"] == 2


class TestBuildOllamaModelRouting:
    """Local-first vs ollama.com routing in build_ollama_model (ADR-051)."""

    @pytest.fixture(autouse=True)
    def _clean_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("OLLAMA_API_KEY", raising=False)
        monkeypatch.delenv("OLLAMA_BASE_URL", raising=False)
        monkeypatch.delenv("OLLAMA_DISABLE_THINKING", raising=False)

    @pytest.mark.parametrize(("setting", "sent"), [(None, False), ("0", None)])
    def test_reasoning_is_off_unless_the_setting_allows_it(
        self,
        monkeypatch: pytest.MonkeyPatch,
        setting: str | None,
        sent: bool | None,
    ) -> None:
        """Hidden reasoning can use up the token limit and leave no answer."""
        from agentic_v2.langchain.model_builders import build_ollama_model

        if setting is not None:
            monkeypatch.setenv("OLLAMA_DISABLE_THINKING", setting)
        assert build_ollama_model("qwen3:8b", 0.0).reasoning is sent

    def _patch_local_names(
        self, monkeypatch: pytest.MonkeyPatch, names: frozenset[str]
    ) -> None:
        monkeypatch.setattr(
            "agentic_v2.models.ollama_discovery.local_model_names",
            lambda: names,
        )

    def test_no_key_stays_local_without_probing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Without OLLAMA_API_KEY behavior is unchanged and no probe happens."""
        from agentic_v2.langchain.model_builders import build_ollama_model

        def _boom() -> frozenset[str]:  # pragma: no cover - must not be called
            raise AssertionError("local tags must not be probed without a key")

        monkeypatch.setattr(
            "agentic_v2.models.ollama_discovery.local_model_names", _boom
        )
        model = build_ollama_model("gpt-oss:120b", 0.0)
        assert model.base_url == "http://localhost:11434"
        assert not model.client_kwargs

    def test_key_with_locally_served_model_stays_local(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A model present in local /api/tags keeps using the local daemon."""
        from agentic_v2.langchain.model_builders import build_ollama_model

        monkeypatch.setenv("OLLAMA_API_KEY", "test-key")
        self._patch_local_names(monkeypatch, frozenset({"qwen3-coder:30b"}))
        model = build_ollama_model("qwen3-coder:30b", 0.0)
        assert model.base_url == "http://localhost:11434"
        assert not model.client_kwargs

    def test_key_with_latest_alias_stays_local(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A bare request name matches its ':latest' local tag."""
        from agentic_v2.langchain.model_builders import build_ollama_model

        monkeypatch.setenv("OLLAMA_API_KEY", "test-key")
        self._patch_local_names(monkeypatch, frozenset({"phi4:latest"}))
        model = build_ollama_model("phi4", 0.0)
        assert model.base_url == "http://localhost:11434"

    def test_key_with_mixed_case_request_stays_local(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Tag matching is case-insensitive in both directions: the daemon
        resolves ``Gemma4:31b`` and ``gemma4:31b`` to the same model, and
        locally pulled tags may themselves carry mixed case."""
        from agentic_v2.langchain.model_builders import build_ollama_model

        monkeypatch.setenv("OLLAMA_API_KEY", "test-key")
        self._patch_local_names(
            monkeypatch,
            frozenset({"gemma4:31b", "hf.co/lmstudio/Qwen3.6-27B-GGUF:Q8_0"}),
        )
        for requested in ("Gemma4:31b", "hf.co/lmstudio/qwen3.6-27b-gguf:Q8_0"):
            model = build_ollama_model(requested, 0.0)
            assert model.base_url == "http://localhost:11434"
            assert not model.client_kwargs

    def test_key_with_cloud_only_model_routes_to_ollama_com(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A model absent locally routes to ollama.com with bearer auth on both the sync
        and async clients."""
        from agentic_v2.langchain.model_builders import build_ollama_model

        monkeypatch.setenv("OLLAMA_API_KEY", "test-key")
        self._patch_local_names(monkeypatch, frozenset({"qwen3-coder:30b"}))
        model = build_ollama_model("gpt-oss:120b", 0.0)
        assert model.base_url == "https://ollama.com"
        expected = {"headers": {"Authorization": "Bearer test-key"}}
        assert model.client_kwargs == expected
        assert model.async_client_kwargs == expected

    @pytest.mark.parametrize(
        ("local_names", "sent_name"),
        [
            (frozenset(), "some-model:1214"),
            (frozenset({"some-model:1214-cloud"}), "some-model:1214-cloud"),
        ],
    )
    def test_dated_cloud_tag_drops_its_suffix_only_on_ollama_com(
        self,
        monkeypatch: pytest.MonkeyPatch,
        local_names: frozenset[str],
        sent_name: str,
    ) -> None:
        """``x:tag-cloud`` is the daemon's name; ollama.com lists it as ``x:tag``."""
        from agentic_v2.langchain.model_builders import build_ollama_model

        monkeypatch.setenv("OLLAMA_API_KEY", "test-key")
        self._patch_local_names(monkeypatch, local_names)
        assert build_ollama_model("some-model:1214-cloud", 0.0).model == sent_name


class TestOllamaCloudChainEntries:
    """An Ollama Cloud entry in a tier chain needs OLLAMA_API_KEY, like any other
    hosted model.

    Without the key it is skipped instead of failing first.
    """

    _CLOUD = "ollama:some-model:1214-cloud"

    @pytest.mark.parametrize("key", ["", "test-key"])
    def test_candidates_include_it_only_with_a_key(
        self, monkeypatch: pytest.MonkeyPatch, key: str
    ) -> None:
        from agentic_v2.langchain import models as lc_models

        monkeypatch.setenv("OLLAMA_API_KEY", key)
        monkeypatch.delenv("AGENTIC_MODEL_TIER_2", raising=False)
        local = "ollama:some-local-model:8b"
        monkeypatch.setitem(lc_models._TIER_FALLBACK_CHAINS, 2, (self._CLOUD, local))
        # Before a probe runs, the default is the first entry of the chain.
        monkeypatch.setitem(lc_models._TIER_DEFAULTS, 2, self._CLOUD)

        candidates = lc_models.get_model_candidates_for_tier(2)

        assert (self._CLOUD in candidates) is bool(key)
        assert local in candidates


class TestOnnxPrefixRouting:
    def test_onnx_prefix_routes_to_onnx_builder_not_ollama(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from agentic_v2.langchain import models as m

        seen: list[tuple[str, float]] = []
        sentinel = object()

        def _fake_builder(name: str, temperature: float) -> object:
            seen.append((name, temperature))
            return sentinel

        monkeypatch.setattr(
            m,
            "_PREFIX_BUILDERS",
            tuple(
                (p, _fake_builder if p == "onnx:" else b) for p, b in m._PREFIX_BUILDERS
            ),
        )
        monkeypatch.setattr(
            m, "build_ollama_model", lambda *a: pytest.fail("fell through to ollama")
        )
        assert m._build_model_by_prefix("onnx:phi/cpu-int4", 0.2) is sentinel
        assert seen == [("phi/cpu-int4", 0.2)]

    def test_onnx_chat_model_generates_via_backend(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pytest.importorskip("langchain_core")
        from langchain_core.messages import HumanMessage, SystemMessage

        from agentic_v2.langchain.model_builders import build_onnx_model
        from agentic_v2.models import backends_local

        captured: dict[str, object] = {}

        def _fake_generate(
            self: object, model: str, messages: list[dict[str, str]], **kw: object
        ) -> str:
            captured.update(model=model, messages=messages)
            return "hello"

        monkeypatch.setattr(
            backends_local.OnnxBackend, "generate_chat_sync", _fake_generate
        )
        chat = build_onnx_model("phi/cpu-int4", 0.0)
        out = chat.invoke([SystemMessage("sys"), HumanMessage("hi")])
        assert out.content == "hello"
        assert captured["model"] == "onnx:phi/cpu-int4"
        assert [m["role"] for m in captured["messages"]] == ["system", "user"]  # type: ignore[index]


def test_onnx_builder_reuses_one_backend() -> None:
    pytest.importorskip("langchain_core")
    from agentic_v2.langchain.model_builders import _shared_onnx_backend

    assert _shared_onnx_backend() is _shared_onnx_backend()


def test_onnx_model_honors_max_tokens_param(monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("langchain_core")
    from langchain_core.messages import HumanMessage

    from agentic_v2.langchain.model_builders import build_onnx_model
    from agentic_v2.langchain.models import apply_model_params
    from agentic_v2.models import backends_local

    seen: dict[str, object] = {}

    def _fake_generate(self: object, model: str, messages: object, **kw: object) -> str:
        seen.update(kw)
        return "ok"

    monkeypatch.setattr(
        backends_local.OnnxBackend, "generate_chat_sync", _fake_generate
    )
    chat = apply_model_params(build_onnx_model("phi", 0.0), {"max_tokens": 64})
    chat.invoke([HumanMessage("hi")])
    assert seen["max_tokens"] == 64


class TestEnumerateKnownModelsConcurrency:
    def test_enumerate_known_models_runs_all_four_sources_concurrently(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Cloud, Ollama, LM Studio, and ONNX discovery execute in parallel.

        A 4-party barrier fails immediately if enumerate_known_models reverts to
        sequential execution.
        """
        import threading

        from agentic_v2.models.cloud_discovery import CloudModelInfo
        from agentic_v2.models.local_discovery import LocalModelInfo

        monkeypatch.delenv("AGENTIC_NO_LLM", raising=False)
        barrier = threading.Barrier(4, timeout=2.0)

        def _ollama() -> list[OllamaModelInfo]:
            barrier.wait()
            return [
                OllamaModelInfo(
                    id="ollama:parallel-ollama",
                    name="parallel-ollama",
                    cloud=False,
                    running=True,
                    served_locally=True,
                )
            ]

        def _lmstudio() -> list[LocalModelInfo]:
            barrier.wait()
            return [LocalModelInfo(id="lmstudio:parallel-lms", running=True)]

        def _onnx() -> list[LocalModelInfo]:
            barrier.wait()
            return [LocalModelInfo(id="onnx:parallel-onnx")]

        def _cloud() -> list[CloudModelInfo]:
            barrier.wait()
            return [CloudModelInfo(id="openai:parallel-cloud")]

        monkeypatch.setattr(
            "agentic_v2.langchain.models.discover_ollama_models", _ollama
        )
        monkeypatch.setattr(
            "agentic_v2.langchain.models.discover_lmstudio_models", _lmstudio
        )
        monkeypatch.setattr("agentic_v2.langchain.models.discover_onnx_models", _onnx)
        monkeypatch.setattr("agentic_v2.langchain.models.discover_cloud_models", _cloud)

        models = enumerate_known_models()
        ids = {m["id"] for m in models}
        assert {
            "ollama:parallel-ollama",
            "lmstudio:parallel-lms",
            "onnx:parallel-onnx",
            "openai:parallel-cloud",
        }.issubset(ids)
        # Deterministic sort order preserved.
        assert models == sorted(
            models, key=lambda m: (m["tier"], str(m["provider"]), str(m["id"]))
        )

    def test_enumerate_known_models_isolates_probe_failure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A failure in one discovery probe does not break the other sources."""
        from agentic_v2.models.local_discovery import LocalModelInfo

        monkeypatch.delenv("AGENTIC_NO_LLM", raising=False)
        monkeypatch.setattr(
            "agentic_v2.langchain.models.discover_ollama_models",
            lambda: (_ for _ in ()).throw(RuntimeError("ollama boom")),
        )
        monkeypatch.setattr(
            "agentic_v2.langchain.models.discover_lmstudio_models",
            lambda: [LocalModelInfo(id="lmstudio:surviving-lms", running=True)],
        )
        monkeypatch.setattr(
            "agentic_v2.langchain.models.discover_onnx_models",
            lambda: [LocalModelInfo(id="onnx:surviving-onnx")],
        )
        monkeypatch.setattr(
            "agentic_v2.langchain.models.discover_cloud_models", lambda: []
        )

        ids = {m["id"] for m in enumerate_known_models()}
        assert "lmstudio:surviving-lms" in ids
        assert "onnx:surviving-onnx" in ids
