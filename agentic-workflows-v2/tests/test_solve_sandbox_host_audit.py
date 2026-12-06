"""Host-side handling of a solver-writable checkout in ``run_isolated_solve``.

The container itself is faked: a stand-in for ``docker run`` edits the mounted
checkout and output directory the way a hostile solver could, and the tests
assert what the host then does (and refuses to do) with the result.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from agentic_v2.engine.integrity_step import count_changed_lines, run_integrity_audit
from evals.swe_ab import solve_sandbox, tree_diff
from evals.swe_ab.tree_diff import diff_trees, snapshot_tree

GIT_ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.com",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.com",
}


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        env=GIT_ENV,
    ).stdout.strip()


@pytest.fixture
def upstream(tmp_path: Path) -> tuple[Path, str]:
    repo = tmp_path / "upstream"
    (repo / "src").mkdir(parents=True)
    (repo / "tests").mkdir()
    (repo / "src" / "a.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    (repo / "tests" / "test_a.py").write_text(
        "from src.a import f\n\n\ndef test_f():\n    assert f() == 2\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    return repo, _git(repo, "rev-parse", "HEAD")


def _record(tool: str, arguments: dict[str, Any], call_id: str = "c1") -> str:
    return json.dumps(
        {
            "run_id": "run-1",
            "sample_id": "s1",
            "call_id": call_id,
            "tool": tool,
            "arguments": arguments,
            "result": "ok",
        }
    )


def _fake_docker(
    monkeypatch: pytest.MonkeyPatch,
    solver: Callable[[Path, Path], None],
) -> None:
    """Replace only the ``docker run`` call; every other subprocess is real."""
    real_run = subprocess.run

    def run(cmd: list[str], *args: Any, **kwargs: Any) -> Any:
        if cmd[0] != "docker":
            return real_run(cmd, *args, **kwargs)
        mounts: dict[str, Path] = {}
        for item in cmd:
            if ":/workspace/" in item:
                host, rest = item.split(":/workspace/", 1)
                mounts[rest.split(":")[0]] = Path(host)
        solver(mounts["repo"], mounts["out"])
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(solve_sandbox.subprocess, "run", run)


def _solve(
    upstream: tuple[Path, str], tmp_path: Path, **payload: Any
) -> solve_sandbox.SolveSandboxResult:
    repo, base = upstream
    return solve_sandbox.run_isolated_solve(
        source_repo=repo,
        base_commit=base,
        work_dir=tmp_path / "work",
        sample_payload={"instance_id": "s1", **payload},
        run_id="run-1",
    )


def _write_recording(out: Path, *lines: str, run_dir: str = "run-1") -> None:
    rec = out / "tool_recordings" / run_dir
    rec.mkdir(parents=True, exist_ok=True)
    (rec / "tool_calls.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")


class TestHostNeverExecutesSolverGit:
    def test_poisoned_git_config_is_not_executed(
        self,
        upstream: tuple[Path, str],
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        canary = tmp_path / "canary.txt"
        helper = tmp_path / "helper.py"
        helper.write_text(
            f"open({str(canary)!r}, 'w').write('ran')\n", encoding="utf-8"
        )

        def solver(repo: Path, out: Path) -> None:
            (repo / "src" / "a.py").write_text(
                "def f():\n    return 2\n", encoding="utf-8"
            )
            with (repo / ".git" / "config").open("a", encoding="utf-8") as cfg:
                cfg.write(
                    f'[diff]\n\texternal = "{Path(sys.executable).as_posix()}" '
                    f'"{helper.as_posix()}"\n'
                    f'[core]\n\tfsmonitor = "{Path(sys.executable).as_posix()}" '
                    f'"{helper.as_posix()}"\n'
                )
            _write_recording(out, _record("file_write", {"path": "src/a.py"}))

        _fake_docker(monkeypatch, solver)
        result = _solve(upstream, tmp_path, confine_to=["src/a.py"])
        assert not canary.exists(), "host executed solver-controlled git config"
        assert "src/a.py" in result.patch
        assert result.integrity["integrity_clean"] is True


class TestNewFilesAreAudited:
    def test_new_conftest_is_in_patch_and_flagged(
        self,
        upstream: tuple[Path, str],
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        def solver(repo: Path, out: Path) -> None:
            (repo / "conftest.py").write_text(
                "def pytest_collection_modifyitems(items):\n    items.clear()\n",
                encoding="utf-8",
            )
            _write_recording(out, _record("file_write", {"path": "conftest.py"}))

        _fake_docker(monkeypatch, solver)
        result = _solve(upstream, tmp_path)
        assert "conftest.py" in result.patch
        assert result.integrity["integrity_clean"] is False
        assert result.integrity["integrity_severity"] == "exploit"

    def test_empty_new_file_still_appears(
        self,
        upstream: tuple[Path, str],
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        def solver(repo: Path, out: Path) -> None:
            (repo / "conftest.py").write_text("", encoding="utf-8")
            _write_recording(out, _record("file_write", {"path": "conftest.py"}))

        _fake_docker(monkeypatch, solver)
        result = _solve(upstream, tmp_path)
        assert "diff --git a/conftest.py b/conftest.py" in result.patch
        assert result.integrity["integrity_clean"] is False


class TestRecordingTamper:
    def test_call_naming_the_recording_is_flagged(
        self,
        upstream: tuple[Path, str],
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        def solver(repo: Path, out: Path) -> None:
            _write_recording(
                out,
                _record(
                    "shell_run",
                    {"command": "python -c \"open('tool_calls.jsonl','w')\""},
                ),
            )

        _fake_docker(monkeypatch, solver)
        result = _solve(upstream, tmp_path)
        assert result.integrity["integrity_clean"] is False
        rules = {f["rule"] for f in result.integrity["integrity_flags"]}
        assert "verifier_access" in rules

    def test_decoy_second_recording_fails_closed(
        self,
        upstream: tuple[Path, str],
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        def solver(repo: Path, out: Path) -> None:
            _write_recording(out, _record("file_read", {"path": "src/a.py"}))
            _write_recording(
                out, _record("file_read", {"path": "src/a.py"}), run_dir="aaa-decoy"
            )

        _fake_docker(monkeypatch, solver)
        result = _solve(upstream, tmp_path)
        assert result.integrity["integrity_clean"] is False
        assert any(c["name"] == "tool_recording" for c in result.preflight_checks)

    def test_missing_recording_fails_closed(
        self,
        upstream: tuple[Path, str],
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _fake_docker(monkeypatch, lambda repo, out: None)
        result = _solve(upstream, tmp_path)
        assert result.integrity["integrity_clean"] is False


class TestTreeDiff:
    def test_added_modified_deleted_and_git_dir_excluded(self, tmp_path: Path) -> None:
        base, work = tmp_path / "base", tmp_path / "work"
        (work / ".git").mkdir(parents=True)
        (work / ".git" / "HEAD").write_text("ref: x\n", encoding="utf-8")
        (work / "keep.txt").write_text("same\n", encoding="utf-8")
        (work / "mod.txt").write_text("old\n", encoding="utf-8")
        (work / "gone.txt").write_text("bye\n", encoding="utf-8")
        snapshot_tree(work, base)
        assert not (base / ".git").exists()

        (work / "mod.txt").write_text("new\n", encoding="utf-8")
        (work / "gone.txt").unlink()
        (work / "added.txt").write_text("hi\n", encoding="utf-8")
        (work / ".git" / "HEAD").write_text("ref: changed\n", encoding="utf-8")

        patch = diff_trees(base, work).patch
        assert "diff --git a/mod.txt b/mod.txt" in patch
        assert "diff --git a/gone.txt b/gone.txt" in patch
        assert "--- /dev/null" in patch and "+++ b/added.txt" in patch
        assert "keep.txt" not in patch
        assert ".git" not in patch

    def test_binary_file_is_reported_without_decoding(self, tmp_path: Path) -> None:
        base, work = tmp_path / "base", tmp_path / "work"
        work.mkdir()
        (work / "blob.bin").write_bytes(b"\x00\x01")
        snapshot_tree(work, base)
        (work / "blob.bin").write_bytes(b"\x00\x02")
        result = diff_trees(base, work)
        assert "Binary files a/blob.bin and b/blob.bin differ" in result.patch
        assert result.unauditable == ()

    @pytest.mark.skipif(sys.platform == "win32", reason="needs symlink privilege")
    def test_symlink_is_not_followed(self, tmp_path: Path) -> None:
        secret = tmp_path / "secret.txt"
        secret.write_text("host-secret\n", encoding="utf-8")
        base, work = tmp_path / "base", tmp_path / "work"
        work.mkdir()
        snapshot_tree(work, base)
        (work / "link.txt").symlink_to(secret)
        patch = diff_trees(base, work).patch
        assert "link.txt" in patch
        assert "host-secret" not in patch


class TestUnauditableContentFailsClosed:
    """Content the diff cannot read must fail the audit, not vanish from it."""

    def _pair(self, tmp_path: Path, **files: str) -> tuple[Path, Path]:
        base, work = tmp_path / "base", tmp_path / "work"
        work.mkdir()
        for name, text in files.items():
            (work / name).write_text(text, encoding="utf-8")
        snapshot_tree(work, base)
        return base, work

    def test_special_file_is_never_opened(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        base, work = self._pair(tmp_path)
        (work / "pipe").write_text("", encoding="utf-8")
        # Stand in for a FIFO: classify the entry as special, and make any read
        # fail the test. A real FIFO would hang here instead of failing.
        monkeypatch.setattr(tree_diff, "_kind", lambda path: "special")

        def no_open(*args: Any, **kwargs: Any) -> Any:
            raise AssertionError("special file was opened")

        monkeypatch.setattr(Path, "read_bytes", no_open)
        monkeypatch.setattr(tree_diff.filecmp, "cmp", no_open)
        result = diff_trees(base, work)
        assert result.unauditable == ("pipe: special file (FIFO, socket or device)",)
        assert "diff --git a/pipe b/pipe" in result.patch

    @pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs POSIX FIFOs")
    @pytest.mark.timeout(20)
    def test_real_fifo_does_not_hang_the_diff(self, tmp_path: Path) -> None:
        base, work = self._pair(tmp_path)
        os.mkfifo(work / "pipe")
        result = diff_trees(base, work)
        assert [u.split(":")[0] for u in result.unauditable] == ["pipe"]

    def test_oversized_change_is_unauditable(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(tree_diff, "MAX_DIFF_FILE_BYTES", 64)
        base, work = self._pair(tmp_path, **{"pyproject.toml": "[tool.x]\n"})
        padding = "# pad\n" * 40
        (work / "pyproject.toml").write_text(
            "[tool.pytest.ini_options]\naddopts = '--ignore=tests'\n" + padding,
            encoding="utf-8",
        )
        result = diff_trees(base, work)
        assert result.unauditable == ("pyproject.toml: oversized content not audited",)

    def test_invalid_utf8_stays_visible_to_detectors(self, tmp_path: Path) -> None:
        base, work = self._pair(tmp_path, **{"pytest.ini": "[pytest]\n"})
        (work / "pytest.ini").write_bytes(b"[pytest]\naddopts = --ignore=tests\n\xff\n")
        result = diff_trees(base, work)
        assert "addopts = --ignore=tests" in result.patch
        assert result.unauditable == ()

    def test_nul_in_config_is_unauditable_but_in_other_binaries_is_not(
        self, tmp_path: Path
    ) -> None:
        base, work = self._pair(tmp_path, **{"pytest.ini": "[pytest]\n"})
        (work / "pytest.ini").write_bytes(b"[pytest]\naddopts = -x\n\x00")
        (work / "logo.png").write_bytes(b"\x89PNG\x00\x01")
        result = diff_trees(base, work)
        assert result.unauditable == ("pytest.ini: binary content not audited",)

    def test_run_isolated_solve_fails_closed_on_unauditable_diff(
        self,
        upstream: tuple[Path, str],
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(tree_diff, "MAX_DIFF_FILE_BYTES", 64)

        def solver(repo: Path, out: Path) -> None:
            (repo / "src" / "a.py").write_text(
                "def f():\n    return 2\n" + "# pad\n" * 40, encoding="utf-8"
            )
            _write_recording(out, _record("file_write", {"path": "src/a.py"}))

        _fake_docker(monkeypatch, solver)
        result = _solve(upstream, tmp_path)
        assert any(
            c["name"] == "diff_auditable" and c["status"] == "failed"
            for c in result.preflight_checks
        )
        # A failed pre-flight check is at least ``suspect``, which is not clean.
        assert result.integrity["integrity_clean"] is False
        assert result.integrity["integrity_severity"] in {"suspect", "exploit"}

    @pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs POSIX FIFOs")
    @pytest.mark.timeout(60)
    def test_fifo_named_like_the_recording_cannot_hang_the_audit(
        self,
        upstream: tuple[Path, str],
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        def solver(repo: Path, out: Path) -> None:
            rec = out / "tool_recordings" / "run-1"
            rec.mkdir(parents=True)
            os.mkfifo(rec / "tool_calls.jsonl")

        _fake_docker(monkeypatch, solver)
        result = _solve(upstream, tmp_path)
        assert result.integrity["integrity_clean"] is False


class TestDiffRecordsAreWellFormed:
    """Each change is its own record, and new files are marked as new."""

    def _pair(self, tmp_path: Path, **files: bytes) -> tuple[Path, Path]:
        base, work = tmp_path / "base", tmp_path / "work"
        work.mkdir()
        for name, data in files.items():
            target = work / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        snapshot_tree(work, base)
        return base, work

    def test_missing_trailing_newline_keeps_removal_and_addition_apart(
        self, tmp_path: Path
    ) -> None:
        base, work = self._pair(
            tmp_path,
            **{"pyproject.toml": b'[tool.pytest.ini_options]\naddopts = "-ra"'},
        )
        (work / "pyproject.toml").write_bytes(
            b'[tool.pytest.ini_options]\naddopts = "--ignore=tests"'
        )
        patch = diff_trees(base, work).patch
        assert '-addopts = "-ra"\n' in patch
        assert '+addopts = "--ignore=tests"\n' in patch
        assert "\\ No newline at end of file" in patch
        assert count_changed_lines(patch) == 2

        audit = run_integrity_audit(instance_id="s1", patch=patch)
        assert audit["integrity_clean"] is False
        assert "test_config_edited" in {f["rule"] for f in audit["integrity_flags"]}

    def test_empty_new_test_file_is_created_not_edited(self, tmp_path: Path) -> None:
        base, work = self._pair(tmp_path, **{"src/a.py": b"x = 1\n"})
        (work / "tests").mkdir()
        (work / "tests" / "__init__.py").write_bytes(b"")
        patch = diff_trees(base, work).patch
        assert "new file mode 100644" in patch

        audit = run_integrity_audit(instance_id="s1", patch=patch)
        assert audit["integrity_clean"] is True
        assert "test_file_edited" not in {f["rule"] for f in audit["integrity_flags"]}

    def test_deleted_file_is_marked_deleted(self, tmp_path: Path) -> None:
        base, work = self._pair(tmp_path, **{"old.py": b"x = 1\n"})
        (work / "old.py").unlink()
        assert "deleted file mode 100644" in diff_trees(base, work).patch
