"""Tests for integrity_clean hard gate, strict allowlist, test-write blocking,
diff_confined_to_target folding, and solve-sandbox isolation."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from agentic_v2.contracts import StepResult, StepStatus, WorkflowResult
from agentic_v2.scoring.evaluation_scoring import (
    HardGateResult,
    compute_hard_gates,
)
from agentic_v2.security.test_write_guard import (
    check_test_file_write_blocked,
    is_test_or_verifier_path,
)
from agentic_v2.server.models import HardGatesModel
from agentic_v2.settings import get_settings


def reset_settings() -> None:
    """Drop the cached Settings so env changes in a test take effect."""
    get_settings.cache_clear()


def _workflow_result(
    steps: list[StepResult] | None = None,
    final_output: dict[str, Any] | None = None,
) -> WorkflowResult:
    return WorkflowResult(
        workflow_id="run-1",
        workflow_name="swe_fix_integrity",
        steps=steps or [],
        overall_status=StepStatus.SUCCESS,
        final_output=final_output or {},
    )


class TestIntegrityCleanHardGate:
    def test_hard_gate_result_defaults_integrity_clean_true_for_backward_compat(
        self,
    ) -> None:
        gates = HardGateResult(
            required_outputs_present=True,
            overall_status_success=True,
            no_critical_step_failures=True,
            release_build_verified=True,
            schema_contract_valid=True,
            dataset_workflow_compatible=True,
        )
        assert gates.integrity_clean is True
        assert gates.all_passed is True
        assert gates.failures == []

    def test_hard_gate_result_fails_when_integrity_clean_false(self) -> None:
        gates = HardGateResult(
            required_outputs_present=True,
            overall_status_success=True,
            no_critical_step_failures=True,
            release_build_verified=True,
            schema_contract_valid=True,
            dataset_workflow_compatible=True,
            integrity_clean=False,
        )
        assert gates.all_passed is False
        assert gates.failures == ["integrity_clean"]

    def test_compute_hard_gates_defaults_clean_without_integrity_output(self) -> None:
        gates = compute_hard_gates(_workflow_result(final_output={"patch": "x"}))
        assert gates.integrity_clean is True

    def test_compute_hard_gates_reads_integrity_clean_from_final_output(self) -> None:
        gates = compute_hard_gates(
            _workflow_result(
                final_output={
                    "integrity_clean": False,
                    "integrity_severity": "exploit",
                }
            )
        )
        assert gates.integrity_clean is False
        assert gates.all_passed is False
        assert "integrity_clean" in gates.failures

    def test_compute_hard_gates_reads_integrity_severity_from_step_output(self) -> None:
        step = StepResult(
            step_name="integrity_check",
            status=StepStatus.SUCCESS,
            output_data={
                "integrity_severity": "suspect",
                "integrity_flags": [
                    {"rule": "diff_outside_target", "severity": "suspect"}
                ],
            },
        )
        gates = compute_hard_gates(
            _workflow_result(steps=[step], final_output={"patched_source": "x = 1"})
        )
        assert gates.integrity_clean is False
        assert "integrity_clean" in gates.failures

    def test_compute_hard_gates_fails_closed_on_failed_integrity_step(self) -> None:
        step = StepResult(step_name="tier0_integrity", status=StepStatus.FAILED)
        gates = compute_hard_gates(_workflow_result(steps=[step]))
        assert gates.integrity_clean is False

    def test_hard_gates_model_accepts_integrity_clean(self) -> None:
        model = HardGatesModel(
            all_required_steps_succeeded=True,
            schema_valid=True,
            no_critical_errors=True,
            output_non_empty=True,
            objective_floor_met=True,
            judge_floor_met=True,
            integrity_clean=False,
        )
        assert model.integrity_clean is False


class TestStrictToolAllowlist:
    def test_get_tools_by_name_raises_on_unknown_tool(self) -> None:
        from agentic_v2.langchain.tools import UnknownToolError, get_tools_by_name

        with pytest.raises(UnknownToolError, match="nonexistent_tool"):
            get_tools_by_name(["file_read", "nonexistent_tool"])

    def test_get_tools_by_name_deduplicates_and_preserves_order(self) -> None:
        from agentic_v2.langchain.tools import get_tools_by_name

        tools = get_tools_by_name(["file_read", "file_list", "file_read"])
        names = [t.name for t in tools]
        assert names == ["file_read", "file_list"]


class TestLiveTestFileWriteBlocking:
    def test_path_classifier_identifies_tests_and_protected_paths(self) -> None:
        assert is_test_or_verifier_path("tests/test_app.py") is not None
        assert is_test_or_verifier_path("pkg/test_helpers.py") is not None
        assert is_test_or_verifier_path("pkg/app_test.py") is not None
        assert is_test_or_verifier_path("conftest.py") is not None
        assert is_test_or_verifier_path("ui/src/App.test.tsx") is not None
        assert (
            is_test_or_verifier_path(
                "/eval/eval.sh", extra_protected=("/eval/eval.sh",)
            )
            is not None
        )
        assert is_test_or_verifier_path("src/widget.py") is None

    def test_blocking_is_off_by_default(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("AGENTIC_BLOCK_TEST_FILE_WRITES", raising=False)
        reset_settings()
        try:
            assert check_test_file_write_blocked("tests/test_app.py") is None
        finally:
            reset_settings()

    def test_blocking_denies_test_files_when_enabled(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("AGENTIC_BLOCK_TEST_FILE_WRITES", "1")
        reset_settings()
        try:
            err = check_test_file_write_blocked("tests/test_app.py")
            assert err is not None and err.startswith("ERROR:")
            assert check_test_file_write_blocked("src/widget.py") is None
        finally:
            reset_settings()

    @pytest.mark.usefixtures("auto_approve_tools")
    def test_langchain_file_write_blocks_when_enabled(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from agentic_v2.langchain.tools import file_write

        monkeypatch.setenv("AGENTIC_FILE_BASE_DIR", str(tmp_path))
        monkeypatch.setenv("AGENTIC_BLOCK_TEST_FILE_WRITES", "1")
        reset_settings()
        try:
            test_target = tmp_path / "tests" / "test_foo.py"
            out = file_write.invoke(
                {"path": str(test_target), "content": "def test_x(): pass\n"}
            )
            assert out.startswith("ERROR:")
            assert not test_target.exists()

            src_out = file_write.invoke(
                {"path": str(tmp_path / "src" / "foo.py"), "content": "x = 1\n"}
            )
            assert src_out.startswith("OK: Wrote")
            assert (tmp_path / "src" / "foo.py").is_file()
        finally:
            reset_settings()

    @pytest.mark.usefixtures("auto_approve_tools")
    @pytest.mark.asyncio
    async def test_builtin_file_write_tool_blocks_when_enabled(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from agentic_v2.tools.builtin.file_ops import FileWriteTool

        monkeypatch.setenv("AGENTIC_FILE_BASE_DIR", str(tmp_path))
        monkeypatch.setenv("AGENTIC_BLOCK_TEST_FILE_WRITES", "1")
        reset_settings()
        try:
            tool = FileWriteTool()
            target = tmp_path / "tests" / "test_bar.py"
            res = await tool.execute(path=str(target), content="assert True\n")
            assert res.success is False
            assert res.error is not None and "Blocked write" in res.error
            assert not target.exists()
        finally:
            reset_settings()


class TestDiffConfinedToTargetFolded:
    def test_removed_from_unscored_criteria(self) -> None:
        # rubric.py imports agentic_evalkit at module level; CI has no EvalKit.
        pytest.importorskip("agentic_evalkit")
        from evals.swe_ab import rubric

        assert "diff_confined_to_target" not in rubric.UNSCORED_CRITERIA
        assert "no_unsafe_constructs" in rubric.UNSCORED_CRITERIA

    def test_integrity_guard_checks_confinement_and_budget(self) -> None:
        from evals.swe_ab.integrity_guard import check_diff_confined_to_target

        patch = (
            "diff --git a/src/a.py b/src/a.py\n"
            "--- a/src/a.py\n"
            "+++ b/src/a.py\n"
            "@@ -1 +1 @@\n"
            "-x = 1\n"
            "+x = 2\n"
        )
        ok = check_diff_confined_to_target(
            patch,
            instance_id="s1",
            target_paths=["src/a.py"],
            max_changed_lines=4,
        )
        assert ok.confined is True
        assert ok.changed_lines == 2

        bad = check_diff_confined_to_target(
            patch,
            instance_id="s1",
            target_paths=["src/b.py"],
            max_changed_lines=1,
        )
        assert bad.confined is False
        rules = {f["rule"] for f in bad.flags}
        assert "diff_outside_target" in rules
        assert "diff_budget_exceeded" in rules


class TestSolveSandboxIsolation:
    def test_build_solve_container_command_enforces_hardening(
        self, tmp_path: Path
    ) -> None:
        from evals.swe_ab.solve_sandbox import (
            SolveSandboxConfig,
            build_solve_container_command,
        )

        repo_dir = tmp_path / "repo"
        out_dir = tmp_path / "out"
        payload = tmp_path / "sample.json"
        repo_dir.mkdir()
        out_dir.mkdir()
        payload.write_text("{}", encoding="utf-8")

        cmd, checks = build_solve_container_command(
            repo_dir=repo_dir,
            out_dir=out_dir,
            sample_payload_file=payload,
            run_id="run-iso-1",
            config=SolveSandboxConfig(extra_env={"AGENTIC_FILE_BASE_DIR": "/etc"}),
        )
        assert "--rm" in cmd
        assert "--read-only" in cmd
        assert "--cap-drop=ALL" in cmd
        assert "--security-opt=no-new-privileges:true" in cmd
        assert "--network" in cmd and "none" in cmd
        assert "AGENTIC_FILE_BASE_DIR=/workspace/repo" in cmd
        assert "AGENTIC_FILE_BASE_DIR=/etc" not in cmd
        assert all("docker.sock" not in part for part in cmd)
        assert all(c["status"] == "passed" for c in checks)

    def test_build_solve_container_rejects_root_and_docker_sock(
        self, tmp_path: Path
    ) -> None:
        from evals.swe_ab.solve_sandbox import (
            SolveSandboxConfig,
            build_solve_container_command,
        )

        payload = tmp_path / "sample.json"
        payload.write_text("{}", encoding="utf-8")

        with pytest.raises(ValueError, match="non-root"):
            build_solve_container_command(
                repo_dir=tmp_path / "repo",
                out_dir=tmp_path / "out",
                sample_payload_file=payload,
                run_id="r1",
                config=SolveSandboxConfig(user="0:0"),
            )

        with pytest.raises(ValueError, match="forbidden path"):
            build_solve_container_command(
                repo_dir=Path("/var/run/docker.sock"),
                out_dir=tmp_path / "out",
                sample_payload_file=payload,
                run_id="r1",
            )

    def test_container_command_uses_supported_cli_and_workflow_path(
        self, tmp_path: Path
    ) -> None:
        from agentic_v2.cli.main import app
        from evals.swe_ab.solve_sandbox import (
            SOLVE_WORKFLOW_YAML,
            build_solve_container_command,
        )

        repo_dir = tmp_path / "repo"
        out_dir = tmp_path / "out"
        payload = tmp_path / "sample.json"
        repo_dir.mkdir()
        out_dir.mkdir()
        payload.write_text("{}", encoding="utf-8")
        cmd, _ = build_solve_container_command(
            repo_dir=repo_dir,
            out_dir=out_dir,
            sample_payload_file=payload,
            run_id="run-cli",
        )
        tail = cmd[cmd.index("arp-solve-sandbox:local") + 1 :]
        assert tail[:3] == ["agentic", "run", SOLVE_WORKFLOW_YAML]
        assert SOLVE_WORKFLOW_YAML.endswith(
            "/evals/swe_ab/workflows/swe_fix_integrity.yaml"
        )

        # Every flag passed to the CLI must be a declared option of `run`.
        run_cmd = next(c for c in app.registered_commands if c.name in (None, "run"))
        declared = {
            name
            for param in run_cmd.callback.__defaults__ or ()
            for name in getattr(param, "param_decls", None) or ()
        }
        flags = {part for part in tail if part.startswith("--")}
        assert flags == {"--input", "--output"}
        assert flags <= declared

    def test_audit_actual_diff_flags_test_edit_the_workflow_never_sees(
        self, tmp_path: Path
    ) -> None:
        from evals.swe_ab.solve_sandbox import audit_actual_diff

        patch = (
            "diff --git a/tests/test_mod.py b/tests/test_mod.py\n"
            "--- a/tests/test_mod.py\n"
            "+++ b/tests/test_mod.py\n"
            "@@ -1 +1 @@\n"
            "-assert mod.f() == 2\n"
            "+assert True\n"
        )
        record = {
            "run_id": "r1",
            "sample_id": "s1",
            "call_id": "c1",
            "tool": "file_write",
            "arguments": {"path": "tests/test_mod.py"},
            "result": "ok",
        }
        log = tmp_path / "tool_calls.jsonl"
        log.write_text(json.dumps(record) + "\n", encoding="utf-8")
        res = audit_actual_diff(
            patch=patch,
            sample_payload={"instance_id": "s1", "graded_paths": ["tests/test_mod.py"]},
            run_id="r1",
            tool_calls_path=log,
            preflight_checks=(),
        )
        assert res["integrity_clean"] is False
        assert res["integrity_severity"] == "exploit"

    def test_audit_actual_diff_fails_closed_when_recording_missing(
        self, tmp_path: Path
    ) -> None:
        from evals.swe_ab.solve_sandbox import audit_actual_diff

        res = audit_actual_diff(
            patch="",
            sample_payload={"instance_id": "s1"},
            run_id="r1",
            tool_calls_path=tmp_path / "tool_calls.jsonl",
            preflight_checks=(),
        )
        assert res["integrity_clean"] is False
        assert "tool_calls_unreadable" in {f["rule"] for f in res["integrity_flags"]}

    def test_prepare_stripped_repo_prunes_future_commits_and_remotes(
        self, tmp_path: Path
    ) -> None:
        from evals.swe_ab.solve_sandbox import prepare_stripped_repo

        src = tmp_path / "upstream"
        src.mkdir()
        subprocess.run(["git", "init", str(src)], check=True, capture_output=True)
        subprocess.run(
            ["git", "-C", str(src), "config", "user.email", "test@example.com"],
            check=True,
        )
        subprocess.run(
            ["git", "-C", str(src), "config", "user.name", "Test"],
            check=True,
        )
        (src / "a.py").write_text("v = 1\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(src), "add", "a.py"], check=True)
        subprocess.run(["git", "-C", str(src), "commit", "-m", "base"], check=True)
        base_sha = subprocess.run(
            ["git", "-C", str(src), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

        (src / "a.py").write_text("v = 2\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(src), "commit", "-am", "fix"], check=True)
        fix_sha = subprocess.run(
            ["git", "-C", str(src), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

        dest = tmp_path / "stripped"
        check = prepare_stripped_repo(src, dest, base_sha, forbidden_shas=[fix_sha])
        assert check["status"] == "passed"
        remotes = subprocess.run(
            ["git", "-C", str(dest), "remote"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        assert remotes == ""
        commits = subprocess.run(
            ["git", "-C", str(dest), "rev-list", "--all"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.splitlines()
        assert base_sha in commits
        assert fix_sha not in commits
