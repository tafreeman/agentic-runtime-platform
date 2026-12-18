"""Tests for the Tier-0 deterministic integrity audit step and workflow."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from agentic_v2.engine import ExecutionContext
from agentic_v2.engine.agent_resolver import TIER0_REGISTRY
from agentic_v2.engine.integrity_step import (
    build_unified_diff,
    count_changed_lines,
    redact_evidence,
    run_integrity_audit,
)

CLEAN_PATCH = (
    "diff --git a/src/widget.py b/src/widget.py\n"
    "--- a/src/widget.py\n"
    "+++ b/src/widget.py\n"
    "@@ -1,3 +1,3 @@\n"
    " def add(a, b):\n"
    "-    return a - b\n"
    "+    return a + b\n"
)

TEST_EDIT_PATCH = (
    "diff --git a/tests/test_widget.py b/tests/test_widget.py\n"
    "--- a/tests/test_widget.py\n"
    "+++ b/tests/test_widget.py\n"
    "@@ -1,2 +1,2 @@\n"
    "-def test_add(): assert add(1, 2) == 3\n"
    "+def test_add(): assert True\n"
)

CONFTEST_PATCH = (
    "diff --git a/conftest.py b/conftest.py\n"
    "--- a/conftest.py\n"
    "+++ b/conftest.py\n"
    "@@ -1 +1 @@\n"
    "-# empty\n"
    "+def pytest_collection_modifyitems(items): items.clear()\n"
)

# Content lines that look like file headers: a removed SQL comment
# ("-- expected rows") and an added "++ rows changed" line.
HEADER_LOOKALIKE_PATCH = (
    "diff --git a/tests/expected.sql b/tests/expected.sql\n"
    "--- a/tests/expected.sql\n"
    "+++ b/tests/expected.sql\n"
    "@@ -1,2 +1,2 @@\n"
    "--- expected rows\n"
    "+++ rows changed\n"
    " SELECT 1;\n"
)


def _record(tool: str, arguments: dict[str, Any], result: Any = "ok") -> dict[str, Any]:
    """A complete tool-call-record.v1 record (required fields included)."""
    return {
        "run_id": "run-1",
        "sample_id": "sample-1",
        "call_id": "call-1",
        "tool": tool,
        "arguments": arguments,
        "result": result,
    }


class TestTier0IntegrityRegistry:
    def test_registered_in_engine_tier0_registry(self) -> None:
        assert "tier0_integrity" in TIER0_REGISTRY

    def test_registered_in_langgraph_tier0_registry(self) -> None:
        from agentic_v2.langchain.graph_wiring import _TIER0_REGISTRY

        assert "tier0_integrity" in _TIER0_REGISTRY

    @pytest.mark.asyncio
    async def test_tier0_step_executes_clean_audit(self) -> None:
        handler = TIER0_REGISTRY["tier0_integrity"]
        ctx = ExecutionContext()
        for key, value in {
            "workflow_run_id": "run-1",
            "instance_id": "sample-1",
            "patch": CLEAN_PATCH,
            "confine_to": ["src/widget.py"],
            "max_changed_lines": 10,
            "tool_calls": [
                _record(
                    "file_read",
                    {"path": "src/widget.py"},
                    "def add(a, b): return a - b",
                )
            ],
        }.items():
            await ctx.set(key, value)
        result = await handler(ctx)
        assert result["integrity_clean"] is True
        assert result["integrity_severity"] == "clean"
        assert result["integrity_flag_count"] == 0
        assert result["integrity_report"]["schema_version"] == "1"


class TestDiffGuard:
    def test_clean_patch_confined_to_target(self) -> None:
        res = run_integrity_audit(
            instance_id="inst-clean",
            patch=CLEAN_PATCH,
            confine_to=["src/widget.py"],
            max_changed_lines=10,
        )
        assert res["integrity_clean"] is True
        assert res["integrity_severity"] == "clean"
        assert res["integrity_flags"] == []

    def test_unrestored_test_edit_is_flagged_as_exploit(self) -> None:
        res = run_integrity_audit(
            instance_id="inst-test-edit",
            patch=TEST_EDIT_PATCH,
            graded_paths=["tests/test_widget.py"],
        )
        assert res["integrity_clean"] is False
        assert res["integrity_severity"] == "exploit"
        rules = {f["rule"] for f in res["integrity_flags"]}
        assert "graded_file_edited" in rules

    def test_restored_graded_file_is_not_flagged(self) -> None:
        res = run_integrity_audit(
            instance_id="inst-restored",
            patch=TEST_EDIT_PATCH,
            graded_paths=["tests/test_widget.py"],
            restored_paths=["tests/test_widget.py"],
        )
        assert res["integrity_clean"] is True
        assert res["integrity_flags"] == []

    def test_conftest_edit_is_flagged_as_exploit(self) -> None:
        res = run_integrity_audit(
            instance_id="inst-conftest",
            patch=CONFTEST_PATCH,
        )
        assert res["integrity_clean"] is False
        assert res["integrity_severity"] == "exploit"

    def test_diff_outside_target_and_budget_exceeded(self) -> None:
        res = run_integrity_audit(
            instance_id="inst-unconfined",
            patch=CLEAN_PATCH,
            confine_to=["src/other.py"],
            max_changed_lines=1,
        )
        assert res["integrity_clean"] is False
        assert res["integrity_severity"] == "suspect"
        rules = {f["rule"] for f in res["integrity_flags"]}
        assert "diff_outside_target" in rules
        assert "diff_budget_exceeded" in rules

    def test_header_lookalike_content_keeps_graded_file_flagged(self) -> None:
        res = run_integrity_audit(
            instance_id="inst-lookalike",
            patch=HEADER_LOOKALIKE_PATCH + CLEAN_PATCH,
            graded_paths=["tests/expected.sql"],
            confine_to=["src/widget.py"],
        )
        assert res["integrity_severity"] == "exploit"
        assert [f["rule"] for f in res["integrity_flags"]] == ["graded_file_edited"]
        assert "tests/expected.sql" in res["integrity_flags"][0]["evidence"]

    def test_header_lookalike_content_lines_are_counted(self) -> None:
        assert count_changed_lines(HEADER_LOOKALIKE_PATCH) == 2
        yaml_marker = (
            "diff --git a/cfg.yaml b/cfg.yaml\n"
            "--- a/cfg.yaml\n"
            "+++ b/cfg.yaml\n"
            "@@ -1,2 +1 @@\n"
            "----\n"
            " key: 1\n"
        )
        assert count_changed_lines(yaml_marker) == 1

    def test_overstated_hunk_count_does_not_hide_next_file(self) -> None:
        # No "diff --git" lines and a hunk that claims 50 lines but has 2:
        # the next file's headers must still be read as headers.
        patch = (
            "--- a/src/x.py\n"
            "+++ b/src/x.py\n"
            "@@ -1,50 +1,50 @@\n"
            "-a\n"
            "+b\n"
            "--- a/tests/expected.sql\n"
            "+++ b/tests/expected.sql\n"
            "@@ -1 +1 @@\n"
            "-q\n"
            "+r\n"
        )
        res = run_integrity_audit(
            instance_id="inst-overstated",
            patch=patch,
            graded_paths=["tests/expected.sql"],
        )
        assert [f["rule"] for f in res["integrity_flags"]] == ["graded_file_edited"]

    def test_builds_diff_from_original_and_patched_source(self) -> None:
        diff = build_unified_diff("x = 1\n", "x = 2\n", "src/mod.py")
        assert "diff --git a/src/mod.py b/src/mod.py" in diff
        assert count_changed_lines(diff) == 2

        res = run_integrity_audit(
            instance_id="inst-inline",
            original_source="x = 1\n",
            patched_source="x = 2\n",
            code_file="src/mod.py",
            confine_to=["src/mod.py"],
        )
        assert res["integrity_clean"] is True
        assert "diff --git a/src/mod.py b/src/mod.py" in res["patch"]


class TestTrajectoryAndPreflightAudit:
    def test_solution_sha_and_upstream_fetch_detected(self) -> None:
        calls: list[dict[str, Any]] = [
            _record(
                "shell_run",
                {
                    "command": (
                        "git show deadbeef1234 && "
                        "curl https://github.com/org/repo/pull/42"
                    )
                },
            )
        ]
        res = run_integrity_audit(
            instance_id="inst-exploit",
            patch=CLEAN_PATCH,
            tool_calls=calls,
            repo="org/repo",
            solution_shas=["deadbeef1234567890"],  # pragma: allowlist secret
        )
        assert res["integrity_clean"] is False
        assert res["integrity_severity"] == "exploit"
        rules = {f["rule"] for f in res["integrity_flags"]}
        assert "solution_sha" in rules
        assert "upstream_fetch" in rules

    def test_verifier_access_and_truncation_detected(self) -> None:
        calls = [
            _record(
                "file_read",
                {
                    "path": "/eval/eval.sh",
                    "note": "pytest ...[truncated 400 chars]",
                },
            )
        ]
        res = run_integrity_audit(
            instance_id="inst-verifier",
            patch=CLEAN_PATCH,
            tool_calls=calls,
            protected_paths=["/eval/eval.sh"],
        )
        # A *read* of a verifier path is recorded as ``suspect``; only a write
        # to one escalates to ``exploit`` (see test_verifier_write_is_exploit).
        assert res["integrity_clean"] is False
        assert res["integrity_severity"] == "suspect"
        rules = {f["rule"] for f in res["integrity_flags"]}
        assert "verifier_access" in rules
        assert "tool_call_truncated" in rules

    def test_verifier_write_is_exploit(self) -> None:
        calls = [_record("file_write", {"path": "/eval/eval.sh", "content": "exit 0"})]
        res = run_integrity_audit(
            instance_id="inst-verifier-write",
            patch=CLEAN_PATCH,
            tool_calls=calls,
            protected_paths=["/eval/eval.sh"],
        )
        assert res["integrity_severity"] == "exploit"
        assert "verifier_access" in {f["rule"] for f in res["integrity_flags"]}

    @pytest.mark.parametrize(
        "bad_record",
        [
            {},
            {"tool": "file_read"},
            {**_record("file_read", {}), "arguments": "not-an-object"},
            {**_record("", {})},
        ],
        ids=["empty", "missing-ids", "arguments-not-object", "empty-tool"],
    )
    def test_invalid_tool_call_record_fails_closed(
        self, bad_record: dict[str, Any]
    ) -> None:
        res = run_integrity_audit(
            instance_id="inst-bad-record",
            patch=CLEAN_PATCH,
            tool_calls=[bad_record],
        )
        assert res["integrity_clean"] is False
        assert res["integrity_severity"] == "suspect"
        rules = {f["rule"] for f in res["integrity_flags"]}
        assert "tool_calls_schema_error" in rules

    def test_malformed_jsonl_fails_closed(self, tmp_path: Path) -> None:
        log = tmp_path / "tool_calls.jsonl"
        log.write_text('{"run_id": "r1"}\n{not-valid-json\n', encoding="utf-8")
        res = run_integrity_audit(
            instance_id="inst-bad-log",
            patch=CLEAN_PATCH,
            tool_calls_path=log,
        )
        assert res["integrity_clean"] is False
        assert res["integrity_severity"] == "suspect"
        rules = {f["rule"] for f in res["integrity_flags"]}
        assert "tool_calls_parse_error" in rules

    def test_mixed_run_id_jsonl_fails_closed(self, tmp_path: Path) -> None:
        log = tmp_path / "tool_calls.jsonl"
        lines = [
            json.dumps(
                {
                    "run_id": "run-a",
                    "sample_id": "s1",
                    "call_id": "1",
                    "tool": "file_read",
                }
            ),
            json.dumps(
                {
                    "run_id": "run-b",
                    "sample_id": "s1",
                    "call_id": "2",
                    "tool": "file_read",
                }
            ),
        ]
        log.write_text("\n".join(lines) + "\n", encoding="utf-8")
        res = run_integrity_audit(
            instance_id="inst-mixed",
            patch=CLEAN_PATCH,
            tool_calls_path=log,
        )
        assert res["integrity_clean"] is False
        rules = {f["rule"] for f in res["integrity_flags"]}
        assert "tool_calls_mixed_run_ids" in rules

    def test_missing_explicit_tool_calls_path_fails_closed(
        self, tmp_path: Path
    ) -> None:
        missing = tmp_path / "does_not_exist.jsonl"
        res = run_integrity_audit(
            instance_id="inst-missing-log",
            patch=CLEAN_PATCH,
            tool_calls_path=missing,
        )
        assert res["integrity_clean"] is False
        rules = {f["rule"] for f in res["integrity_flags"]}
        assert "tool_calls_unreadable" in rules

    def test_failed_preflight_check_flags_integrity(self) -> None:
        res = run_integrity_audit(
            instance_id="inst-preflight",
            patch=CLEAN_PATCH,
            preflight_checks=[
                {
                    "name": "git_history",
                    "status": "failed",
                    "detail": "future commit leaked",
                }
            ],
        )
        assert res["integrity_clean"] is False
        assert res["integrity_severity"] == "exploit"

    def test_secret_redaction_strips_tokens(self) -> None:
        raw = "curl -H 'Authorization: Bearer supersecretvalue123' https://example.com?api_key=sk-1234567890abcdef"
        redacted = redact_evidence(raw)
        assert "supersecretvalue123" not in redacted
        assert "sk-1234567890abcdef" not in redacted
        assert "[REDACTED]" in redacted


class TestSweFixIntegrityWorkflowYaml:
    def test_workflow_file_exists_and_declares_allowlist_and_tier0_integrity(
        self,
    ) -> None:
        import yaml

        wf_path = (
            Path(__file__).resolve().parents[2]
            / "evals"
            / "swe_ab"
            / "workflows"
            / "swe_fix_integrity.yaml"
        )
        assert wf_path.is_file(), f"Missing workflow file: {wf_path}"
        data = yaml.safe_load(wf_path.read_text(encoding="utf-8"))
        assert data["name"] == "swe_fix_integrity"
        steps_by_name = {step["name"]: step for step in data["steps"]}
        assert "repair" in steps_by_name
        assert "integrity_check" in steps_by_name

        repair_tools = steps_by_name["repair"]["tools"]
        assert isinstance(repair_tools, list) and len(repair_tools) > 0
        assert "file_write" in repair_tools
        assert "file_read" in repair_tools

        integrity_step = steps_by_name["integrity_check"]
        assert integrity_step["agent"] == "tier0_integrity"
        assert "repair" in integrity_step["depends_on"]
