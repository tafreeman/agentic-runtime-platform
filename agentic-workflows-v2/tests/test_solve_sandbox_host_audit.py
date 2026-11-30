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

from evals.swe_ab import solve_sandbox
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

        patch = diff_trees(base, work)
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
        assert "Binary files a/blob.bin and b/blob.bin differ" in diff_trees(base, work)

    @pytest.mark.skipif(sys.platform == "win32", reason="needs symlink privilege")
    def test_symlink_is_not_followed(self, tmp_path: Path) -> None:
        secret = tmp_path / "secret.txt"
        secret.write_text("host-secret\n", encoding="utf-8")
        base, work = tmp_path / "base", tmp_path / "work"
        work.mkdir()
        snapshot_tree(work, base)
        (work / "link.txt").symlink_to(secret)
        patch = diff_trees(base, work)
        assert "link.txt" in patch
        assert "host-secret" not in patch
