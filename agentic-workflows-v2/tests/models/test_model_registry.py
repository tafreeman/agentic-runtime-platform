"""Tests for the curated single-source model registry (ADR-040).

Phase 1 scope: the data file loads and self-validates, the accessors return the
curated values, pricing is computed (or correctly withheld), and the validator
rejects the failure modes the registry exists to prevent (dangling references,
unknown providers). Drift-detection tests live alongside the probe in
``test_langchain_models_unit`` once that hook lands.
"""

from __future__ import annotations

import logging

import pytest

from agentic_v2.models import model_registry as mr

# Read from the shipped registry, so a model refresh doesn't touch these tests.
_LOCAL_ID = mr.load_registry().special.tier_ultimate_fallback
_PAID_ID = next(
    m.id for m in mr.load_registry().models if m.tiers and m.cost_lane == "paid"
)

# Cloud rungs that AGENTIC_MAX_COST_LANE=free admits, per tier.
_FREE_CLOUD_RUNGS = {1: 1}


def _base_registry_dict() -> dict:
    """A minimal, internally-consistent registry payload for validator tests."""
    return {
        "version": 1,
        "models": [
            {"id": "gemini:gemini-2.5-flash", "provider": "gemini", "tiers": [1]},
            {"id": "ollama:qwen3:8b", "provider": "ollama", "tiers": [1]},
        ],
        "tiers": {
            t: ["gemini:gemini-2.5-flash", "ollama:qwen3:8b"] for t in range(1, 6)
        },
        "special": {
            "judge_default": "gemini:gemini-2.5-flash",
            "notebooklm_fallback": "gemini:gemini-2.5-flash",
            "tier_ultimate_fallback": "ollama:qwen3:8b",
        },
    }


# ---------------------------------------------------------------------------
# Production file integrity
# ---------------------------------------------------------------------------


def test_production_registry_loads():
    registry = mr.load_registry()
    assert registry.version == 1
    assert registry.models
    # every tier 1-5 has a non-empty chain
    for tier in range(1, 6):
        assert registry.tiers.get(tier), f"tier {tier} chain is empty"


def test_production_registry_has_no_dangling_references():
    """Every id referenced anywhere must have a models: entry (belt-and-suspenders
    over the loader's own _validate; this is the test that catches a tier chain
    pinning an id that was never declared)."""
    registry = mr.load_registry()
    ids = mr.all_ids()
    for tier, chain in registry.tiers.items():
        for model_id in chain:
            assert model_id in ids, f"tiers[{tier}] -> undeclared {model_id}"
    for slot in ("judge_default", "notebooklm_fallback", "tier_ultimate_fallback"):
        assert getattr(registry.special, slot) in ids


def test_production_free_ceiling_admits_only_the_expected_cloud_rungs():
    """AGENTIC_MAX_COST_LANE=free narrows each tier to its local Ollama tail,
    plus the free cloud rungs counted in ``_FREE_CLOUD_RUNGS``.

    Promoting a curated-free id (e.g. a NIM free-endpoint model) into a
    chain changes free-ceiling routing (ADR-059). That has to be a
    deliberate edit here, not a side effect of swapping out a retired
    model.
    """
    for tier, chain in mr.load_registry().tiers.items():
        *cloud, tail = [m for m in chain if mr.is_within_cost_lane(m, "free")]
        assert len(cloud) == _FREE_CLOUD_RUNGS.get(tier, 0), f"tier {tier}: {cloud}"
        assert tail == chain[-1]
        assert mr.cost_lane_for(tail) == "local"


# ---------------------------------------------------------------------------
# Accessors
# ---------------------------------------------------------------------------


def test_tier_chain_order_and_escalation():
    capability = {m.id: m.capability for m in mr.load_registry().models}
    # tier 5 escalates to the reasoning models (ADR-040 reconciliation)
    assert capability[mr.tier_chain(1)[0]] == "fast"
    assert [capability[m] for m in mr.tier_chain(5)[:2]] == ["reasoning"] * 2
    assert mr.tier_chain(99) == ()


def test_special_accessor():
    slots = mr.load_registry().special
    assert mr.special("judge_default") == slots.judge_default
    assert mr.special("tier_ultimate_fallback") == slots.tier_ultimate_fallback
    with pytest.raises(AttributeError):
        mr.special("not_a_slot")


def test_provider_for_known_and_unknown():
    assert mr.provider_for("gemini:gemini-2.5-flash") == "gemini"
    # unknown id falls back to prefix parsing
    assert mr.provider_for("openai:some-future-model") == "openai"


# ---------------------------------------------------------------------------
# Cost lane (ARP-IMPROVEMENTS F1)
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _no_ambient_ollama_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """An ambient OLLAMA_API_KEY would make cost_lane_for query the local
    daemon (ADR-051 downgrade, tested explicitly below), and an ambient
    non-loopback OLLAMA_BASE_URL would itself downgrade every ollama: id
    (remote-endpoint check, also tested explicitly below) -- either could
    silently change these tests' expectations depending on what happens to
    be configured on whatever machine runs the suite. Keep them deterministic."""
    monkeypatch.delenv("OLLAMA_API_KEY", raising=False)
    monkeypatch.delenv("OLLAMA_BASE_URL", raising=False)


def test_cost_lane_for_curated_local_and_paid():
    assert mr.cost_lane_for(_LOCAL_ID) == "local"
    assert mr.cost_lane_for(_PAID_ID) == "paid"


def test_cost_lane_for_unknown_id_fails_closed_to_paid():
    assert mr.cost_lane_for("some-future-provider:brand-new-model") == "paid"


def test_cost_lane_for_ollama_downgrades_to_free_when_not_pulled_and_keyed(
    monkeypatch: pytest.MonkeyPatch,
):
    """ADR-051: build_ollama_model reroutes to the account-bound ollama.com
    cloud endpoint when OLLAMA_API_KEY is set and the model isn't pulled
    locally -- a curated "local" id must reflect that, or a ceiling of
    "local" would let a call it doesn't actually cover through."""
    monkeypatch.setenv("OLLAMA_API_KEY", "fake-key-for-test")
    monkeypatch.setattr(
        "agentic_v2.models.ollama_discovery.local_model_names",
        lambda: frozenset({"some-other-model:latest"}),
    )
    assert mr.cost_lane_for(_LOCAL_ID) == "free"


def test_cost_lane_for_ollama_stays_local_when_actually_pulled(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("OLLAMA_API_KEY", "fake-key-for-test")
    monkeypatch.setattr(
        "agentic_v2.models.ollama_discovery.local_model_names",
        lambda: frozenset({_LOCAL_ID.removeprefix("ollama:")}),
    )
    assert mr.cost_lane_for(_LOCAL_ID) == "local"


def test_cost_lane_for_ollama_stays_local_without_a_key():
    """No OLLAMA_API_KEY means build_ollama_model never reroutes (ADR-051), so the
    curated value is trusted without a local-daemon lookup."""
    assert mr.cost_lane_for(_LOCAL_ID) == "local"


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "[::1]"])
def test_ollama_base_is_loopback_true_for_loopback_hosts(
    monkeypatch: pytest.MonkeyPatch, host: str
):
    # A bare (unbracketed) IPv6 literal is not valid URL syntax -- [::1] is
    # the only well-formed way to write it, so that is the only IPv6 case.
    monkeypatch.setenv("OLLAMA_BASE_URL", f"http://{host}:11434")
    assert mr.ollama_base_is_loopback() is True


def test_ollama_base_is_loopback_defaults_true_when_unset():
    assert mr.ollama_base_is_loopback() is True


def test_ollama_base_is_loopback_false_for_a_remote_host(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://ollama-box.internal:11434")
    assert mr.ollama_base_is_loopback() is False


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("http://localhost:1234", True),
        ("http://127.0.0.1:12434", True),
        ("http://[::1]:60160", True),
        ("http://lmstudio-box.internal:1234", False),
        ("http://192.168.1.50:13305", False),
        ("https://ollama.com", False),
    ],
)
def test_is_loopback_url(url: str, expected: bool):
    """The provider-agnostic check every "is this genuinely local" decision across the.

    model layer shares (Ollama, LM Studio, Lemonade, Docker Model Runner, Foundry Local
    -- ARP-IMPROVEMENTS F2 review).
    """
    assert mr.is_loopback_url(url) is expected


def test_cost_lane_for_ollama_downgrades_to_free_for_a_remote_base_url_no_key(
    monkeypatch: pytest.MonkeyPatch,
):
    """A remote OLLAMA_BASE_URL means every call already leaves this machine
    -- fails "local"'s own definition regardless of OLLAMA_API_KEY."""
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://ollama-box.internal:11434")
    assert mr.cost_lane_for(_LOCAL_ID) == "free"


def test_cost_lane_for_ollama_downgrades_to_free_for_a_remote_base_url_even_keyed(
    monkeypatch: pytest.MonkeyPatch,
):
    """The loopback check must win even when OLLAMA_API_KEY is set and the model happens
    to be listed at that remote host -- is_served_locally() only proves "listed at
    OLLAMA_BASE_URL", not "on this machine"."""
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://ollama-box.internal:11434")
    monkeypatch.setenv("OLLAMA_API_KEY", "fake-key-for-test")
    monkeypatch.setattr(
        "agentic_v2.models.ollama_discovery.local_model_names",
        lambda: frozenset(
            {_LOCAL_ID.removeprefix("ollama:")}
        ),  # "found" at the remote host
    )
    assert mr.cost_lane_for(_LOCAL_ID) == "free"


def test_cost_lane_rank_ordering():
    assert (
        mr.cost_lane_rank("local")
        < mr.cost_lane_rank("free")
        < mr.cost_lane_rank("paid")
    )


def test_is_within_cost_lane():
    assert mr.is_within_cost_lane(_LOCAL_ID, "local") is True
    assert mr.is_within_cost_lane(_LOCAL_ID, "paid") is True
    assert mr.is_within_cost_lane(_PAID_ID, "local") is False
    assert mr.is_within_cost_lane(_PAID_ID, "free") is False
    assert mr.is_within_cost_lane(_PAID_ID, "paid") is True
    # unknown id fails closed: only within a "paid" ceiling
    assert mr.is_within_cost_lane("unknown:model", "free") is False
    assert mr.is_within_cost_lane("unknown:model", "paid") is True


def test_production_registry_every_model_has_a_curated_cost_lane():
    """Regression guard: every entry in model_registry.yaml declares cost_lane
    explicitly. Not required by the schema (None fails closed to "paid"), but an
    omission here is a curation gap worth catching, not silent paid-by-default."""
    registry = mr.load_registry()
    uncurated = sorted(m.id for m in registry.models if m.cost_lane is None)
    assert not uncurated, f"models missing a curated cost_lane: {uncurated}"


def test_production_registry_routes_only_active_models_it_declares_tiers_for():
    """Chains and special slots route only active ids, and ``tiers:`` matches.

    A retired entry (e.g. the gh: ids; GitHub Models shut down 2026-07-30) is
    kept as ``deprecated`` with ``tiers: []``. This pins both halves of that
    edit: nothing a chain or special slot routes to may be non-active, and an
    entry's ``tiers:`` must list exactly the chains it sits in.
    """
    registry = mr.load_registry()
    status = {m.id: m.status for m in registry.models}
    routed = {mid for chain in registry.tiers.values() for mid in chain}
    routed |= {
        getattr(registry.special, slot)
        for slot in ("judge_default", "notebooklm_fallback", "tier_ultimate_fallback")
    }
    inactive = sorted(mid for mid in routed if status[mid] != "active")
    assert not inactive, f"routed ids that are not active: {inactive}"
    for m in registry.models:
        in_chains = sorted(t for t, chain in registry.tiers.items() if m.id in chain)
        assert sorted(m.tiers) == in_chains, f"{m.id}: tiers {m.tiers} vs chains"


# ---------------------------------------------------------------------------
# Pricing
# ---------------------------------------------------------------------------


def test_price_for_unknown_returns_none_pair():
    # cloud models ship with null prices until a follow-up populates them
    assert mr.price_for("gemini:gemini-2.5-flash") == (None, None)
    assert mr.price_for("model-not-in-registry") == (None, None)


def test_compute_spend_uses_formula(monkeypatch: pytest.MonkeyPatch):
    price_in, price_out = 3.0, 15.0
    monkeypatch.setattr(mr, "price_for", lambda _mid: (price_in, price_out))
    prompt_tokens, completion_tokens = 1_000_000, 2_000_000
    expected = (
        prompt_tokens / 1_000_000 * price_in + completion_tokens / 1_000_000 * price_out
    )
    assert mr.compute_spend("any", prompt_tokens, completion_tokens) == expected


def test_compute_spend_unknown_price_returns_none_and_warns_once(
    caplog: pytest.LogCaptureFixture,
):
    mr.clear_cache()  # reset the warn-once guard
    with caplog.at_level(logging.WARNING, logger="agentic_v2.models.model_registry"):
        assert mr.compute_spend("gemini:gemini-2.5-flash", 100, 100) is None
        assert mr.compute_spend("gemini:gemini-2.5-flash", 100, 100) is None
    warnings = [r for r in caplog.records if "no curated price" in r.message]
    assert len(warnings) == 1  # warned once, not twice


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def test_validate_accepts_clean_registry():
    registry = mr.Registry.model_validate(_base_registry_dict())
    mr._validate(registry)  # must not raise


def test_validate_rejects_dangling_tier_reference():
    payload = _base_registry_dict()
    payload["tiers"][1] = ["gemini:gemini-2.5-flash", "gemini:ghost-model"]
    registry = mr.Registry.model_validate(payload)
    with pytest.raises(ValueError, match="dangling"):
        mr._validate(registry)


def test_validate_rejects_unknown_provider():
    payload = _base_registry_dict()
    payload["models"].append({"id": "bogus:thing", "provider": "bogus", "tiers": []})
    registry = mr.Registry.model_validate(payload)
    with pytest.raises(ValueError, match="unknown providers"):
        mr._validate(registry)


def test_validate_rejects_missing_tier():
    """A registry missing a tier chain fails loudly at load, not as a later KeyError in
    ModelRouter.get_chain's DEFAULT_CHAINS[TIER_2] fallback."""
    payload = _base_registry_dict()
    del payload["tiers"][2]
    registry = mr.Registry.model_validate(payload)
    with pytest.raises(ValueError, match="missing a non-empty fallback chain"):
        mr._validate(registry)


# ---------------------------------------------------------------------------
# load_registry error contract (malformed YAML / invalid schema -> ValueError)
# ---------------------------------------------------------------------------


def test_load_registry_raises_valueerror_on_malformed_yaml(tmp_path, monkeypatch):
    bad = tmp_path / "model_registry.yaml"
    bad.write_text("version: 1\nmodels: [unclosed\n", encoding="utf-8")
    monkeypatch.setattr(mr, "_resolve_registry_path", lambda _root: bad)
    mr.clear_cache()
    with pytest.raises(ValueError, match="[Mm]alformed YAML"):
        mr.load_registry()


def test_load_registry_raises_valueerror_on_invalid_schema(tmp_path, monkeypatch):
    bad = tmp_path / "model_registry.yaml"
    # valid YAML, but missing the required tiers/special sections
    bad.write_text("version: 1\nmodels: []\n", encoding="utf-8")
    monkeypatch.setattr(mr, "_resolve_registry_path", lambda _root: bad)
    mr.clear_cache()
    with pytest.raises(ValueError, match="invalid model registry schema"):
        mr.load_registry()


# ---------------------------------------------------------------------------
# Canonical helper reuse and shallow-path guard
# ---------------------------------------------------------------------------


def test_resolve_project_root_guards_shallow_paths():
    """Shallow anchor paths with fewer than 3 parents must not raise IndexError."""
    from pathlib import Path

    shallow = Path("/shallow.py").resolve()
    assert mr._resolve_project_root(anchor=shallow) == shallow.parent

    two_levels = Path("/a/shallow.py").resolve()
    assert mr._resolve_project_root(anchor=two_levels) == two_levels.parent


def test_canonical_helpers_are_reused_without_duplication():
    """All four utility groups point to their single canonical definitions."""
    from agentic_v2.scoring import dataset_matching, eval_config
    from agentic_v2.server import auth, auth_oidc, datasets, result_normalization
    from agentic_v2.server.routes import evaluation_routes

    assert eval_config._resolve_project_root is mr._resolve_project_root
    assert datasets._resolve_project_root is mr._resolve_project_root
    assert result_normalization.is_effectively_empty is dataset_matching._is_empty_value
    assert (
        evaluation_routes._call_with_supported_kwargs
        is result_normalization._call_with_supported_kwargs
    )
    assert auth_oidc._build_throttle_response is auth._build_throttle_response
