"""Tests for thread-offloaded evaluation routes, mtime cache, and bounded filtering.

Verifies:
* Concurrent ``GET /health`` stays responsive while
  ``GET /api/eval/datasets?workflow=<name>`` runs against delayed loaders.
* ``GET /api/eval/datasets?workflow=<name>`` parses each unchanged local JSON
  dataset file once instead of three or more times.
* Modifying a local JSON file invalidates its mtime/size-keyed cache entry.
* The in-memory local metadata cache enforces its bounded LRU size limit.
* Direct path resolution in ``_resolve_local_dataset`` enforces allowed roots
  without scanning via ``list_local_datasets``.
* Bounded parallel filtering enforces ``max_concurrency`` and per-dataset
  timeouts without corrupting ``tools.agents.benchmarks.loader`` cache files.
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from tools.agents.benchmarks import loader as bench_loader
from tools.agents.benchmarks.datasets import (
    BenchmarkDefinition,
    BenchmarkType,
    DataSource,
)

from agentic_v2.server import datasets as datasets_module
from agentic_v2.server.app import create_app
from agentic_v2.server.routes import evaluation_routes


@pytest.fixture(autouse=True)
def _reset_local_metadata_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the local metadata cache isolated per test."""
    monkeypatch.setenv("AGENTIC_SANITIZER_FAIL_OPEN", "1")
    datasets_module._clear_local_dataset_cache()


def _make_local_dataset_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point ``datasets`` roots at an isolated ``tmp_path`` directory."""
    dataset_dir = tmp_path / "tests" / "fixtures" / "datasets"
    dataset_dir.mkdir(parents=True)
    monkeypatch.setattr(datasets_module, "_PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(datasets_module, "_WORKSPACE_ROOT", tmp_path)
    monkeypatch.setattr(
        datasets_module,
        "tenant_dataset_dir",
        lambda tenant_id, create=False: tmp_path / "datasets" / tenant_id,
    )
    return dataset_dir


@pytest.mark.asyncio
async def test_health_stays_responsive_during_slow_dataset_filtering(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Concurrent GET /health requests must not stall behind delayed dataset loaders."""
    monkeypatch.setattr(evaluation_routes, "_LANGCHAIN_AVAILABLE", True)
    monkeypatch.setattr(
        evaluation_routes,
        "load_workflow_config",
        lambda _name: SimpleNamespace(inputs={"prompt": object()}),
    )
    monkeypatch.setattr(
        evaluation_routes,
        "match_workflow_dataset",
        lambda _wf, sample: ("prompt" in sample, []),
    )

    def slow_list_local(*_args: Any, **_kwargs: Any) -> list[dict[str, Any]]:
        time.sleep(0.6)
        return [{"id": "local_slow.json", "name": "Local Slow", "source": "local"}]

    def slow_list_repo() -> list[dict[str, Any]]:
        return [
            {"id": "repo_a", "name": "Repo A", "source": "repository"},
            {"id": "repo_b", "name": "Repo B", "source": "repository"},
        ]

    def slow_load_local(
        dataset_id: str, sample_index: int = 0, **_kwargs: Any
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        time.sleep(0.6)
        return {"prompt": "hello"}, {"source": "local", "dataset_id": dataset_id}

    def slow_load_repo(
        dataset_id: str, sample_index: int = 0
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        time.sleep(0.6)
        return {"prompt": f"from-{dataset_id}"}, {
            "source": "repository",
            "dataset_id": dataset_id,
        }

    monkeypatch.setattr(evaluation_routes, "list_local_datasets", slow_list_local)
    monkeypatch.setattr(evaluation_routes, "list_repository_datasets", slow_list_repo)
    monkeypatch.setattr(evaluation_routes, "list_eval_sets", lambda: [])
    monkeypatch.setattr(evaluation_routes, "load_local_dataset_sample", slow_load_local)
    monkeypatch.setattr(
        evaluation_routes, "load_repository_dataset_sample", slow_load_repo
    )

    app = create_app()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as client:
        datasets_task = asyncio.create_task(
            client.get("/api/eval/datasets", params={"workflow": "wf"})
        )
        # Let the dataset request enter the blocking worker threads.
        await asyncio.sleep(0.05)

        health_latencies: list[float] = []
        for _ in range(3):
            t0 = time.perf_counter()
            health_resp = await client.get("/api/health")
            health_latencies.append(time.perf_counter() - t0)
            assert health_resp.status_code == 200
            await asyncio.sleep(0.02)

        datasets_resp = await datasets_task
        assert datasets_resp.status_code == 200
        payload = datasets_resp.json()
        assert [d["id"] for d in payload["local"]] == ["local_slow.json"]
        assert [d["id"] for d in payload["repository"]] == ["repo_a", "repo_b"]

    # If the loaders blocked the event loop, /health would wait ~0.55s+.
    assert max(health_latencies) < 0.4, f"Health latencies stalled: {health_latencies}"


def test_workflow_filter_parses_each_unchanged_local_json_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GET /api/eval/datasets?workflow=<name> parses each local JSON file once."""
    dataset_dir = _make_local_dataset_dir(tmp_path, monkeypatch)
    file_a = dataset_dir / "alpha.json"
    file_b = dataset_dir / "beta.json"
    file_a.write_text(
        json.dumps(
            [{"task_id": "a1", "prompt": "p1"}, {"task_id": "a2", "prompt": "p2"}]
        ),
        encoding="utf-8",
    )
    file_b.write_text(
        json.dumps([{"task_id": "b1", "other": "x"}]),
        encoding="utf-8",
    )

    monkeypatch.setattr(evaluation_routes, "_LANGCHAIN_AVAILABLE", True)
    monkeypatch.setattr(evaluation_routes, "list_repository_datasets", lambda: [])
    monkeypatch.setattr(evaluation_routes, "list_eval_sets", lambda: [])
    monkeypatch.setattr(
        evaluation_routes,
        "load_workflow_config",
        lambda _name: SimpleNamespace(inputs={"prompt": object()}),
    )
    monkeypatch.setattr(
        evaluation_routes,
        "match_workflow_dataset",
        lambda _wf, sample: ("prompt" in sample, []),
    )

    real_loads = datasets_module.json.loads
    parse_calls = 0

    def counting_loads(text: str, *args: Any, **kwargs: Any) -> Any:
        nonlocal parse_calls
        parse_calls += 1
        return real_loads(text, *args, **kwargs)

    monkeypatch.setattr(datasets_module.json, "loads", counting_loads)

    app = create_app()
    client = TestClient(app)

    resp1 = client.get("/api/eval/datasets", params={"workflow": "wf"})
    assert resp1.status_code == 200, resp1.text
    # Exactly 1 parse per local file (2 files total), not 3+ parses per file.
    assert parse_calls == 2
    payload1 = resp1.json()
    assert len(payload1["local"]) == 1
    assert payload1["local"][0]["id"].endswith("alpha.json")
    assert payload1["local"][0]["sample_count"] == 2

    # Second request against unchanged files hits the mtime cache with 0 parses.
    parses_before_second = parse_calls
    resp2 = client.get("/api/eval/datasets", params={"workflow": "wf"})
    assert resp2.status_code == 200, resp2.text
    assert parse_calls == parses_before_second


def test_modifying_local_json_invalidates_mtime_cache(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Updating a local JSON file invalidates its mtime/size-keyed cache entry."""
    dataset_dir = _make_local_dataset_dir(tmp_path, monkeypatch)
    dataset_path = dataset_dir / "mutable.json"
    dataset_path.write_text(
        json.dumps([{"task_id": "t1", "prompt": "initial"}]),
        encoding="utf-8",
    )

    monkeypatch.setattr(evaluation_routes, "_LANGCHAIN_AVAILABLE", True)
    monkeypatch.setattr(evaluation_routes, "list_repository_datasets", lambda: [])
    monkeypatch.setattr(evaluation_routes, "list_eval_sets", lambda: [])
    monkeypatch.setattr(
        evaluation_routes,
        "load_workflow_config",
        lambda _name: SimpleNamespace(inputs={"prompt": object()}),
    )
    monkeypatch.setattr(
        evaluation_routes,
        "match_workflow_dataset",
        lambda _wf, sample: ("prompt" in sample, []),
    )

    app = create_app()
    client = TestClient(app)

    resp1 = client.get("/api/eval/datasets", params={"workflow": "wf"})
    assert resp1.status_code == 200
    assert resp1.json()["local"][0]["sample_count"] == 1

    # Modify file content and bump mtime explicitly to guarantee key change.
    dataset_path.write_text(
        json.dumps(
            [
                {"task_id": "t1", "prompt": "updated"},
                {"task_id": "t2", "prompt": "second"},
                {"task_id": "t3", "prompt": "third"},
            ]
        ),
        encoding="utf-8",
    )
    st = dataset_path.stat()
    os.utime(dataset_path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))

    resp2 = client.get("/api/eval/datasets", params={"workflow": "wf"})
    assert resp2.status_code == 200
    assert resp2.json()["local"][0]["sample_count"] == 3

    sample, meta = datasets_module.load_local_dataset_sample(
        "tests/fixtures/datasets/mutable.json", sample_index=0
    )
    assert sample["prompt"] == "updated"
    assert meta["sample_count"] == 3


def test_local_metadata_cache_enforces_max_entries(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """In-memory metadata cache evicts oldest entries when exceeding its bound."""
    dataset_dir = _make_local_dataset_dir(tmp_path, monkeypatch)
    monkeypatch.setattr(datasets_module, "_LOCAL_METADATA_CACHE_MAX_ENTRIES", 3)

    for idx in range(5):
        path = dataset_dir / f"ds_{idx}.json"
        path.write_text(json.dumps([{"task_id": f"t-{idx}"}]), encoding="utf-8")
        assert datasets_module._get_local_dataset_metadata(path).sample_count == 1

    assert len(datasets_module._LOCAL_METADATA_CACHE) == 3


def test_resolve_local_dataset_avoids_directory_scan_and_blocks_escapes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """_resolve_local_dataset resolves directly without calling list_local_datasets."""
    dataset_dir = _make_local_dataset_dir(tmp_path, monkeypatch)
    valid_path = dataset_dir / "valid.json"
    valid_path.write_text(json.dumps([{"task_id": "1"}]), encoding="utf-8")
    non_json_path = dataset_dir / "notes.txt"
    non_json_path.write_text("not json", encoding="utf-8")
    outside_path = tmp_path / "secret.json"
    outside_path.write_text(json.dumps([{"task_id": "x"}]), encoding="utf-8")

    def _fail_scan(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("list_local_datasets must not be called")

    monkeypatch.setattr(datasets_module, "list_local_datasets", _fail_scan)

    resolved = datasets_module._resolve_local_dataset(
        "tests/fixtures/datasets/valid.json"
    )
    assert resolved == valid_path.resolve()

    with pytest.raises(ValueError, match="not found or not allowed"):
        datasets_module._resolve_local_dataset("tests/fixtures/datasets/notes.txt")

    with pytest.raises(ValueError, match="not found or not allowed"):
        datasets_module._resolve_local_dataset(
            "tests/fixtures/datasets/../../../secret.json"
        )

    with pytest.raises(ValueError, match="not found or not allowed"):
        datasets_module._resolve_local_dataset("secret.json")


def test_load_local_dataset_sample_nonzero_index_parses_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Loading sample_index > 0 computes sample_count from the already-parsed payload."""
    dataset_dir = _make_local_dataset_dir(tmp_path, monkeypatch)
    path = dataset_dir / "multi.json"
    path.write_text(
        json.dumps([{"task_id": f"t-{i}", "prompt": f"p-{i}"} for i in range(4)]),
        encoding="utf-8",
    )

    real_loads = datasets_module.json.loads
    parse_calls = 0

    def counting_loads(text: str, *args: Any, **kwargs: Any) -> Any:
        nonlocal parse_calls
        parse_calls += 1
        return real_loads(text, *args, **kwargs)

    monkeypatch.setattr(datasets_module.json, "loads", counting_loads)

    sample, meta = datasets_module.load_local_dataset_sample(
        "tests/fixtures/datasets/multi.json", sample_index=2
    )
    assert sample["task_id"] == "t-2"
    assert meta["sample_count"] == 4
    assert parse_calls == 1


@pytest.mark.asyncio
async def test_repository_filter_enforces_timeout_and_bounded_concurrency(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bounded parallel filtering respects max_concurrency, skips timeouts, and keeps cache intact."""
    cache_dir = tmp_path / "bench_cache"
    monkeypatch.setattr(bench_loader, "CACHE_DIR", cache_dir)

    max_allowed = 2
    active = 0
    peak_active = 0
    lock = threading.Lock()
    upstream_recovers = threading.Event()

    fake_defs = {
        f"bench_{i}": BenchmarkDefinition(
            id=f"bench_{i}",
            name=f"Bench {i}",
            description="Synthetic",
            benchmark_type=BenchmarkType.FUNCTION_LEVEL,
            size=10,
            source=DataSource.HUGGINGFACE,
            source_url=f"org/bench_{i}",
        )
        for i in range(6)
    }
    monkeypatch.setattr(bench_loader, "BENCHMARK_DEFINITIONS", fake_defs)

    def fake_load_source(
        benchmark: BenchmarkDefinition, limit: int | None, offset: int
    ) -> list[bench_loader.BenchmarkTask]:
        nonlocal active, peak_active
        with lock:
            active += 1
            peak_active = max(peak_active, active)
        try:
            if benchmark.id == "bench_3":
                # An upstream that answers only after the filter has given up.
                upstream_recovers.wait(timeout=10)
            else:
                time.sleep(0.02)
            return [
                bench_loader.BenchmarkTask(
                    task_id=f"{benchmark.id}-0",
                    benchmark_id=benchmark.id,
                    prompt=f"prompt-{benchmark.id}",
                )
            ]
        finally:
            with lock:
                active -= 1

    monkeypatch.setattr(bench_loader, "_load_tasks_from_source", fake_load_source)

    datasets = [{"id": f"bench_{i}", "source": "repository"} for i in range(6)]
    workflow_def = SimpleNamespace(inputs={"prompt": object()})
    monkeypatch.setattr(
        evaluation_routes,
        "match_workflow_dataset",
        lambda _wf, sample: ("prompt" in sample, []),
    )

    filtered = await evaluation_routes._filter_datasets_for_workflow_async(
        datasets,
        workflow_def,
        lambda dataset_id: datasets_module.load_repository_dataset_sample(
            dataset_id, sample_index=0
        ),
        max_concurrency=max_allowed,
        # Each load also writes and syncs a cache file, which is slow on a busy disk.
        per_dataset_timeout=2.0,
    )

    # bench_3 timed out and was skipped; all others succeeded in original order.
    assert [d["id"] for d in filtered] == [
        "bench_0",
        "bench_1",
        "bench_2",
        "bench_4",
        "bench_5",
    ]
    assert peak_active <= max_allowed
    # Let the abandoned worker finish writing, then check for corrupt JSON files
    # and leftover .tmp files.
    upstream_recovers.set()
    deadline = time.monotonic() + 10
    while len(list(cache_dir.glob("*.json"))) < len(datasets):
        assert time.monotonic() < deadline, "the late load never reached the cache"
        await asyncio.sleep(0.02)
    json_files = list(cache_dir.glob("*.json"))
    for cache_file in json_files:
        parsed = json.loads(cache_file.read_text(encoding="utf-8"))
        assert "benchmark_id" in parsed and "data" in parsed
    assert list(cache_dir.glob("*.tmp")) == []
