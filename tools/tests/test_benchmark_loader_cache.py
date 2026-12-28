"""Concurrency and atomicity tests for tools.agents.benchmarks.loader cache writes."""

from __future__ import annotations

import concurrent.futures
import json
from pathlib import Path

import pytest

from tools.agents.benchmarks import loader as bench_loader
from tools.agents.benchmarks.datasets import (
    BenchmarkDefinition,
    BenchmarkType,
    DataSource,
)


def test_save_to_cache_concurrent_writes_do_not_corrupt_json(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Concurrent save_to_cache / load_from_cache calls keep .cache/*.json valid."""
    cache_dir = tmp_path / ".cache"
    monkeypatch.setattr(bench_loader, "CACHE_DIR", cache_dir)

    errors: list[Exception] = []

    def writer(worker_id: int) -> None:
        try:
            for iteration in range(15):
                payload = [
                    {
                        "task_id": f"task-{worker_id}-{iteration}",
                        "benchmark_id": "shared_bench",
                        "prompt": "x" * 200,
                    }
                ]
                bench_loader.save_to_cache(payload, "shared_bench")
                loaded = bench_loader.load_from_cache("shared_bench")
                assert isinstance(loaded, list)
                assert len(loaded) == 1
        except Exception as exc:  # pragma: no cover - surfaced by assertion below
            errors.append(exc)

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as executor:
        futures = [executor.submit(writer, i) for i in range(6)]
        for future in futures:
            future.result()

    assert errors == []
    cache_path = bench_loader.get_cache_path("shared_bench")
    parsed = json.loads(cache_path.read_text(encoding="utf-8"))
    assert parsed["benchmark_id"] == "shared_bench"
    assert isinstance(parsed["data"], list)
    assert list(cache_dir.glob("*.tmp")) == []


def test_save_to_cache_cleans_up_temp_file_on_serialization_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed JSON dump leaves no stray .tmp files behind."""
    cache_dir = tmp_path / ".cache"
    monkeypatch.setattr(bench_loader, "CACHE_DIR", cache_dir)

    with pytest.raises(TypeError):
        bench_loader.save_to_cache({"bad": object()}, "broken_bench")

    assert list(cache_dir.glob("*.tmp")) == []
    assert not bench_loader.get_cache_path("broken_bench").exists()


def test_parallel_load_benchmark_calls_produce_valid_cache_files(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Parallel load_benchmark calls write valid cache files without corruption."""
    cache_dir = tmp_path / ".cache"
    monkeypatch.setattr(bench_loader, "CACHE_DIR", cache_dir)

    fake_defs = {
        f"b_{i}": BenchmarkDefinition(
            id=f"b_{i}",
            name=f"Benchmark {i}",
            description="Test",
            benchmark_type=BenchmarkType.FUNCTION_LEVEL,
            size=2,
            source=DataSource.HUGGINGFACE,
            source_url=f"org/b_{i}",
        )
        for i in range(4)
    }
    monkeypatch.setattr(bench_loader, "BENCHMARK_DEFINITIONS", fake_defs)
    monkeypatch.setattr(
        bench_loader,
        "_load_tasks_from_source",
        lambda benchmark, _limit, _offset: [
            bench_loader.BenchmarkTask(
                task_id=f"{benchmark.id}-0",
                benchmark_id=benchmark.id,
                prompt="solve it",
            )
        ],
    )

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
        futures = [
            executor.submit(bench_loader.load_benchmark, f"b_{i % 4}", limit=1)
            for i in range(16)
        ]
        results = [future.result() for future in futures]

    assert all(len(tasks) == 1 for tasks in results)
    assert list(cache_dir.glob("*.tmp")) == []
    for i in range(4):
        cache_file = bench_loader.get_cache_path(f"b_{i}")
        parsed = json.loads(cache_file.read_text(encoding="utf-8"))
        assert parsed["benchmark_id"] == f"b_{i}"
        assert len(parsed["data"]) == 1
