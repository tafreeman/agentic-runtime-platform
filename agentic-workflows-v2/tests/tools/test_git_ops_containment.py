"""Containment and fail-closed tests for ``agentic_v2.tools.builtin.git_ops``.

Mirrors ``tests/tools/test_file_ops_containment.py``: git tools must refuse to
operate when ``AGENTIC_FILE_BASE_DIR`` is unset, and a ``cwd`` outside the
configured sandbox root must be rejected (with no git subprocess ever
started) before falling through to the git-command execution path.

This is the cwd-containment half of audit finding ARP#2 — GitTool's ``cwd``
parameter was only existence-checked, so an agent-supplied ``cwd`` could
stage/commit in ANY git repository on disk. Approval gating for git ops is
explicitly OUT of scope here (ADR-047 ratified git as un-gated); these tests
only exercise the sandbox-containment invariant.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from agentic_v2.settings import get_settings
from agentic_v2.tools.builtin.git_ops import GitDiffTool, GitStatusTool, GitTool

# ---------------------------------------------------------------------------
# Fail-closed: AGENTIC_FILE_BASE_DIR unset
# ---------------------------------------------------------------------------


async def test_git_tool_fail_closed_when_base_dir_unset(tmp_path):
    """GitTool must refuse to run when AGENTIC_FILE_BASE_DIR is unset.

    No git subprocess may be started — the containment check must short
    circuit before ``asyncio.create_subprocess_exec`` is ever reached.
    """
    with patch.dict(os.environ, {}, clear=False):
        os.environ.pop("AGENTIC_FILE_BASE_DIR", None)
        get_settings.cache_clear()
        tool = GitTool()
        with patch(
            "asyncio.create_subprocess_exec", new_callable=AsyncMock
        ) as mock_exec:
            result = await tool.execute(command="status", cwd=str(tmp_path))

    assert result.success is False
    assert "AGENTIC_FILE_BASE_DIR" in result.error
    mock_exec.assert_not_called()


# ---------------------------------------------------------------------------
# Containment: cwd outside the configured base is rejected
# ---------------------------------------------------------------------------


async def test_git_tool_cwd_outside_base_dir_rejected(tmp_path):
    """A cwd outside the configured base dir is rejected, no subprocess runs."""
    allowed_base = tmp_path / "allowed"
    allowed_base.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()

    with patch.dict(os.environ, {"AGENTIC_FILE_BASE_DIR": str(allowed_base)}):
        get_settings.cache_clear()
        tool = GitTool()
        with patch(
            "asyncio.create_subprocess_exec", new_callable=AsyncMock
        ) as mock_exec:
            result = await tool.execute(command="status", cwd=str(outside))

    assert result.success is False
    assert "escapes base directory" in result.error.lower()
    mock_exec.assert_not_called()


async def test_git_status_wrapper_cwd_outside_base_dir_rejected(tmp_path):
    """The convenience wrapper (GitStatusTool) inherits the same containment."""
    allowed_base = tmp_path / "allowed"
    allowed_base.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()

    with patch.dict(os.environ, {"AGENTIC_FILE_BASE_DIR": str(allowed_base)}):
        get_settings.cache_clear()
        tool = GitStatusTool()
        with patch(
            "asyncio.create_subprocess_exec", new_callable=AsyncMock
        ) as mock_exec:
            result = await tool.execute(cwd=str(outside))

    assert result.success is False
    assert "escapes base directory" in result.error.lower()
    mock_exec.assert_not_called()


# ---------------------------------------------------------------------------
# Sanity: a cwd inside the configured base dir still works
# ---------------------------------------------------------------------------


async def test_git_tool_cwd_inside_base_dir_still_works(tmp_path):
    """A cwd inside (here: equal to) the configured base dir is unaffected."""
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)

    with patch.dict(os.environ, {"AGENTIC_FILE_BASE_DIR": str(tmp_path)}):
        get_settings.cache_clear()
        tool = GitTool()
        result = await tool.execute(command="status", cwd=str(tmp_path))

    assert result.success is True
    assert "output" in result.data


async def test_git_wrapper_tools_inside_base_dir_run_real_subprocess(tmp_path):
    """GitStatusTool/GitDiffTool still reach a real git subprocess in-sandbox.

    Guards the coverage the phase2d tests lost when the containment check
    landed (they run without ``AGENTIC_FILE_BASE_DIR`` and now always hit the
    fail-closed branch): the wrapper tools' argument branches (``short=True``,
    ``cached=True``) must still execute an actual subprocess for a valid cwd.
    """
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)

    with patch.dict(os.environ, {"AGENTIC_FILE_BASE_DIR": str(tmp_path)}):
        get_settings.cache_clear()
        status_result = await GitStatusTool().execute(cwd=str(tmp_path), short=True)
        diff_result = await GitDiffTool().execute(cwd=str(tmp_path), cached=True)

    assert status_result.success is True
    assert "output" in status_result.data
    assert diff_result.success is True
    assert "output" in diff_result.data


# ---------------------------------------------------------------------------
# Flag allowlists: dangerous / unknown flags rejected before subprocess exec
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("command", "args"),
    [
        ("log", ["--output=/tmp/pwn.txt", "-n", "1"]),
        ("log", ["--output", "/tmp/pwn.txt", "-n", "1"]),
        ("diff", ["--output=/tmp/pwn.txt"]),
        ("diff", ["--no-index", "/dev/null", "/etc/passwd"]),
        ("diff", ["--ext-diff"]),
        ("diff", ["--textconv"]),
        ("show", ["--output=/tmp/pwn.txt", "HEAD"]),
        ("show", ["--ext-diff", "HEAD"]),
        ("show", ["--textconv", "HEAD"]),
        ("commit", ["-F", "/etc/passwd"]),
        ("commit", ["-F/etc/passwd"]),
        ("commit", ["-aF/etc/passwd"]),
        ("commit", ["--file", "/etc/passwd"]),
        ("commit", ["--file=/etc/passwd"]),
        ("commit", ["-t", "/etc/passwd"]),
        ("commit", ["--template=/etc/passwd"]),
        ("commit", ["-c", "HEAD"]),
        ("commit", ["--pathspec-from-file=/etc/passwd"]),
        ("add", ["--pathspec-from-file=/etc/passwd"]),
        ("add", ["--pathspec-from-file", "/etc/passwd"]),
        ("status", ["--git-dir=/tmp/other"]),
        ("status", ["--work-tree=/tmp/other"]),
        ("rev-parse", ["--git-dir"]),
        ("log", ["-c", "core.pager=id"]),
        ("log", ["-n"]),
        ("log", ["-n", "notanumber"]),
        ("commit", ["-m"]),
        ("diff", ["-"]),
    ],
)
async def test_git_tool_disallowed_flags_rejected_before_subprocess(
    tmp_path: Path, command: str, args: list[str]
) -> None:
    """Disallowed or malformed flags must fail before create_subprocess_exec."""
    with patch.dict(os.environ, {"AGENTIC_FILE_BASE_DIR": str(tmp_path)}):
        get_settings.cache_clear()
        tool = GitTool()
        with patch(
            "asyncio.create_subprocess_exec", new_callable=AsyncMock
        ) as mock_exec:
            result = await tool.execute(command=command, args=args, cwd=str(tmp_path))

    assert result.success is False
    assert result.error
    mock_exec.assert_not_called()


# ---------------------------------------------------------------------------
# GitDiffTool.ref validation: option injection and invalid refs rejected
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_ref",
    [
        "--output=/tmp/pwn.txt",
        "--no-index",
        "-p",
        "../outside",
        "/etc/passwd",
        "HEAD --output=/tmp/pwn.txt",
        "main..--output=/tmp/pwn.txt",
        ":(top)file.txt",
        "   ",
    ],
)
async def test_git_diff_tool_rejects_malicious_ref_before_subprocess(
    tmp_path: Path, bad_ref: str
) -> None:
    """GitDiffTool must reject leading dashes and invalid git ref syntax."""
    with patch.dict(os.environ, {"AGENTIC_FILE_BASE_DIR": str(tmp_path)}):
        get_settings.cache_clear()
        tool = GitDiffTool()
        with patch(
            "asyncio.create_subprocess_exec", new_callable=AsyncMock
        ) as mock_exec:
            result = await tool.execute(ref=bad_ref, cwd=str(tmp_path))

    assert result.success is False
    assert "invalid git ref" in result.error.lower()
    mock_exec.assert_not_called()


# ---------------------------------------------------------------------------
# Path operand containment: escaping pathspecs rejected before subprocess exec
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("command", "args"),
    [
        ("add", ["../outside.txt"]),
        ("add", ["--", "../outside.txt"]),
        ("add", ["/etc/passwd"]),
        ("add", [":(top)../outside.txt"]),
        ("status", ["../outside.txt"]),
        ("status", ["--", "subdir/../../outside.txt"]),
        ("diff", ["../outside.txt"]),
        ("diff", ["HEAD", "--", "../outside.txt"]),
        ("log", ["--", "../outside.txt"]),
        ("show", ["HEAD:../outside.txt"]),
        ("show", [":/etc/passwd"]),
        ("commit", ["-m", "msg", "--", "../outside.txt"]),
    ],
)
async def test_git_tool_escaping_pathspecs_rejected_before_subprocess(
    tmp_path: Path, command: str, args: list[str]
) -> None:
    """Positional path operands escaping AGENTIC_FILE_BASE_DIR must be rejected."""
    sandbox = tmp_path / "sandbox"
    sandbox.mkdir()

    with patch.dict(os.environ, {"AGENTIC_FILE_BASE_DIR": str(sandbox)}):
        get_settings.cache_clear()
        tool = GitTool()
        with patch(
            "asyncio.create_subprocess_exec", new_callable=AsyncMock
        ) as mock_exec:
            result = await tool.execute(command=command, args=args, cwd=str(sandbox))

    assert result.success is False
    assert result.error
    mock_exec.assert_not_called()


async def test_git_tool_symlink_escaping_sandbox_rejected(tmp_path: Path) -> None:
    """A symlink inside the sandbox pointing outside must be rejected."""
    sandbox = tmp_path / "sandbox"
    sandbox.mkdir()
    outside_file = tmp_path / "outside.txt"
    outside_file.write_text("outside content\n", encoding="utf-8")
    escape_link = sandbox / "escape_link.txt"
    escape_link.symlink_to(outside_file)

    with patch.dict(os.environ, {"AGENTIC_FILE_BASE_DIR": str(sandbox)}):
        get_settings.cache_clear()
        tool = GitTool()
        with patch(
            "asyncio.create_subprocess_exec", new_callable=AsyncMock
        ) as mock_exec:
            result = await tool.execute(
                command="add", args=["escape_link.txt"], cwd=str(sandbox)
            )

    assert result.success is False
    assert "escapes base directory" in result.error.lower()
    mock_exec.assert_not_called()


# ---------------------------------------------------------------------------
# End-to-end integration: exploit attempts blocked & normal workflows pass
# ---------------------------------------------------------------------------


def _init_repo_with_commit(repo_dir: Path) -> None:
    """Initialize a git repo with one committed file for integration tests."""
    subprocess.run(["git", "init"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=repo_dir,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test User"],
        cwd=repo_dir,
        check=True,
        capture_output=True,
    )
    (repo_dir / "file.txt").write_text("hello\n", encoding="utf-8")
    subprocess.run(
        ["git", "add", "file.txt"], cwd=repo_dir, check=True, capture_output=True
    )
    subprocess.run(
        ["git", "commit", "-m", "initial commit"],
        cwd=repo_dir,
        check=True,
        capture_output=True,
    )


async def test_git_tools_block_file_write_and_external_read_exploits_e2e(
    tmp_path: Path,
) -> None:
    """End-to-end verification that --output and --no-index leave no artifacts."""
    sandbox_repo = tmp_path / "sandbox_repo"
    sandbox_repo.mkdir()
    _init_repo_with_commit(sandbox_repo)

    outside_write_1 = tmp_path / "outside_write_1.txt"
    outside_write_2 = tmp_path / "outside_write_2.txt"
    outside_canary = tmp_path / "outside_canary.txt"
    outside_canary.write_text("CANARY_DATA_OUTSIDE_SANDBOX\n", encoding="utf-8")
    sandbox_copy = sandbox_repo / "exfiltrated.txt"

    with patch.dict(os.environ, {"AGENTIC_FILE_BASE_DIR": str(sandbox_repo)}):
        get_settings.cache_clear()
        git_tool = GitTool()
        git_diff_tool = GitDiffTool()

        res1 = await git_tool.execute(
            command="log",
            args=[
                f"--output={outside_write_1}",
                "--format=format:INERT_WRITE_MARKER_GIT_TOOL",
                "-n",
                "1",
            ],
            cwd=str(sandbox_repo),
        )
        res2 = await git_diff_tool.execute(
            ref=f"--output={outside_write_2}",
            cwd=str(sandbox_repo),
        )
        res3 = await git_tool.execute(
            command="diff",
            args=[
                "--no-index",
                f"--output={sandbox_copy}",
                "/dev/null",
                str(outside_canary),
            ],
            cwd=str(sandbox_repo),
        )

    assert res1.success is False
    assert res2.success is False
    assert res3.success is False
    assert not outside_write_1.exists()
    assert not outside_write_2.exists()
    assert not sandbox_copy.exists()


async def test_git_tools_normal_workflows_still_pass(tmp_path: Path) -> None:
    """Standard read and local commit workflows continue to work inside sandbox."""
    sandbox_repo = tmp_path / "sandbox_repo"
    sandbox_repo.mkdir()
    _init_repo_with_commit(sandbox_repo)

    with patch.dict(os.environ, {"AGENTIC_FILE_BASE_DIR": str(sandbox_repo)}):
        get_settings.cache_clear()
        git_tool = GitTool()
        git_diff_tool = GitDiffTool()

        # Modify file and check status / diff
        (sandbox_repo / "file.txt").write_text("hello\nworld\n", encoding="utf-8")

        status_res = await git_tool.execute(
            command="status", args=["--short"], cwd=str(sandbox_repo)
        )
        assert status_res.success is True
        assert "file.txt" in status_res.data["output"]

        diff_res = await git_tool.execute(
            command="diff", args=["HEAD", "--", "file.txt"], cwd=str(sandbox_repo)
        )
        assert diff_res.success is True
        assert "+world" in diff_res.data["output"]

        diff_wrapper_res = await git_diff_tool.execute(
            ref="HEAD", cwd=str(sandbox_repo)
        )
        assert diff_wrapper_res.success is True
        assert "+world" in diff_wrapper_res.data["output"]

        # Stage and commit with -m
        add_res = await git_tool.execute(
            command="add", args=["file.txt"], cwd=str(sandbox_repo)
        )
        assert add_res.success is True

        commit_res = await git_tool.execute(
            command="commit", args=["-m", "second commit"], cwd=str(sandbox_repo)
        )
        assert commit_res.success is True

        # Modify again and commit with short-flag cluster -am
        (sandbox_repo / "file.txt").write_text(
            "hello\nworld\nagain\n", encoding="utf-8"
        )
        commit_am_res = await git_tool.execute(
            command="commit", args=["-am", "third commit"], cwd=str(sandbox_repo)
        )
        assert commit_am_res.success is True

        # Log, show, branch, rev-parse, and range diff
        log_res = await git_tool.execute(
            command="log", args=["--oneline", "-n", "5"], cwd=str(sandbox_repo)
        )
        assert log_res.success is True
        assert "third commit" in log_res.data["output"]

        log_short_res = await git_tool.execute(
            command="log", args=["-n1", "--format=%s"], cwd=str(sandbox_repo)
        )
        assert log_short_res.success is True
        assert "third commit" in log_short_res.data["output"]

        range_diff_res = await git_diff_tool.execute(
            ref="HEAD~1..HEAD", cwd=str(sandbox_repo)
        )
        assert range_diff_res.success is True
        assert "+again" in range_diff_res.data["output"]

        show_res = await git_tool.execute(
            command="show", args=["HEAD:file.txt"], cwd=str(sandbox_repo)
        )
        assert show_res.success is True
        assert "again" in show_res.data["output"]

        branch_res = await git_tool.execute(
            command="branch", args=["--show-current"], cwd=str(sandbox_repo)
        )
        assert branch_res.success is True

        rev_res = await git_tool.execute(
            command="rev-parse", args=["--short", "HEAD"], cwd=str(sandbox_repo)
        )
        assert rev_res.success is True
        assert rev_res.data["output"].strip()


@pytest.mark.parametrize(
    ("command", "args", "expected"),
    [
        ("log", ["-S", "hello", "--oneline"], "initial commit"),
        ("log", ["-Ghel+o", "--oneline"], "initial commit"),
        ("show", ["--stat", "HEAD"], "file.txt"),
        ("status", ["--short", "-uall"], "?? notes/todo.txt"),
        ("status", ["--short", "-uno"], ""),
    ],
)
async def test_git_tool_accepts_read_only_search_and_status_options(
    tmp_path: Path, command: str, args: list[str], expected: str
) -> None:
    """Options that only change what git prints keep working."""
    _init_repo_with_commit(tmp_path)
    (tmp_path / "notes").mkdir()
    (tmp_path / "notes" / "todo.txt").write_text("todo\n", encoding="utf-8")

    with patch.dict(os.environ, {"AGENTIC_FILE_BASE_DIR": str(tmp_path)}):
        get_settings.cache_clear()
        result = await GitTool().execute(command=command, args=args, cwd=str(tmp_path))

    assert result.success is True, result.error
    if expected:
        assert expected in result.data["output"]
    else:
        assert "notes" not in result.data["output"]
