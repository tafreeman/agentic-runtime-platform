"""Shared test fixtures.

Ensures the global LLM client is reset before each test so that
unit tests get a backend-less client (placeholder mode) unless they
explicitly configure one.

The fixture pre-creates a backend-less client so that even calls to
``get_client(auto_configure=True)`` inside agent_resolver return the
placeholder client rather than probing for Ollama/cloud backends.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
import yaml

import agentic_v2.settings as _settings_module
from agentic_v2.langchain.config import load_workflow_config
from agentic_v2.models.client import get_client, reset_client


@pytest.fixture(autouse=True)
def _snapshot_os_environ():
    """Snapshot ``os.environ`` before each test and restore it afterwards.

    Defined FIRST so it is set up first and torn down LAST (outermost). This
    is the suite's backstop against env-var leakage: a test that writes to
    ``os.environ`` directly (instead of via ``monkeypatch``) — or a module-level
    ``os.environ.setdefault`` evaluated at import time — would otherwise leak
    that variable into every later test and make the suite order-dependent.
    ``monkeypatch`` changes are already undone by its own teardown (which runs
    before this one), so restoring here only reverts the unmanaged writes.

    This neutralises the whole class of "ambient flag leaked session-wide"
    polluters (``AGENTIC_NO_LLM``, ``AGENTIC_EK_PROVIDER``, provider keys, …)
    that previously masked or unmasked failures depending on collection order.
    """
    saved = dict(os.environ)
    yield
    if os.environ != saved:
        os.environ.clear()
        os.environ.update(saved)


@pytest.fixture(autouse=True)
def _reset_settings_cache():
    """Bracket every test with a ``get_settings()`` cache reset (ADR-023 B-1).

    ``get_settings`` is ``lru_cache(maxsize=1)``-d, so any test that mutates an
    env var feeding ``Settings`` (``AGENTIC_EK_PROVIDER``, ``AGENTIC_NO_LLM``,
    ``AGENTIC_OIDC_*``, …) can leave a stale singleton cached for later tests.
    Per-fixture clears were racy: a fixture's post-yield ``cache_clear()`` runs
    *before* the ``monkeypatch`` it depends on restores the env, so nothing
    guarantees a clean cache once the env is back to baseline.

    We clear via the LIVE module attribute (``_settings_module.get_settings``)
    rather than a name bound at import time: if any test ever rebinds the
    settings module's ``get_settings`` (e.g. via ``importlib.reload``), the live
    attribute is the function the production code under test actually calls, so
    we always clear the cache that matters and avoid a split-brain where the
    code reads a stale cached ``Settings`` that no test could clear.

    Ordered after ``_snapshot_os_environ`` so its setup clear runs once the env
    is at the per-test baseline and the next test always re-reads fresh settings.

    Also clears the EK provider cache (``ek_provider.reset_provider_cache``) on
    both setup and teardown so a SmartRouterProvider built against one test's
    router/backend can never be reused by a later test (ADR-023 Phase 1 test
    isolation). The import is lazy and best-effort, mirroring the other reset
    fixtures, so the suite stays usable even when executionkit is absent.
    """
    _settings_module.get_settings.cache_clear()
    _reset_ek_provider_cache()
    yield
    _settings_module.get_settings.cache_clear()
    _reset_ek_provider_cache()


def _reset_ek_provider_cache() -> None:
    """Best-effort clear of the EK provider cache (import-guarded)."""
    try:
        from agentic_v2.models.ek_provider import reset_provider_cache
    except ImportError:
        return
    reset_provider_cache()


@pytest.fixture(autouse=True)
def clear_workflow_cache():
    """Clear the load_workflow_config LRU cache before and after each test."""
    load_workflow_config.cache_clear()
    yield
    load_workflow_config.cache_clear()


@pytest.fixture(autouse=True)
def _reset_model_registry_cache():
    """Clear the curated model-registry cache around every test (ADR-040).

    ``load_registry`` is ``lru_cache``-d and ``compute_spend`` keeps a per-process
    warn-once set; both must reset between tests so a fixture-mutated registry or
    a prior unknown-price warning never leaks into a later test. Lazy + best-effort
    import, mirroring the other reset fixtures.
    """

    def _reset() -> None:
        try:
            from agentic_v2.models.model_registry import clear_cache
        except ImportError:
            return
        clear_cache()

    _reset()
    yield
    _reset()


@pytest.fixture(autouse=True)
def _reset_openrouter_discovery_cache():
    """Clear the OpenRouter discovery TTL cache around every test (ADR-050).

    ``discover_openrouter_models`` memoizes its live catalog fetch in a
    module-level TTL cache (a deliberate deviation from ADR-039's cache-free
    probes, justified by the 300-400 model catalog). A listing cached by one
    test must never satisfy a later test's probe. Lazy + best-effort import,
    mirroring the other reset fixtures.
    """

    def _reset() -> None:
        try:
            from agentic_v2.models.cloud_discovery import (
                _reset_openrouter_discovery_cache as _clear_openrouter_cache,
            )
        except ImportError:
            return
        _clear_openrouter_cache()

    _reset()
    yield
    _reset()


@pytest.fixture(autouse=True)
def _reset_global_routers():
    """Reset the module-global router singletons around every test.

    ``smart_router._smart_router`` and ``router._default_router`` are process
    globals that accumulate circuit-breaker / model-stats state. Left unreset,
    that state leaks across tests (a test that opens breakers can make a later
    test see "sick" models), contributing to order-dependent failures. Reset is
    best-effort: the helpers are imported lazily so this fixture stays usable
    even if a module is monkeypatched out of ``sys.modules`` mid-test.
    """

    def _reset() -> None:
        try:
            from agentic_v2.models.smart_router import reset_smart_router

            reset_smart_router()
        except (ImportError, AttributeError):
            pass
        try:
            import agentic_v2.models.router as _router_mod

            _router_mod._default_router = None
        except (ImportError, AttributeError):
            pass

    _reset()
    yield
    _reset()


@pytest.fixture(autouse=True)
def _reset_approval_provider():
    """Snapshot and restore the process-global approval provider around every test.

    ``governance.approval`` binds the human-approval policy to a module global
    (an application-level posture, set once at process start in production). In
    the test suite that global is mutated by approval-gate tests; a leaked
    provider (or a leaked ``None`` where a test primed one) makes later tests'
    tool dispatch order-dependent. Import is lazy and best-effort, mirroring
    ``_reset_global_routers``.
    """

    try:
        from agentic_v2.governance import approval as _approval_mod

        saved = _approval_mod.get_approval_provider()
    except (ImportError, AttributeError):
        saved = None
        _approval_mod = None  # type: ignore[assignment]
    yield
    if _approval_mod is not None:
        try:
            _approval_mod.set_approval_provider(saved)
        except (ImportError, AttributeError):
            pass


@pytest.fixture
def auto_approve_tools(_reset_approval_provider):
    """Approve-all so a test can exercise a gated tool's own logic directly.

    The ADR-047 structural gate in ``BaseTool.execute`` fail-closes when no
    ``ApprovalProvider`` is registered, so a unit test that calls a gated tool's
    ``execute()`` / ``__call__`` to test the *tool body* (not the approval gate
    itself) must register a provider first. Opt in per-module with
    ``pytestmark = pytest.mark.usefixtures("auto_approve_tools")``. Depends on
    ``_reset_approval_provider`` so the process-global is snapshotted before this
    override and restored after the test — the default fail-closed posture is
    preserved everywhere this fixture is not requested.
    """
    from agentic_v2.governance.approval import (
        AutoApproveProvider,
        set_approval_provider,
    )

    set_approval_provider(AutoApproveProvider())
    yield


@pytest.fixture(autouse=True)
def _reset_llm_client():
    """Pre-create a backend-less global client for each test.

    IMPORTANT: ``get_client()`` reads ``get_settings().agentic_no_llm`` and thus
    *populates* the settings ``lru_cache`` with the current (baseline) env. If
    left populated, code under test that reads the LIVE
    ``agentic_v2.settings.get_settings`` (``get_client``, ``LLMClientWrapper.complete``,
    ``langchain.get_chat_model`` — all import it at call time) would see that
    stale cached ``Settings`` even after a test sets ``AGENTIC_NO_LLM`` /
    ``AGENTIC_EK_PROVIDER`` and clears its *own* (module-bound) ``get_settings``
    reference. Under the full suite those two references can diverge (a settings
    reload elsewhere rebinds the live attribute), producing a split-brain where
    the test reads the flag as True but the callee reads the stale False.

    Clearing the LIVE cache here — as the last thing this fixture does at setup —
    guarantees an empty cache at the start of every test body, so the first read
    of the live ``get_settings`` re-reads the environment the test just set. This
    is the order-independence backstop for the flag-driven hot paths.
    """
    reset_client()
    # Eagerly create a backend-less client; subsequent get_client() calls
    # will return this instance because _client is no longer None.
    get_client(auto_configure=False)
    # Drop the Settings the line above just cached so the live cache is empty
    # when the test body runs (see docstring).
    _settings_module.get_settings.cache_clear()
    yield
    reset_client()
    _settings_module.get_settings.cache_clear()


@pytest.fixture
def backendless_baseline(monkeypatch: pytest.MonkeyPatch):
    """Pin the backend-less keyless baseline for tests that assert it.

    An ambient ``AGENTIC_NO_LLM=1`` (the ``no-llm-smoke`` CI job, or a
    contributor's shell) makes ``get_client()`` install a placeholder
    ``MockBackend``, which defeats tests written against the backend-less
    baseline: agents' ``backend is None`` mock branches, "no backend
    configured" error contracts, key-required raises in the model registry,
    and the committed golden output. Such tests opt in via
    ``@pytest.mark.usefixtures("backendless_baseline")`` so they stay green
    regardless of the ambient flag. Mirrors ``_reset_llm_client``: rebuild
    the client after clearing the flag, then leave the live settings cache
    empty for the test body.

    The baseline also means the LEGACY completion path: with the optional
    ``ek`` extra installed, ``agentic_ek_provider`` is default-on (ADR-023
    B-2) and no-backend steps surface EK's ``react_loop()`` refusal note
    instead of the legacy "No LLM backend configured" the golden output
    pins. ``AGENTIC_EK_PROVIDER=0`` is the documented rollback flag that
    forces the legacy branch in every install.
    """
    monkeypatch.delenv("AGENTIC_NO_LLM", raising=False)
    monkeypatch.setenv("AGENTIC_EK_PROVIDER", "0")
    reset_client()
    get_client(auto_configure=False)
    _settings_module.get_settings.cache_clear()
    yield


@pytest.fixture(autouse=True)
def _default_shell_allowlist(monkeypatch: pytest.MonkeyPatch):
    """Keep legacy shell tests runnable while production remains fail-closed."""
    if not os.environ.get("AGENTIC_SHELL_ALLOWED_COMMANDS"):
        monkeypatch.setenv("AGENTIC_SHELL_ALLOWED_COMMANDS", "echo,python")
    yield


from agentic_v2.adapters.native import NativeEngine
from agentic_v2.adapters.registry import AdapterRegistry, get_registry


def _register_builtin_adapters() -> None:
    """Re-register built-in adapters after a registry reset."""
    get_registry().register("native", NativeEngine)
    # Langchain adapter is optional — only registered when its dependency
    # tree (langchain-core, langgraph, etc.) is installed.
    try:
        from agentic_v2.adapters.langchain.engine import LangChainEngine

        get_registry().register("langchain", LangChainEngine)
    except ImportError:
        pass


@pytest.fixture(autouse=True)
def _reset_adapter_registry():
    """Snapshot and restore AdapterRegistry state around every test.

    Prevents adapter registrations made inside a test from leaking into
    subsequent tests, which is critical under pytest-xdist -n auto where
    test order is non-deterministic across workers.

    Built-in adapters (native) are re-registered after each reset so
    that tests that need them can use them without explicit setup.
    """
    AdapterRegistry.reset_for_tests()
    _register_builtin_adapters()
    yield
    AdapterRegistry.reset_for_tests()
    _register_builtin_adapters()


@pytest.fixture(autouse=True)
def _reset_websocket_manager():
    """Reset the WebSocket ``manager`` singleton's replay store after each test.

    ``agentic_v2.server.websocket.manager`` is a process global, just like the
    routers reset by ``_reset_global_routers``. The hazard it carries is subtler
    than accumulated state: every ``TestClient(app)`` lifespan calls
    ``manager.initialize_store()``, which (with the default ``auto`` backend and
    ``aiosqlite`` installed) binds a :class:`SqliteReplayStore` — an
    ``aiosqlite`` connection driven by a per-connection worker thread whose
    awaited futures resolve on *the event loop that opened it* — to the
    singleton. Under ``asyncio_mode = "auto"`` pytest-asyncio gives each test a
    fresh function-scoped loop and tears the previous one down, but the
    singleton (and its loop-bound connection) outlive that loop.

    The next ``TestClient(app)`` lifespan then runs ``initialize_store()``,
    whose first action is ``await self._replay_store.close()`` on the *stale*
    connection. Closing/awaiting an ``aiosqlite`` future whose originating loop
    is already closed deadlocks — the symptom seen on CI was a sync
    ``TestClient`` WebSocket test blocking past the pytest-timeout with
    ``RuntimeError: Event loop is closed`` surfacing in teardown.

    Restoring a fresh :class:`InMemoryReplayStore` after every test breaks that
    chain: the next ``initialize_store().close()`` becomes a no-op, and the
    stale ``aiosqlite`` connection is dropped for GC instead of being awaited
    across a dead loop. In production the loop lives for the whole process, so
    a single long-lived store on the singleton is correct — this hazard is
    purely an artifact of the per-test loop lifecycle. We also clear the
    in-process connection/buffer/SSE maps so leaked sockets never bleed across
    tests. Import is lazy and best-effort, mirroring ``_reset_global_routers``.

    Same hazard, same fix, for ``_pending_clears``: a test that broadcasts a
    terminal event (``workflow_end``/``error``) through the real singleton
    schedules a retention-clear ``asyncio.Task`` bound to *that test's*
    function-scoped loop. Cancel any still-pending ones before the loop goes
    away so they do not linger as "Task was destroyed but it is pending"
    warnings, then drop the dict so the next test starts clean.
    """

    def _reset() -> None:
        try:
            from agentic_v2.server import websocket as _ws_mod
            from agentic_v2.server.replay_store import InMemoryReplayStore
        except (ImportError, AttributeError):
            return

        manager = getattr(_ws_mod, "manager", None)
        if manager is None:
            return

        # Drop the (possibly loop-bound) replay store without awaiting it; a
        # fresh InMemoryReplayStore makes the next initialize_store().close()
        # a no-op. ``_max_buffer_size`` is the private size the manager was
        # built with — fall back to the module default if it is ever absent.
        max_events = getattr(manager, "_max_buffer_size", 500)
        manager._replay_store = InMemoryReplayStore(max_events=max_events)

        # Clear in-process state so leaked sockets / buffers / SSE listeners
        # from one test cannot affect the next.
        manager.connections.clear()
        manager.event_buffers.clear()
        manager._sse_listeners.clear()

        # Cancel and drop any pending delayed-clear tasks scheduled by a
        # terminal-event broadcast during the test that just ended.
        pending_clears = getattr(manager, "_pending_clears", None)
        if pending_clears:
            for task in pending_clears.values():
                if not task.done() and not task.get_loop().is_closed():
                    task.cancel()
            pending_clears.clear()

        # Also reset the in-process active run registry so leaked tasks from
        # one test cannot bleed into subsequent tests.
        try:
            from agentic_v2.server.run_registry import run_registry

            for entry in list(run_registry._active.values()):
                if not entry.task.done() and not entry.task.get_loop().is_closed():
                    entry.task.cancel()
            run_registry.clear()
        except (ImportError, AttributeError):
            pass

    yield
    _reset()


@pytest.fixture
def mock_backend() -> MagicMock:
    """Return a mock LLM backend that echoes its prompt."""
    backend = MagicMock()
    backend.generate.side_effect = lambda prompt, **_kw: f"mock: {prompt[:50]}"
    return backend


@pytest.fixture
def workflow_dir(tmp_path: Path) -> Path:
    """Temporary directory pre-configured for workflow YAML files."""
    return tmp_path


@pytest.fixture
def simple_workflow_yaml(workflow_dir: Path) -> Path:
    """A minimal single-step workflow YAML for use in tests."""
    data = {
        "name": "test-workflow",
        "description": "Minimal workflow for tests",
        "steps": [
            {
                "name": "step-one",
                "agent": "tier1",
                "description": "First step",
                "depends_on": [],
                "inputs": {"prompt": "hello"},
                "outputs": ["result"],
            }
        ],
    }
    path = workflow_dir / "test_workflow.yaml"
    path.write_text(yaml.dump(data), encoding="utf-8")
    return path


@pytest.fixture
def agent_config() -> dict[str, Any]:
    """Default agent configuration dict for tests."""
    return {
        "tier": "tier1",
        "model": "placeholder",
        "temperature": 0.0,
        "max_tokens": 512,
    }
