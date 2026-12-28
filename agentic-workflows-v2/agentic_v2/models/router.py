"""Model router with configurable fallback chains.

Provides the foundational routing layer for LLM model selection:

- :class:`ModelTier` — 6-level capability tier (0=deterministic through
  5=premium cloud).
- :class:`FallbackChain` — immutable ordered sequence of model identifiers
  to try in priority order, built via :class:`ChainBuilder` fluent DSL.
- :class:`ModelRouter` — routes requests to the first available model in
  a tier's fallback chain.  Supports lazy model discovery, parallel health
  checks, and :class:`ScopedRouter` context-manager overrides.
- ``DEFAULT_CHAINS`` — pre-configured fallback chains for each tier, read
  from the curated registry (ADR-040): cloud providers first, then a local
  Ollama tail.

Model identifiers use a ``provider:model_name`` format, e.g.
``"gemini:gemini-helium"`` or ``"ollama:qwen4:35b-a3b"``.
"""

import asyncio
import os
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Literal

from .model_registry import (
    CostLaneCeilingExceededError,
    is_quarantined,
    is_within_cost_lane,
    max_cost_lane_ceiling,
)
from .model_utils import lacks_ollama_cloud_key


class ModelTier(IntEnum):
    """Model capability tiers.

    Higher tiers have more capable (and expensive) models.
    """

    TIER_0 = 0  # No LLM (deterministic tools)
    TIER_1 = 1  # Small models (1-3B params) - fast, cheap
    TIER_2 = 2  # Medium models (7-14B params) - balanced
    TIER_3 = 3  # Large models (32B+ params) - capable
    TIER_4 = 4  # Cloud models (GPT-4, Claude) - most capable
    TIER_5 = 5  # Premium cloud (GPT-4-turbo, Claude-3-opus)


@dataclass
class FallbackChain:
    """A chain of models to try in order.

    Design: Immutable chain with fluent builder for construction.
    """

    models: tuple[str, ...]
    name: str = "default"

    def __post_init__(self) -> None:
        if not self.models:
            raise ValueError("FallbackChain must have at least one model")

    def __iter__(self) -> Iterator[str]:
        return iter(self.models)

    def __len__(self) -> int:
        return len(self.models)

    def __getitem__(self, index: int) -> str:
        return self.models[index]

    @classmethod
    def build(cls, name: str = "default") -> "ChainBuilder":
        """Start building a fallback chain with DSL.

        Usage:
            chain = FallbackChain.build("my-chain")
                .add("ollama:phi4")
                .add("gemini:gemini-helium")
                .add("anthropic:claude-sonnet-5-6")
                .done()
        """
        return ChainBuilder(name)


class ChainBuilder:
    """Fluent builder for FallbackChain."""

    def __init__(self, name: str):
        self._name = name
        self._models: list[str] = []

    def add(self, model: str) -> "ChainBuilder":
        """Add a model to the chain."""
        self._models.append(model)
        return self

    def add_tier(self, _tier: ModelTier, models: Sequence[str]) -> "ChainBuilder":
        """Add multiple models for a tier."""
        self._models.extend(models)
        return self

    def done(self) -> FallbackChain:
        """Complete the chain."""
        return FallbackChain(tuple(self._models), self._name)


# ---------------------------------------------------------------------------
# Default fallback chains — sourced from the curated model registry (ADR-040)
# ---------------------------------------------------------------------------
# The per-tier chains are the single source of truth in
# config/defaults/model_registry.yaml, shared with the LangChain engine and the
# named-agent loader. Built once at import; ModelTier.TIER_N maps to registry
# tier N. A custom chain can still override any tier via register_chain().


def _build_default_chains() -> dict[ModelTier, FallbackChain]:
    """Build per-tier fallback chains from the curated model registry."""
    from .model_registry import tier_chain

    chains: dict[ModelTier, FallbackChain] = {}
    for tier in ModelTier:
        if tier == ModelTier.TIER_0:
            continue
        ids = tier_chain(int(tier))
        if ids:
            chains[tier] = FallbackChain(tuple(ids), f"tier{int(tier)}-default")
    return chains


DEFAULT_CHAINS: dict[ModelTier, FallbackChain] = _build_default_chains()


def _env_tier_pin(tier: ModelTier) -> str | None:
    """Return ``AGENTIC_MODEL_TIER_{N}`` for ``tier`` when set, else ``None``.

    Read per call, not at import, so a test or a CI step can set it
    late.
    """
    if tier == ModelTier.TIER_0:
        return None
    value = (os.environ.get(f"AGENTIC_MODEL_TIER_{int(tier)}") or "").strip()
    return value or None


@dataclass
class ModelRouter:
    """Routes requests to models based on tier and runtime availability.

    For each request, walks the tier's :class:`FallbackChain` and returns
    the first model that passes the health check.  Models that fail are
    cached as unavailable until explicitly re-probed.

    Supports:
    - **Custom chains** — per-tier overrides via :meth:`register_chain`.
    - **Lazy discovery** — models are probed only when first accessed.
    - **Parallel probing** — :meth:`discover_models_async` checks multiple
      models concurrently via a thread pool.
    - **Scoped routing** — :meth:`scoped` returns a context manager that
      temporarily overrides a tier's chain.

    Attributes:
        custom_chains: Per-tier chain overrides (take precedence over defaults).
    """

    # Custom chains override defaults
    custom_chains: dict[ModelTier, FallbackChain] = field(default_factory=dict)

    # Model availability cache
    _available_models: set[str] = field(default_factory=set)
    _unavailable_models: set[str] = field(default_factory=set)
    _discovered: bool = False

    # Health check function (injected)
    _health_checker: Callable[[str], bool] | None = None

    def set_health_checker(self, checker: Callable[[str], bool]) -> None:
        """Set the health check function.

        Args:
            checker: Function that returns True if model is available
        """
        self._health_checker = checker

    def register_chain(self, tier: ModelTier, chain: FallbackChain) -> None:
        """Register a custom chain for a tier.

        Args:
            tier: Model tier
            chain: Fallback chain to use
        """
        self.custom_chains[tier] = chain

    def get_chain(self, tier: ModelTier) -> FallbackChain:
        """Get the fallback chain for a tier.

        Resolution order: a chain registered via :meth:`register_chain` (or
        :meth:`scoped`), then the default chain with ``AGENTIC_MODEL_TIER_{N}``
        tried first when that env var is set -- the same per-tier override the
        LangChain engine honours (``langchain.models.get_model_candidates_for_tier``).
        The default chain leaves out Ollama Cloud models while ``OLLAMA_API_KEY``
        is unset; a pinned one stays, because a signed-in local daemon serves it.

        Args:
            tier: Model tier

        Returns:
            Configured or default chain
        """
        custom = self.custom_chains.get(tier)
        if custom is not None:
            return custom
        default = DEFAULT_CHAINS.get(tier, DEFAULT_CHAINS[ModelTier.TIER_2])
        usable = tuple(m for m in default if not lacks_ollama_cloud_key(m))
        if usable and len(usable) < len(default):
            default = FallbackChain(usable, default.name)
        pinned = _env_tier_pin(tier)
        if not pinned:
            return default
        rest = tuple(model for model in default.models if model != pinned)
        return FallbackChain((pinned, *rest), f"tier{int(tier)}-env")

    def is_model_available(self, model: str) -> bool:
        """Check if a model is available.

        Args:
            model: Model identifier

        Returns:
            True if model is available
        """
        if model in self._available_models:
            return True
        if model in self._unavailable_models:
            return False

        # Probe if we have a health checker
        if self._health_checker:
            available = self._health_checker(model)
            if available:
                self._available_models.add(model)
            else:
                self._unavailable_models.add(model)
            return available

        # Assume available if no checker
        return True

    def mark_available(self, model: str) -> None:
        """Mark a model as available."""
        self._available_models.add(model)
        self._unavailable_models.discard(model)

    def mark_unavailable(self, model: str) -> None:
        """Mark a model as unavailable."""
        self._unavailable_models.add(model)
        self._available_models.discard(model)

    def get_model_for_tier(self, tier: ModelTier) -> str | None:
        """Get first available model for a tier, within the cost-lane ceiling.

        Args:
            tier: Model tier

        Returns:
            Model identifier or None if none available

        Raises:
            CostLaneCeilingExceededError: if ``AGENTIC_MAX_COST_LANE`` is set
                and every otherwise-available candidate is above it
                (ARP-IMPROVEMENTS F1) -- never silently falls through to a
                model above the ceiling.
        """
        chain = self.get_chain(tier)
        ceiling = max_cost_lane_ceiling()
        ceiling_excluded: list[str] = []
        for model in chain:
            if is_quarantined(model):
                continue  # retired at provider (ADR-040 drift detection)
            if not self.is_model_available(model):
                continue
            if ceiling != "paid" and not is_within_cost_lane(model, ceiling):
                ceiling_excluded.append(model)
                continue
            return model
        if ceiling_excluded:
            raise CostLaneCeilingExceededError(
                f"AGENTIC_MAX_COST_LANE={ceiling!r} filtered every otherwise-"
                f"available candidate for tier {tier.name} "
                f"({len(ceiling_excluded)} considered, 0 within the ceiling); "
                "refusing to fall through to an unfiltered chain."
            )
        return None

    def get_fallback_for_model(self, model: str, tier: ModelTier) -> str | None:
        """Get next model in chain after the given one, within the cost-lane ceiling.

        Args:
            model: Current model
            tier: Model tier

        Returns:
            Next available model or None

        Raises:
            CostLaneCeilingExceededError: see :meth:`get_model_for_tier`.
        """
        chain = self.get_chain(tier)
        ceiling = max_cost_lane_ceiling()
        found_current = False
        ceiling_excluded: list[str] = []
        for m in chain:
            if found_current and not is_quarantined(m) and self.is_model_available(m):
                if ceiling != "paid" and not is_within_cost_lane(m, ceiling):
                    ceiling_excluded.append(m)
                else:
                    return m
            if m == model:
                found_current = True
        if ceiling_excluded:
            raise CostLaneCeilingExceededError(
                f"AGENTIC_MAX_COST_LANE={ceiling!r} filtered every otherwise-"
                f"available fallback candidate for tier {tier.name} "
                f"({len(ceiling_excluded)} considered, 0 within the ceiling); "
                "refusing to fall through to an unfiltered chain."
            )
        return None

    async def discover_models_async(self, models: Sequence[str]) -> dict[str, bool]:
        """Check multiple models in parallel.

        Args:
            models: Models to check

        Returns:
            Dict mapping model -> available
        """
        health_checker = self._health_checker
        if not health_checker:
            return {m: True for m in models}

        async def check_one(model: str) -> tuple[str, bool]:
            # Run sync checker in a worker thread (idiomatic 3.9+ replacement for
            # get_event_loop().run_in_executor(None, ...)).
            available = await asyncio.to_thread(health_checker, model)
            return model, available

        results = await asyncio.gather(*[check_one(m) for m in models])

        availability = {}
        for model, available in results:
            availability[model] = available
            if available:
                self._available_models.add(model)
            else:
                self._unavailable_models.add(model)

        self._discovered = True
        return availability

    def discover_models_sync(self, models: Sequence[str]) -> dict[str, bool]:
        """Check multiple models synchronously.

        Args:
            models: Models to check

        Returns:
            Dict mapping model -> available
        """
        availability = {}
        for model in models:
            available = self.is_model_available(model)
            availability[model] = available
        self._discovered = True
        return availability

    def scoped(self, tier: ModelTier, models: Sequence[str]) -> "ScopedRouter":
        """Create a scoped router for a specific context.

        Usage:
            with router.scoped(ModelTier.TIER_2, ["ollama:phi4"]) as scoped:
                model = scoped.get_model()

        Args:
            tier: Tier for this scope
            models: Allowed models in this scope

        Returns:
            Context manager for scoped routing
        """
        return ScopedRouter(self, tier, models)

    def __repr__(self) -> str:
        return (
            f"ModelRouter(available={len(self._available_models)}, "
            f"unavailable={len(self._unavailable_models)}, "
            f"custom_chains={len(self.custom_chains)})"
        )


class ScopedRouter:
    """Context manager for scoped model routing.

    Allows temporary override of model selection within a context.
    """

    def __init__(self, parent: ModelRouter, tier: ModelTier, models: Sequence[str]):
        self._parent = parent
        self._tier = tier
        self._models = list(models)
        self._original_chain: FallbackChain | None = None

    def __enter__(self) -> "ScopedRouter":
        # Save original chain and register scoped chain
        self._original_chain = self._parent.custom_chains.get(self._tier)
        self._parent.register_chain(
            self._tier, FallbackChain(tuple(self._models), f"scoped-{self._tier.name}")
        )
        return self

    def __exit__(self, *exc_info: object) -> Literal[False]:
        # Restore original chain
        if self._original_chain:
            self._parent.custom_chains[self._tier] = self._original_chain
        elif self._tier in self._parent.custom_chains:
            del self._parent.custom_chains[self._tier]
        return False

    def get_model(self) -> str | None:
        """Get first available model in scope."""
        return self._parent.get_model_for_tier(self._tier)

    def get_all_available(self) -> list[str]:
        """Get all available models in scope."""
        return [m for m in self._models if self._parent.is_model_available(m)]


# Global default router instance
_default_router: ModelRouter | None = None


def get_router() -> ModelRouter:
    """Get the global default router."""
    global _default_router
    if _default_router is None:
        _default_router = ModelRouter()
    return _default_router


def reset_router() -> None:
    """Reset the global router (for testing)."""
    global _default_router
    _default_router = None
