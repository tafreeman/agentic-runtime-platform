"""Tests for workflow run logger record shaping.

ADR-008 Phase 3 — Tier 1 (branching, error paths) and Tier 2 (contracts,
boundaries) tests for _safe_serialize, _truncate, build_step_record,
build_run_record, and RunLogger.
"""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from agentic_v2.contracts import StepResult, StepStatus, WorkflowResult
from agentic_v2.workflows.run_logger import (
    RunLogger,
    _safe_serialize,
    _truncate,
    build_run_record,
    build_step_record,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _result(
    *,
    status: StepStatus = StepStatus.SUCCESS,
    steps: list[StepResult] | None = None,
    end_time: datetime | None = None,
    workflow_id: str = "wf-test-1",
    workflow_name: str = "test_workflow",
) -> WorkflowResult:
    return WorkflowResult(
        workflow_id=workflow_id,
        workflow_name=workflow_name,
        overall_status=status,
        steps=steps or [],
        final_output={},
        end_time=end_time,
    )


def _step(
    *,
    name: str = "step-1",
    status: StepStatus = StepStatus.SUCCESS,
    metadata: dict[str, Any] | None = None,
) -> StepResult:
    return StepResult(
        step_name=name,
        status=status,
        agent_role="coder",
        tier=2,
        model_used="gpt-4o",
        retry_count=0,
        input_data={"prompt": "hello"},
        output_data={"code": "print('hi')"},
        metadata=metadata or {},
    )


# ---------------------------------------------------------------------------
# Existing tests (preserved)
# ---------------------------------------------------------------------------


def test_build_run_record_score_falls_back_to_success_rate():
    result = _result()

    record = build_run_record(result)

    assert "score" in record
    assert record["score"] == result.success_rate


def test_build_run_record_score_uses_evaluation_weighted_score():
    result = _result()

    record = build_run_record(
        result,
        extra={"evaluation": {"weighted_score": 87.5, "overall_score": 71.0}},
    )

    assert record["score"] == pytest.approx(87.5)


def test_summary_ignores_non_run_json_artifacts(tmp_path):
    logger = RunLogger(runs_dir=tmp_path)

    valid = build_run_record(_result())
    (tmp_path / "20260222T120000Z_test_workflow_success.json").write_text(
        json.dumps(valid),
        encoding="utf-8",
    )

    # Utility artifact (not a run record) should not crash summary().
    (tmp_path / "provider_limits.json").write_text(
        json.dumps({"checked": {"openai": {"ok": True}}}),
        encoding="utf-8",
    )

    summary = logger.summary()

    assert summary["total_runs"] == 1
    assert summary["success"] == 1
    assert summary["failed"] == 0
    assert summary["workflows"] == ["test_workflow"]


# ---------------------------------------------------------------------------
# _safe_serialize — Tier 1 branching tests
# ---------------------------------------------------------------------------


class TestSafeSerialize:
    """Tests for the _safe_serialize JSON fallback function."""

    def test_datetime_to_isoformat(self):
        """ADR-008 Phase 3: datetime objects serialize to ISO 8601 string."""
        dt = datetime(2026, 3, 17, 12, 0, 0, tzinfo=UTC)
        assert _safe_serialize(dt) == dt.isoformat()

    def test_step_status_to_value(self):
        """ADR-008 Phase 3: StepStatus serializes to its string value."""
        assert _safe_serialize(StepStatus.SUCCESS) == "success"
        assert _safe_serialize(StepStatus.FAILED) == "failed"

    def test_null_safe_sentinel(self):
        """ADR-008 Phase 3: _NullSafe sentinels serialize as None."""

        class _NullSafe:
            pass

        assert _safe_serialize(_NullSafe()) is None

    def test_pydantic_model_dump(self):
        """ADR-008 Phase 3: objects with model_dump() are serialized via it."""
        mock_obj = MagicMock()
        mock_obj.model_dump.return_value = {"key": "value"}
        assert _safe_serialize(mock_obj) == {"key": "value"}

    def test_path_to_string(self):
        """ADR-008 Phase 3: Path objects serialize to string."""
        p = Path("/some/path")
        assert _safe_serialize(p) == str(p)

    def test_fallback_to_str(self):
        """ADR-008 Phase 3: unknown types fall back to str()."""
        assert _safe_serialize(42) == "42"
        assert _safe_serialize(set()) == str(set())


# ---------------------------------------------------------------------------
# _truncate — Tier 1 branching tests
# ---------------------------------------------------------------------------


class TestTruncate:
    """Tests for the _truncate value limiter."""

    def test_short_string_unchanged(self):
        """ADR-008 Phase 3: strings under limit are untouched."""
        assert _truncate("short", max_len=100) == "short"

    def test_long_string_truncated(self):
        """ADR-008 Phase 3: strings over limit are truncated with count."""
        long_str = "x" * 200
        result = _truncate(long_str, max_len=50)
        assert result.startswith("x" * 50)
        assert "200 chars" in result

    def test_dict_values_truncated_recursively(self):
        """ADR-008 Phase 3: dict values are truncated recursively."""
        data = {"key": "a" * 100}
        result = _truncate(data, max_len=20)
        assert "100 chars" in result["key"]

    def test_list_values_truncated_recursively(self):
        """ADR-008 Phase 3: list items are truncated recursively."""
        data = ["b" * 100, "short"]
        result = _truncate(data, max_len=20)
        assert "100 chars" in result[0]
        assert result[1] == "short"

    def test_non_string_passthrough(self):
        """ADR-008 Phase 3: non-string/dict/list values pass through."""
        assert _truncate(42, max_len=5) == 42
        assert _truncate(None, max_len=5) is None


# ---------------------------------------------------------------------------
# build_step_record — Tier 2 contract tests
# ---------------------------------------------------------------------------


class TestBuildStepRecord:
    """Tests for build_step_record() output shape."""

    def test_includes_required_fields(self):
        """ADR-008 Phase 3: record contains all expected keys."""
        step = _step()
        record = build_step_record(step)
        required = {
            "step_name",
            "status",
            "agent_role",
            "tier",
            "model_used",
            "duration_ms",
            "retry_count",
            "tokens_used",
            "input",
            "output",
            "error",
            "error_type",
            "start_time",
            "end_time",
            "metadata",
        }
        assert required.issubset(record.keys())

    def test_tokens_used_extracted_from_metadata(self):
        """ADR-008 Phase 3: tokens_used pulled from metadata, then excluded from metadata dict."""
        step = _step(metadata={"tokens_used": 150, "latency": 42})
        record = build_step_record(step)
        assert record["tokens_used"] == 150
        # tokens_used should NOT appear in the metadata sub-dict
        assert record["metadata"] == {"latency": 42}

    def test_metadata_none_when_only_tokens_used(self):
        """ADR-008 Phase 3: metadata is None when tokens_used is the only key."""
        step = _step(metadata={"tokens_used": 100})
        record = build_step_record(step)
        assert record["metadata"] is None

    def test_status_value_serialized(self):
        """ADR-008 Phase 3: enum status serializes to its .value string."""
        step = _step(status=StepStatus.FAILED)
        record = build_step_record(step)
        assert record["status"] == "failed"

    def test_validation_failure_returns_fallback_record(self, caplog):
        """Defensive ValidationError handling: a malformed step yields a
        minimal fallback record instead of raising. The original validation
        error must surface in metadata so it remains visible in the run log.
        """
        import logging

        # Use a duck-typed step whose ``tier`` is a non-coercible value to
        # provoke a ValidationError inside StepResultRecord.
        bad_step = MagicMock()
        bad_step.step_name = "bad-step"
        bad_step.status = StepStatus.SUCCESS
        bad_step.agent_role = "coder"
        bad_step.tier = ["not", "an", "int"]
        bad_step.model_used = "gpt-4o"
        bad_step.duration_ms = 12.3
        bad_step.retry_count = 0
        bad_step.metadata = {}
        bad_step.input_data = {}
        bad_step.output_data = {}
        bad_step.error = None
        bad_step.error_type = None
        bad_step.start_time = None
        bad_step.end_time = None

        with caplog.at_level(logging.WARNING, logger="agentic_v2.workflows.run_logger"):
            record = build_step_record(bad_step)

        assert record["step_name"] == "bad-step"
        assert record["status"] == "error"
        assert record["error_type"] == "ValidationError"
        assert record["metadata"] is not None
        assert "validation_error" in record["metadata"]
        # Original status surfaced for forensics
        assert record["metadata"]["original_status"] == "success"
        # Loudly logged — never silently swallowed
        assert any("validation failed" in r.message.lower() for r in caplog.records)

    def test_validation_success_still_returns_validated_dict(self):
        """A well-formed step round-trips through StepResultRecord without the fallback
        path firing."""
        step = _step(metadata={"tokens_used": 42})
        record = build_step_record(step)
        # Happy path: no validation_error metadata key, real status preserved.
        assert record["status"] == "success"
        if record.get("metadata") is not None:
            assert "validation_error" not in record["metadata"]


# ---------------------------------------------------------------------------
# build_run_record — Tier 2 boundary tests
# ---------------------------------------------------------------------------


class TestBuildRunRecord:
    """Tests for build_run_record() output shape and scoring logic."""

    def test_uses_overall_score_when_no_weighted(self):
        """ADR-008 Phase 3: overall_score used when weighted_score absent."""
        result = _result()
        record = build_run_record(result, extra={"evaluation": {"overall_score": 65.0}})
        assert record["score"] == pytest.approx(65.0)

    def test_non_numeric_evaluation_scores_ignored(self):
        """ADR-008 Phase 3: non-numeric scores fall back to success_rate."""
        result = _result()
        record = build_run_record(
            result, extra={"evaluation": {"weighted_score": "N/A"}}
        )
        assert record["score"] == result.success_rate

    def test_extra_dict_attached(self):
        """ADR-008 Phase 3: extra dict is included in output when provided."""
        result = _result()
        record = build_run_record(result, extra={"tag": "nightly"})
        assert record["extra"] == {"tag": "nightly"}

    def test_no_extra_when_none(self):
        """ADR-008 Phase 3: 'extra' key absent when None."""
        result = _result()
        record = build_run_record(result)
        assert "extra" not in record

    def test_dataset_meta_included(self):
        """ADR-008 Phase 3: dataset metadata appears in record."""
        result = _result()
        meta = {"source": "benchmark", "task_id": "t-001"}
        record = build_run_record(result, dataset_meta=meta)
        assert record["dataset"] == meta

    def test_steps_serialized(self):
        """ADR-008 Phase 3: steps list contains build_step_record output."""
        step = _step(name="analyze")
        result = _result(steps=[step])
        record = build_run_record(result)
        assert len(record["steps"]) == 1
        assert record["steps"][0]["step_name"] == "analyze"


# ---------------------------------------------------------------------------
# RunLogger — Tier 1/2 integration tests
# ---------------------------------------------------------------------------


class TestRunLogger:
    """Tests for the RunLogger file persistence class."""

    def test_creates_directory_on_init(self, tmp_path):
        """ADR-008 Phase 3: RunLogger creates runs_dir if absent."""
        runs_dir = tmp_path / "sub" / "runs"
        assert not runs_dir.exists()
        RunLogger(runs_dir=runs_dir)
        assert runs_dir.exists()

    def test_log_creates_json_file(self, tmp_path):
        """ADR-008 Phase 3: log() writes a JSON file to runs_dir."""
        rl = RunLogger(runs_dir=tmp_path)
        result = _result()
        path = rl.log(result)
        assert path.exists()
        assert path.suffix == ".json"
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["workflow_name"] == "test_workflow"

    def test_log_filename_contains_workflow_and_status(self, tmp_path):
        """ADR-008 Phase 3: filename encodes workflow name and status."""
        rl = RunLogger(runs_dir=tmp_path)
        path = rl.log(_result())
        assert "test_workflow" in path.name
        assert "wf-test-1" in path.name
        assert "success" in path.name

    def test_log_filenames_do_not_collide_for_same_timestamp(
        self, tmp_path, monkeypatch
    ):
        """ADR-008 Phase 3: concurrent logs keep distinct filenames per run id."""
        rl = RunLogger(runs_dir=tmp_path)
        frozen_now = datetime(2026, 5, 2, 18, 20, 21, 123456, tzinfo=UTC)

        class _FrozenDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return frozen_now if tz is not None else frozen_now.replace(tzinfo=None)

        monkeypatch.setattr("agentic_v2.workflows.run_logger.datetime", _FrozenDateTime)

        first = rl.log(_result(workflow_id="wf-test-1"))
        second = rl.log(_result(workflow_id="wf-test-2"))

        assert first != second
        assert first.exists()
        assert second.exists()

    def test_list_runs_returns_all(self, tmp_path):
        """ADR-008 Phase 3: list_runs returns all JSON files."""
        rl = RunLogger(runs_dir=tmp_path)
        rl.log(_result())
        rl.log(_result(status=StepStatus.FAILED))
        assert len(rl.list_runs()) == 2

    def test_list_runs_filters_by_workflow_name(self, tmp_path):
        """ADR-008 Phase 3: list_runs filters by workflow name."""
        rl = RunLogger(runs_dir=tmp_path)
        rl.log(_result())
        # Create a file with a different workflow name pattern
        (tmp_path / "20260317T000000Z_other_wf_success.json").write_text(
            json.dumps({"workflow_name": "other_wf", "status": "success"}),
            encoding="utf-8",
        )
        filtered = rl.list_runs(workflow_name="test_workflow")
        assert all("test_workflow" in p.name for p in filtered)

    def test_load_run_roundtrips(self, tmp_path):
        """ADR-008 Phase 3: load_run reads back what log() wrote."""
        rl = RunLogger(runs_dir=tmp_path)
        path = rl.log(_result())
        loaded = rl.load_run(path)
        assert loaded["run_id"] == "wf-test-1"

    def test_resolve_run_path_accepts_exact_filename(self, tmp_path):
        """ADR-008 Phase 3: resolve_run_path returns exact filenames unchanged."""
        rl = RunLogger(runs_dir=tmp_path)
        path = rl.log(_result())

        assert rl.resolve_run_path(path.name) == path

    def test_resolve_run_path_finds_timestamped_file_by_run_id(self, tmp_path):
        """ADR-008 Phase 3: resolve_run_path maps run_id.json to the logged file."""
        rl = RunLogger(runs_dir=tmp_path)
        path = rl.log(_result())

        assert rl.resolve_run_path("wf-test-1.json") == path

    def test_resolve_run_path_rejects_path_traversal(self, tmp_path):
        """ADR-008 Phase 3: resolve_run_path rejects path traversal attempts."""
        rl = RunLogger(runs_dir=tmp_path)
        rl.log(_result())

        assert rl.resolve_run_path("../wf-test-1.json") is None

    def test_summary_empty_directory(self, tmp_path):
        """ADR-008 Phase 3: summary returns total_runs=0 for empty dir."""
        rl = RunLogger(runs_dir=tmp_path)
        assert rl.summary() == {"total_runs": 0}

    def test_summary_skips_corrupt_json(self, tmp_path):
        """ADR-008 Phase 3: summary skips files that fail JSON parse."""
        rl = RunLogger(runs_dir=tmp_path)
        rl.log(_result())
        (tmp_path / "corrupt.json").write_text("NOT JSON{{{", encoding="utf-8")
        summary = rl.summary()
        assert summary["total_runs"] == 1

    def test_summary_avg_duration(self, tmp_path):
        """ADR-008 Phase 3: summary computes average duration from records."""
        rl = RunLogger(runs_dir=tmp_path)
        now = datetime.now(UTC)
        r = _result(end_time=now)
        path = rl.log(r)
        # Patch the file to have a known duration
        data = json.loads(path.read_text(encoding="utf-8"))
        data["total_duration_ms"] = 500
        path.write_text(json.dumps(data), encoding="utf-8")
        summary = rl.summary()
        assert summary["avg_duration_ms"] == pytest.approx(500.0)

    def test_runs_dir_property(self, tmp_path):
        """ADR-008 Phase 3: runs_dir property returns configured path."""
        rl = RunLogger(runs_dir=tmp_path)
        assert rl.runs_dir == tmp_path

    def test_accepts_string_path(self, tmp_path):
        """ADR-008 Phase 3: RunLogger accepts string path, not just Path."""
        rl = RunLogger(runs_dir=str(tmp_path))
        assert isinstance(rl.runs_dir, Path)


class TestRunLoggerHardening:
    def test_list_runs_does_not_treat_name_as_glob(self, tmp_path):
        rl = RunLogger(runs_dir=tmp_path)
        rl.log(_result(workflow_name="alpha", workflow_id="a"))
        rl.log(_result(workflow_name="beta", workflow_id="b"))
        assert rl.list_runs(workflow_name="*") == []
        assert rl.list_runs(workflow_name="[ab]*") == []
        assert len(rl.list_runs(workflow_name="alpha")) == 1

    def test_list_runs_confirms_recorded_name_on_sanitize_collision(self, tmp_path):
        rl = RunLogger(runs_dir=tmp_path)
        rl.log(_result(workflow_name="team/flow", workflow_id="t1"))
        rl.log(_result(workflow_name="team_flow", workflow_id="t2"))
        names = [rl.load_run(p)["workflow_name"] for p in rl.list_runs("team/flow")]
        assert names == ["team/flow"]

    def test_log_and_annotate_leave_no_temp_files(self, tmp_path):
        rl = RunLogger(runs_dir=tmp_path)
        path = rl.log(_result())
        rl.annotate_run(path, evaluation={"overall_score": 0.5})
        assert [p.suffix for p in tmp_path.iterdir()] == [".json"]

    def test_failed_write_keeps_original_record(self, tmp_path, monkeypatch):
        rl = RunLogger(runs_dir=tmp_path)
        path = rl.log(_result())
        before = path.read_text(encoding="utf-8")

        def _boom(self, target):
            raise OSError("disk full")

        monkeypatch.setattr(Path, "replace", _boom)
        with pytest.raises(OSError):
            rl.annotate_run(path, evaluation={"overall_score": 0.5})
        assert path.read_text(encoding="utf-8") == before
        assert [p.name for p in tmp_path.iterdir()] == [path.name]

    def test_list_runs_skips_non_mapping_json(self, tmp_path):
        rl = RunLogger(runs_dir=tmp_path)
        rl.log(_result(workflow_name="team/flow", workflow_id="t1"))
        (tmp_path / "20260101T000000Z_team_flow_x_success.json").write_text(
            "[1, 2]", encoding="utf-8"
        )
        assert len(rl.list_runs("team/flow")) == 1

    def test_atomic_write_works_for_near_limit_filenames(self, tmp_path):
        from agentic_v2.workflows.run_logger import _write_json_atomic

        target = tmp_path / ("a" * 250 + ".json")
        _write_json_atomic(target, {"ok": True})
        assert json.loads(target.read_text(encoding="utf-8")) == {"ok": True}

    @pytest.mark.skipif(
        __import__("sys").platform == "win32", reason="POSIX permission bits"
    )
    def test_annotate_preserves_record_permissions(self, tmp_path):
        rl = RunLogger(runs_dir=tmp_path)
        path = rl.log(_result())
        path.chmod(0o600)
        rl.annotate_run(path, evaluation={"overall_score": 0.5})
        assert path.stat().st_mode & 0o777 == 0o600

    @pytest.mark.skipif(
        __import__("sys").platform == "win32", reason="POSIX permission bits"
    )
    def test_temp_file_created_with_existing_mode(self, tmp_path, monkeypatch):
        import os

        from agentic_v2.workflows.run_logger import _write_json_atomic

        target = tmp_path / "rec.json"
        target.write_text("{}", encoding="utf-8")
        target.chmod(0o600)
        modes = []
        real_open = os.open

        def _spy(path, flags, mode=0o777):
            modes.append(mode)
            return real_open(path, flags, mode)

        monkeypatch.setattr(os, "open", _spy)
        _write_json_atomic(target, {"ok": 1})
        assert modes == [0o600]

    @pytest.mark.skipif(
        __import__("sys").platform == "win32", reason="POSIX permission bits"
    )
    def test_atomic_write_preserves_mode_under_restrictive_umask(self, tmp_path):
        import os

        from agentic_v2.workflows.run_logger import _write_json_atomic

        target = tmp_path / "rec.json"
        target.write_text("{}", encoding="utf-8")
        target.chmod(0o664)
        old = os.umask(0o077)
        try:
            _write_json_atomic(target, {"ok": 1})
        finally:
            os.umask(old)
        assert target.stat().st_mode & 0o777 == 0o664

    @pytest.mark.skipif(__import__("sys").platform == "win32", reason="POSIX metadata")
    def test_atomic_write_copies_extended_metadata(self, tmp_path, monkeypatch):
        import shutil

        from agentic_v2.workflows.run_logger import _write_json_atomic

        target = tmp_path / "rec.json"
        target.write_text("{}", encoding="utf-8")
        seen = []
        real = shutil.copystat
        monkeypatch.setattr(
            shutil, "copystat", lambda *a, **k: (seen.append(a), real(*a, **k))[1]
        )
        _write_json_atomic(target, {"ok": 1})
        assert seen and seen[0][0] == target


class TestRunLoggerMetadataCache:
    """Regression tests for the process-wide mtime metadata cache and glob lookup."""

    def test_summary_and_list_run_summaries_skip_json_loads_on_unchanged_files(
        self, tmp_path, monkeypatch
    ):
        from agentic_v2.workflows import run_logger as rl_mod

        rl_mod.clear_metadata_cache()
        base_logger = RunLogger(runs_dir=tmp_path)
        tenant_a = base_logger.for_tenant("tenant-a")
        tenant_a.log(
            _result(
                workflow_id="wf-cache-1",
                workflow_name="code_review",
                steps=[_step(metadata={"tokens_used": 120})],
            )
        )
        tenant_a.log(
            _result(
                workflow_id="wf-cache-2",
                workflow_name="code_review",
                status=StepStatus.FAILED,
                steps=[_step(metadata={"tokens_used": 80})],
            )
        )

        # Cold scan from a fresh tenant instance populates/verifies cache.
        first_summary = base_logger.for_tenant("tenant-a").summary()
        first_list = base_logger.for_tenant("tenant-a").list_run_summaries(limit=10)
        assert first_summary["total_runs"] == 2
        assert first_summary["tokens_30d"] == 200
        assert len(first_list) == 2

        loads_calls = 0
        real_loads = json.loads

        def _counting_loads(*args: Any, **kwargs: Any) -> Any:
            nonlocal loads_calls
            loads_calls += 1
            return real_loads(*args, **kwargs)

        monkeypatch.setattr(rl_mod.json, "loads", _counting_loads)

        # Warm polls across separate RunLogger.for_tenant() instances must not
        # re-parse unchanged JSON files.
        second_summary = base_logger.for_tenant("tenant-a").summary()
        second_list = base_logger.for_tenant("tenant-a").list_run_summaries(limit=10)

        assert second_summary == first_summary
        assert second_list == first_list
        assert loads_calls == 0

    def test_annotate_run_refreshes_metadata_cache(self, tmp_path, monkeypatch):
        from agentic_v2.workflows import run_logger as rl_mod

        rl_mod.clear_metadata_cache()
        rl = RunLogger(runs_dir=tmp_path)
        path = rl.log(_result(workflow_id="wf-annotate-1"))

        before = rl.list_run_summaries(limit=10)
        assert len(before) == 1
        assert before[0]["evaluation_score"] is None
        assert before[0]["evaluation_grade"] is None

        rl.annotate_run(
            path,
            evaluation={"weighted_score": 91.5, "overall_score": 88.0, "grade": "A"},
        )

        loads_calls = 0
        real_loads = json.loads

        def _counting_loads(*args: Any, **kwargs: Any) -> Any:
            nonlocal loads_calls
            loads_calls += 1
            return real_loads(*args, **kwargs)

        monkeypatch.setattr(rl_mod.json, "loads", _counting_loads)

        after = rl.list_run_summaries(limit=10)
        assert len(after) == 1
        assert after[0]["evaluation_score"] == pytest.approx(91.5)
        assert after[0]["evaluation_grade"] == "A"
        assert loads_calls == 0

    def test_external_file_modification_invalidates_cache(self, tmp_path):
        from agentic_v2.workflows import run_logger as rl_mod

        rl_mod.clear_metadata_cache()
        rl = RunLogger(runs_dir=tmp_path)
        path = rl.log(
            _result(
                workflow_id="wf-mod-1",
                status=StepStatus.SUCCESS,
                steps=[_step(metadata={"tokens_used": 100})],
            )
        )

        initial = rl.summary()
        assert initial["success"] == 1
        assert initial["failed"] == 0
        assert initial["tokens_30d"] == 100

        # Externally rewrite the JSON file with updated status and token count.
        data = json.loads(path.read_text(encoding="utf-8"))
        data["status"] = "failed"
        data["total_duration_ms"] = 1234.0
        data["steps"] = [{"step_name": "step-1", "tokens_used": 450}]
        path.write_text(json.dumps(data), encoding="utf-8")

        updated = rl.summary()
        assert updated["success"] == 0
        assert updated["failed"] == 1
        assert updated["avg_duration_ms"] == pytest.approx(1234.0)
        assert updated["tokens_30d"] == 450

        listed = rl.list_run_summaries(limit=10)
        assert listed[0]["status"] == "failed"
        assert listed[0]["total_duration_ms"] == pytest.approx(1234.0)

    def test_deleted_run_file_evicted_from_cache(self, tmp_path):
        from agentic_v2.workflows import run_logger as rl_mod

        rl_mod.clear_metadata_cache()
        rl = RunLogger(runs_dir=tmp_path)
        first = rl.log(_result(workflow_id="wf-del-1"))
        second = rl.log(_result(workflow_id="wf-del-2"))

        assert rl.summary()["total_runs"] == 2
        assert str(first.resolve()) in rl_mod._METADATA_CACHE

        first.unlink()

        summary = rl.summary()
        assert summary["total_runs"] == 1
        assert str(first.resolve()) not in rl_mod._METADATA_CACHE
        assert str(second.resolve()) in rl_mod._METADATA_CACHE
        assert rl.resolve_run_path("wf-del-1") is None
        assert rl.resolve_run_path("wf-del-2") == second

    def test_resolve_run_path_uses_filename_glob_on_cold_cache(
        self, tmp_path, monkeypatch
    ):
        from agentic_v2.workflows import run_logger as rl_mod

        rl = RunLogger(runs_dir=tmp_path)
        paths = [
            rl.log(_result(workflow_id=f"wf-glob-{idx}", workflow_name="code_review"))
            for idx in range(15)
        ]

        # Clear cache to simulate a cold lookup.
        rl_mod.clear_metadata_cache()

        loads_calls = 0
        real_loads = json.loads

        def _counting_loads(*args: Any, **kwargs: Any) -> Any:
            nonlocal loads_calls
            loads_calls += 1
            return real_loads(*args, **kwargs)

        monkeypatch.setattr(rl_mod.json, "loads", _counting_loads)

        # Cold lookup should glob the target file and parse only that 1 file.
        resolved = rl.resolve_run_path("wf-glob-0")
        assert resolved == paths[0]
        assert loads_calls == 1

        # Warm lookup should hit the run_id index with 0 JSON parses.
        resolved_warm = rl.resolve_run_path("wf-glob-0")
        assert resolved_warm == paths[0]
        assert loads_calls == 1

    def test_resolve_run_path_legacy_filename_without_run_id(
        self, tmp_path, monkeypatch
    ):
        from agentic_v2.workflows import run_logger as rl_mod

        legacy_path = tmp_path / "20260502T181725Z_code_review_failed.json"
        legacy_path.write_text(
            json.dumps(
                {
                    "run_id": "legacy-run-xyz",
                    "workflow_name": "code_review",
                    "status": "failed",
                    "steps": [],
                }
            ),
            encoding="utf-8",
        )
        rl_mod.clear_metadata_cache()
        rl = RunLogger(runs_dir=tmp_path)

        assert rl.resolve_run_path("legacy-run-xyz") == legacy_path

        loads_calls = 0
        real_loads = json.loads

        def _counting_loads(*args: Any, **kwargs: Any) -> Any:
            nonlocal loads_calls
            loads_calls += 1
            return real_loads(*args, **kwargs)

        monkeypatch.setattr(rl_mod.json, "loads", _counting_loads)
        assert rl.resolve_run_path("legacy-run-xyz.json") == legacy_path
        assert loads_calls == 0

    def test_list_run_summaries_filtering_and_limit(self, tmp_path):
        from agentic_v2.workflows import run_logger as rl_mod

        rl_mod.clear_metadata_cache()
        rl = RunLogger(runs_dir=tmp_path)
        rl.log(_result(workflow_name="team/flow", workflow_id="t1"))
        rl.log(_result(workflow_name="team_flow", workflow_id="t2"))
        rl.log(_result(workflow_name="team/flow", workflow_id="t3"))
        # Non-run JSON artifact should be ignored.
        (tmp_path / "20260502T181725Z_team_flow_artifact.json").write_text(
            json.dumps({"not_a_run": True}), encoding="utf-8"
        )

        assert rl.list_run_summaries(limit=0) == []
        filtered = rl.list_run_summaries(workflow_name="team/flow", limit=10)
        assert {item["run_id"] for item in filtered} == {"t1", "t3"}
        limited = rl.list_run_summaries(limit=2)
        assert len(limited) == 2

    def test_metadata_cache_concurrent_access(self, tmp_path):
        from concurrent.futures import ThreadPoolExecutor

        from agentic_v2.workflows import run_logger as rl_mod

        rl_mod.clear_metadata_cache()
        rl = RunLogger(runs_dir=tmp_path)
        for idx in range(10):
            rl.log(_result(workflow_id=f"wf-conc-{idx}"))

        def _worker(worker_id: int) -> bool:
            tenant_rl = RunLogger(runs_dir=tmp_path)
            s = tenant_rl.summary()
            items = tenant_rl.list_run_summaries(limit=20)
            found = tenant_rl.resolve_run_path(f"wf-conc-{worker_id % 10}")
            return s["total_runs"] >= 10 and len(items) >= 10 and found is not None

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(_worker, range(32)))

        assert all(results)

    def test_list_run_summaries_cursor_pagination_over_50_runs(self, tmp_path):
        from agentic_v2.workflows import run_logger as rl_mod

        rl_mod.clear_metadata_cache()
        rl = RunLogger(runs_dir=tmp_path)
        for idx in range(120):
            ts = f"20260501T{idx // 60:02d}{idx % 60:02d}00Z"
            payload = {
                "run_id": f"run-{idx:03d}",
                "workflow_name": "code_review",
                "status": "success",
                "start_time": f"2026-05-01T{idx // 60:02d}:{idx % 60:02d}:00+00:00",
                "steps": [],
            }
            (tmp_path / f"{ts}_code_review_run-{idx:03d}_success.json").write_text(
                json.dumps(payload), encoding="utf-8"
            )

        page1 = rl.list_run_summaries(limit=50, return_page=True)
        assert page1.total_matched == 120
        assert len(page1.items) == 50
        assert page1.next_cursor is not None

        page2 = rl.list_run_summaries(
            limit=50, cursor=page1.next_cursor, return_page=True
        )
        assert page2.total_matched == 120
        assert len(page2.items) == 50
        assert page2.next_cursor is not None

        page3 = rl.list_run_summaries(
            limit=50, cursor=page2.next_cursor, return_page=True
        )
        assert page3.total_matched == 120
        assert len(page3.items) == 20
        assert page3.next_cursor is None

        all_ids = [
            item["run_id"] for page in (page1, page2, page3) for item in page.items
        ]
        assert len(all_ids) == 120
        assert len(set(all_ids)) == 120
        assert all_ids == [f"run-{idx:03d}" for idx in range(119, -1, -1)]

    def test_list_run_summaries_cancelled_normalization_query_and_date_bounds(
        self, tmp_path
    ):
        from agentic_v2.workflows import run_logger as rl_mod

        rl_mod.clear_metadata_cache()
        rl = RunLogger(runs_dir=tmp_path)

        # Write 55 newer success runs so older cancelled/failed runs sit past 50.
        for idx in range(55):
            ts = f"20260520T00{idx:02d}00Z"
            payload = {
                "run_id": f"recent-{idx:02d}",
                "workflow_name": "code_review",
                "status": "success",
                "start_time": f"2026-05-20T00:{idx:02d}:00+00:00",
                "steps": [],
            }
            (tmp_path / f"{ts}_code_review_recent-{idx:02d}_success.json").write_text(
                json.dumps(payload), encoding="utf-8"
            )

        older_runs = [
            (
                "20260505T100000Z_doc_audit_old-cancel-uk_cancelled.json",
                {
                    "run_id": "old-cancel-uk",
                    "workflow_name": "doc_audit",
                    "status": "cancelled",
                    "start_time": "2026-05-05T10:00:00+00:00",
                    "steps": [],
                },
            ),
            (
                "20260506T100000Z_doc_audit_old-cancel-us_canceled.json",
                {
                    "run_id": "old-cancel-us",
                    "workflow_name": "doc_audit",
                    "status": "canceled",
                    "start_time": "2026-05-06T10:00:00+00:00",
                    "steps": [],
                },
            ),
            (
                "20260510T100000Z_eval_suite_old-fail_failed.json",
                {
                    "run_id": "old-fail",
                    "workflow_name": "eval_suite",
                    "status": "failed",
                    "start_time": "2026-05-10T10:00:00+00:00",
                    "steps": [],
                },
            ),
        ]
        for fname, payload in older_runs:
            (tmp_path / fname).write_text(json.dumps(payload), encoding="utf-8")

        cancelled_page = rl.list_run_summaries(
            status="cancelled", limit=50, return_page=True
        )
        assert cancelled_page.total_matched == 2
        assert {item["run_id"] for item in cancelled_page.items} == {
            "old-cancel-uk",
            "old-cancel-us",
        }

        # American spelling in query param also normalizes to cancelled.
        canceled_page = rl.list_run_summaries(
            status="canceled", limit=50, return_page=True
        )
        assert canceled_page.total_matched == 2

        # Substring query finds older runs past the 50-run boundary.
        query_page = rl.list_run_summaries(query="old-fail", limit=50, return_page=True)
        assert query_page.total_matched == 1
        assert query_page.items[0]["run_id"] == "old-fail"

        # Date bounds restrict to [since, until].
        bounded = rl.list_run_summaries(
            since="2026-05-05T12:00:00Z",
            until="2026-05-11T00:00:00Z",
            limit=50,
            return_page=True,
        )
        assert bounded.total_matched == 2
        assert {item["run_id"] for item in bounded.items} == {
            "old-cancel-us",
            "old-fail",
        }

        # Invalid cursor or timestamp raises ValueError.
        with pytest.raises(ValueError, match="Invalid cursor"):
            rl.list_run_summaries(cursor="!!!not-base64!!!", return_page=True)
        with pytest.raises(ValueError, match="Invalid since"):
            rl.list_run_summaries(since="not-a-timestamp", return_page=True)

    def test_summary_normalizes_statuses_and_supports_query_and_date_bounds(
        self, tmp_path
    ):
        from agentic_v2.workflows import run_logger as rl_mod

        rl_mod.clear_metadata_cache()
        rl = RunLogger(runs_dir=tmp_path)

        records = [
            (
                "20260501T100000Z_code_review_r1_success.json",
                {
                    "run_id": "r1-alpha",
                    "workflow_name": "code_review",
                    "status": "success",
                    "total_duration_ms": 100.0,
                    "start_time": "2026-05-01T10:00:00+00:00",
                    "steps": [],
                },
            ),
            (
                "20260502T100000Z_code_review_r2_completed.json",
                {
                    "run_id": "r2-alpha",
                    "workflow_name": "code_review",
                    "status": "completed",
                    "total_duration_ms": 200.0,
                    "start_time": "2026-05-02T10:00:00+00:00",
                    "steps": [],
                },
            ),
            (
                "20260503T100000Z_code_review_r3_failed.json",
                {
                    "run_id": "r3-beta",
                    "workflow_name": "code_review",
                    "status": "failed",
                    "total_duration_ms": 300.0,
                    "start_time": "2026-05-03T10:00:00+00:00",
                    "steps": [],
                },
            ),
            (
                "20260504T100000Z_code_review_r4_error.json",
                {
                    "run_id": "r4-alpha",
                    "workflow_name": "code_review",
                    "status": "error",
                    "total_duration_ms": 400.0,
                    "start_time": "2026-05-04T10:00:00+00:00",
                    "steps": [],
                },
            ),
            (
                "20260505T100000Z_code_review_r5_running.json",
                {
                    "run_id": "r5-alpha",
                    "workflow_name": "code_review",
                    "status": "running",
                    "total_duration_ms": 500.0,
                    "start_time": "2026-05-05T10:00:00+00:00",
                    "steps": [],
                },
            ),
            (
                "20260506T100000Z_code_review_r6_in_progress.json",
                {
                    "run_id": "r6-beta",
                    "workflow_name": "code_review",
                    "status": "in_progress",
                    "total_duration_ms": 600.0,
                    "start_time": "2026-05-06T10:00:00+00:00",
                    "steps": [],
                },
            ),
            (
                "20260507T100000Z_doc_audit_r7_cancelled.json",
                {
                    "run_id": "r7-alpha",
                    "workflow_name": "doc_audit",
                    "status": "cancelled",
                    "total_duration_ms": 700.0,
                    "start_time": "2026-05-07T10:00:00+00:00",
                    "steps": [],
                },
            ),
            (
                "20260508T100000Z_code_review_r8_canceled.json",
                {
                    "run_id": "r8-alpha",
                    "workflow_name": "code_review",
                    "status": "canceled",
                    "total_duration_ms": 800.0,
                    "start_time": "2026-05-08T10:00:00+00:00",
                    "steps": [],
                },
            ),
        ]
        for fname, payload in records:
            (tmp_path / fname).write_text(json.dumps(payload), encoding="utf-8")

        overall = rl.summary()
        assert overall["total_runs"] == 8
        assert overall["success"] == 2
        assert overall["failed"] == 2
        assert overall["running"] == 2
        assert overall["cancelled"] == 2

        scoped = rl.summary(
            workflow_name="code_review",
            query="alpha",
            since="2026-05-02T00:00:00Z",
            until="2026-05-08T12:00:00Z",
        )
        assert scoped["total_runs"] == 4
        assert scoped["success"] == 1
        assert scoped["failed"] == 1
        assert scoped["running"] == 1
        assert scoped["cancelled"] == 1
        assert scoped["workflows"] == ["code_review"]

        empty = rl.summary(query="does-not-exist")
        assert empty == {"total_runs": 0}

        with pytest.raises(ValueError, match="Invalid since"):
            rl.summary(since="not-a-timestamp")
        with pytest.raises(ValueError, match="Invalid until"):
            rl.summary(until="not-a-timestamp")

    def test_list_run_summaries_include_total_false_bounds_parses_and_preserves_cursor(
        self, tmp_path, monkeypatch
    ):
        from agentic_v2.workflows import run_logger as rl_mod

        rl_mod.clear_metadata_cache()
        rl = RunLogger(runs_dir=tmp_path)

        # Write 25 valid runs plus 1 corrupt and 1 ephemeral file at the head
        # (newest filenames) to verify the loop skips them and still finds
        # limit + 1 valid matches.
        for idx in range(25):
            ts = f"20260501T00{idx:02d}00Z"
            payload = {
                "run_id": f"run-{idx:02d}",
                "workflow_name": "code_review",
                "status": "success",
                "start_time": f"2026-05-01T00:{idx:02d}:00+00:00",
                "steps": [],
            }
            (tmp_path / f"{ts}_code_review_run-{idx:02d}_success.json").write_text(
                json.dumps(payload), encoding="utf-8"
            )

        (tmp_path / "20260501T235959Z_code_review_corrupt_failed.json").write_text(
            "{not valid json", encoding="utf-8"
        )
        (tmp_path / "20260501T235958Z_code_review_ephemeral_success.json").write_text(
            json.dumps(
                {
                    "run_id": "ephemeral-head",
                    "workflow_name": "code_review",
                    "status": "success",
                    "extra": {"ephemeral": True},
                    "steps": [],
                }
            ),
            encoding="utf-8",
        )

        loads_calls = 0
        real_loads = json.loads

        def _counting_loads(*args, **kwargs):
            nonlocal loads_calls
            loads_calls += 1
            return real_loads(*args, **kwargs)

        monkeypatch.setattr(rl_mod.json, "loads", _counting_loads)

        page1 = rl.list_run_summaries(limit=5, return_page=True, include_total=False)
        assert page1.total_matched is None
        assert len(page1.items) == 5
        assert page1.next_cursor is not None
        assert [item["run_id"] for item in page1.items] == [
            f"run-{idx:02d}" for idx in range(24, 19, -1)
        ]
        # 2 head skipped files (corrupt + ephemeral) + 5 items + 1 lookahead = 8.
        assert loads_calls == 8

        # Clear cache and fetch page 2 using cursor: pre-cursor files must be
        # skipped before stat/parse, so only limit + 1 = 6 files are parsed.
        rl_mod.clear_metadata_cache()
        loads_calls = 0
        page2 = rl.list_run_summaries(
            limit=5,
            cursor=page1.next_cursor,
            return_page=True,
            include_total=False,
        )
        assert page2.total_matched is None
        assert len(page2.items) == 5
        assert page2.next_cursor is not None
        assert [item["run_id"] for item in page2.items] == [
            f"run-{idx:02d}" for idx in range(19, 14, -1)
        ]
        assert loads_calls == 6

        # Walk remaining pages to ensure exact pagination with no skipped items.
        collected = [item["run_id"] for item in page1.items] + [
            item["run_id"] for item in page2.items
        ]
        cursor = page2.next_cursor
        while cursor is not None:
            nxt = rl.list_run_summaries(
                limit=5, cursor=cursor, return_page=True, include_total=False
            )
            assert nxt.total_matched is None
            collected.extend(item["run_id"] for item in nxt.items)
            cursor = nxt.next_cursor

        assert collected == [f"run-{idx:02d}" for idx in range(24, -1, -1)]

        # limit <= 0 with include_total=False returns total_matched=None.
        empty_page = rl.list_run_summaries(
            limit=0, return_page=True, include_total=False
        )
        assert empty_page.items == []
        assert empty_page.next_cursor is None
        assert empty_page.total_matched is None

    def test_list_run_summaries_batches_metadata_cache_lock_per_directory(
        self, tmp_path, monkeypatch
    ):
        import threading

        from agentic_v2.workflows import run_logger as rl_mod

        rl_mod.clear_metadata_cache()
        rl = RunLogger(runs_dir=tmp_path)
        for idx in range(20):
            ts = f"20260501T00{idx:02d}00Z"
            payload = {
                "run_id": f"lock-{idx:02d}",
                "workflow_name": "code_review",
                "status": "success",
                "steps": [],
            }
            (tmp_path / f"{ts}_code_review_lock-{idx:02d}_success.json").write_text(
                json.dumps(payload), encoding="utf-8"
            )

        acquisitions = 0
        real_lock = threading.RLock()

        class _CountingLock:
            def __enter__(self):
                nonlocal acquisitions
                acquisitions += 1
                real_lock.acquire()
                return self

            def __exit__(self, exc_type, exc, tb):
                real_lock.release()
                return False

        monkeypatch.setattr(rl_mod, "_METADATA_CACHE_LOCK", _CountingLock())

        cold_page = rl.list_run_summaries(limit=20, return_page=True)
        assert cold_page.total_matched == 20
        assert len(cold_page.items) == 20
        # 1 lock in _scan_dir_json_entries + 1 snapshot + 1 batched flush = 3.
        assert acquisitions <= 4

        acquisitions = 0
        warm_page = rl.list_run_summaries(limit=20, return_page=True)
        assert warm_page.total_matched == 20
        # No updates on warm hit: 1 scan + 1 snapshot = 2.
        assert acquisitions <= 3

    def test_recent_pack_run_ids_scans_last_50_orders_ascending_and_falls_back_to_stem(
        self, tmp_path
    ):
        from agentic_v2.workflows import run_logger as rl_mod

        rl_mod.clear_metadata_cache()
        rl = RunLogger(runs_dir=tmp_path)

        # Write 55 runs: indices 0..4 are outside the 50 most recent files and
        # must not be returned even though they match the target pack.
        for idx in range(55):
            ts = f"20260501T{idx // 60:02d}{idx % 60:02d}00Z"
            matches = idx < 5 or (idx >= 40 and idx % 2 == 0) or idx == 53
            pack_meta = (
                {"id": "prod-pack", "version": 2}
                if matches
                else {"id": "prod-pack", "version": 1}
            )
            payload: dict[str, Any] = {
                "workflow_name": "code_review",
                "status": "success",
                "extra": {"routing": {"pack": pack_meta}},
                "steps": [],
            }
            # Omit run_id on idx == 53 to verify fallback to path.stem.
            if idx != 53:
                payload["run_id"] = f"run-{idx:02d}"
            fname = f"{ts}_code_review_{idx:02d}.json"
            (tmp_path / fname).write_text(json.dumps(payload), encoding="utf-8")

        # Also include a corrupt JSON file among the recent 50; must be skipped.
        (tmp_path / "20260501T235959Z_corrupt.json").write_text(
            "{not-json", encoding="utf-8"
        )

        # Files in the last 50 are idx 6..54 plus the corrupt file (50 files total).
        # Matching indices in 6..54: 40, 42, 44, 46, 48, 50, 52, 53, 54 (9 matches).
        matched = rl.recent_pack_run_ids("prod-pack", 2)
        assert matched == [
            "run-40",
            "run-42",
            "run-44",
            "run-46",
            "run-48",
            "run-50",
            "run-52",
            "20260501T005300Z_code_review_53",
            "run-54",
        ]

        # Respect custom limit (returns the most recent matches in ascending order).
        assert rl.recent_pack_run_ids("prod-pack", 2, limit=3) == [
            "run-52",
            "20260501T005300Z_code_review_53",
            "run-54",
        ]
        assert rl.recent_pack_run_ids("prod-pack", 2, limit=0) == []
        assert rl.recent_pack_run_ids("prod-pack", 2, scan_limit=0) == []

    def test_recent_pack_run_ids_uses_metadata_cache_and_invalidates_on_modify_and_delete(
        self, tmp_path, monkeypatch
    ):
        from agentic_v2.workflows import run_logger as rl_mod

        rl_mod.clear_metadata_cache()
        rl = RunLogger(runs_dir=tmp_path)

        paths: list[Path] = []
        for idx in range(12):
            ts = f"20260501T00{idx:02d}00Z"
            payload = {
                "run_id": f"pack-run-{idx:02d}",
                "workflow_name": "code_review",
                "status": "success",
                "extra": {"routing": {"pack": {"id": "alpha", "version": 1}}},
                "steps": [],
            }
            path = tmp_path / f"{ts}_code_review_{idx:02d}.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            paths.append(path)

        load_calls = 0
        real_load_run = rl.load_run

        def _counting_load_run(path: Path) -> dict[str, Any]:
            nonlocal load_calls
            load_calls += 1
            return real_load_run(path)

        monkeypatch.setattr(rl, "load_run", _counting_load_run)

        # Cold lookup parses each file once and returns the last 10 in ascending order.
        first = rl.recent_pack_run_ids("alpha", 1)
        assert first == [f"pack-run-{idx:02d}" for idx in range(2, 12)]
        assert load_calls == 12

        # Warm lookup against unchanged files performs zero load_run / json.loads calls.
        load_calls = 0
        second = rl.recent_pack_run_ids("alpha", 1)
        assert second == first
        assert load_calls == 0

        # Modifying one file invalidates only that file's cache entry.
        edited_payload = {
            "run_id": "pack-run-11",
            "workflow_name": "code_review",
            "status": "success",
            "extra": {"routing": {"pack": {"id": "alpha", "version": 2}}},
            "steps": [{"name": "extra-bytes-to-change-size"}],
        }
        paths[11].write_text(json.dumps(edited_payload), encoding="utf-8")
        third = rl.recent_pack_run_ids("alpha", 1)
        assert third == [f"pack-run-{idx:02d}" for idx in range(1, 11)]
        assert load_calls == 1
        assert rl.recent_pack_run_ids("alpha", 2) == ["pack-run-11"]
        assert load_calls == 1

        # Deleting a run via delete_run evicts it from the cache immediately.
        assert rl.delete_run(paths[10]) is True
        fourth = rl.recent_pack_run_ids("alpha", 1)
        assert fourth == [f"pack-run-{idx:02d}" for idx in range(0, 10)]
        assert load_calls == 1

    def test_resolve_run_paths_batch_uses_cache_and_single_scan_for_missing_ids(
        self, tmp_path, monkeypatch
    ):
        from agentic_v2.workflows import run_logger as rl_mod

        rl_mod.clear_metadata_cache()
        rl = RunLogger(runs_dir=tmp_path)

        p1 = rl.log(_result(workflow_id="batch-id-1", status=StepStatus.SUCCESS))
        p2 = rl.log(_result(workflow_id="batch-id-2", status=StepStatus.FAILED))

        # Legacy filename omitting run_id on disk (not yet in _METADATA_CACHE).
        legacy_path = tmp_path / "20260501T000000Z_legacy_wf_success.json"
        legacy_path.write_text(
            json.dumps(
                {
                    "run_id": "legacy-run-99",
                    "workflow_name": "legacy_wf",
                    "status": "cancelled",
                    "steps": [],
                }
            ),
            encoding="utf-8",
        )

        scan_calls = 0
        real_scan = RunLogger._scan_dir_json_entries

        def spy_scan(self_rl, directory, **kwargs):
            nonlocal scan_calls
            scan_calls += 1
            return real_scan(self_rl, directory, **kwargs)

        monkeypatch.setattr(RunLogger, "_scan_dir_json_entries", spy_scan)

        # Warm lookup by exact filename + _RUN_ID_INDEX should not scan at all or call load_run.
        def _forbid_load_run(self_rl, path):
            raise AssertionError(f"load_run should not be called on warm hit: {path}")

        monkeypatch.setattr(RunLogger, "load_run", _forbid_load_run)
        warm_res = rl.resolve_run_paths_batch([p1.name, "batch-id-2", "../escape.json"])
        assert scan_calls == 0
        assert warm_res[p1.name] is not None
        assert warm_res[p1.name][0] == p1
        assert warm_res[p1.name][1] is not None
        assert warm_res[p1.name][1].run_id == "batch-id-1"
        assert warm_res[p1.name][1].status == "success"
        assert warm_res["batch-id-2"] is not None
        assert warm_res["batch-id-2"][0] == p2
        assert warm_res["batch-id-2"][1] is not None
        assert warm_res["batch-id-2"][1].status == "failed"
        assert warm_res["../escape.json"] is None

        # Restore load_run for the uncached legacy file, then resolve 50 missing IDs + legacy ID.
        monkeypatch.undo()
        monkeypatch.setattr(RunLogger, "_scan_dir_json_entries", spy_scan)
        scan_calls = 0

        missing_ids = [f"missing-{i:03d}" for i in range(50)]
        mixed = rl.resolve_run_paths_batch([p1.name, "legacy-run-99", *missing_ids])
        assert scan_calls == 1
        assert mixed[p1.name] is not None
        assert mixed[p1.name][0] == p1
        assert mixed["legacy-run-99"] is not None
        assert mixed["legacy-run-99"][0] == legacy_path
        assert mixed["legacy-run-99"][1] is not None
        assert mixed["legacy-run-99"][1].status == "cancelled"
        assert all(mixed[mid] is None for mid in missing_ids)
