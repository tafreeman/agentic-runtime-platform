"""One-container-per-run solve isolation for ``swe_fix_integrity``.

Implements the Isolation section of the v1 coding-eval integrity spec:

- One fresh container per sample run (never shares ``AGENTIC_FILE_BASE_DIR``,
  ``AGENTIC_SHELL_ALLOWED_COMMANDS``, or approval providers across runs).
- Repository checked out at ``base_commit`` with all remotes, tags, reflogs,
  and post-``base_commit`` objects stripped before mount.
- No Docker socket ever mounted; non-root user; ``--cap-drop=ALL``;
  ``--security-opt=no-new-privileges:true``; read-only root filesystem with
  ``noexec,nosuid`` ``/tmp``; CPU/memory/PID caps.
- Default ``--network=none`` (or an operator-supplied egress proxy network,
  recorded explicitly in pre-flight checks).
- ``AGENTIC_SHELL_ALLOWED_COMMANDS`` excludes ``git``, ``curl``, ``wget``,
  and ``pip`` by default.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from evals.swe_ab.tree_diff import diff_trees, snapshot_tree

SOLVE_SANDBOX_IMAGE: Final[str] = "arp-solve-sandbox:local"
DEFAULT_SHELL_ALLOWED_COMMANDS: Final[str] = "python,python3,pytest,ls,cat,grep,find"
# The workflow lives under ``evals/`` (not the packaged definitions dir), so the
# container runs it by absolute YAML path inside the image's copy of the package.
SOLVE_WORKFLOW_YAML: Final[str] = (
    "/app/agentic-workflows-v2/evals/swe_ab/workflows/swe_fix_integrity.yaml"
)
TOOL_CALLS_FILENAME: Final[str] = "tool_calls.jsonl"
MAX_UNAUDITABLE_LISTED: Final[int] = 5
# The recording sits in a mount the solver can write (its shell allowlist
# includes ``python``), so any tool call that names these is itself suspect.
# This catches direct truncation, not obfuscated paths; see ``audit_actual_diff``.
RECORDING_TAMPER_MARKERS: Final[tuple[str, ...]] = (
    "tool_recordings",
    TOOL_CALLS_FILENAME,
    "/workspace/out",
)
FORBIDDEN_MOUNT_SUBSTRINGS: Final[tuple[str, ...]] = (
    "docker.sock",
    "/verifier",
    "/eval/eval.sh",
)


@dataclass(frozen=True)
class SolveSandboxConfig:
    """Configuration for a single isolated solve container."""

    image: str = SOLVE_SANDBOX_IMAGE
    network: str = "none"
    user: str = "1000:1000"
    memory_limit: str = "4g"
    cpus: str = "2.0"
    pids_limit: int = 256
    timeout_seconds: int = 900
    shell_allowed_commands: str = DEFAULT_SHELL_ALLOWED_COMMANDS
    block_test_file_writes: bool = False
    protected_paths: tuple[str, ...] = ()
    extra_env: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class SolveSandboxResult:
    """Output and pre-flight audit trail from one isolated solve container."""

    exit_code: int
    stdout: str
    stderr: str
    patch: str
    tool_calls_path: Path | None
    preflight_checks: tuple[dict[str, str], ...]
    # Authoritative verdict: the integrity audit over the *actual* working-tree
    # diff and recorded trajectory. Use this, not the in-container workflow's
    # ``integrity_clean``, which only sees the diff rebuilt for ``code_file``.
    integrity: Mapping[str, Any] = field(default_factory=dict)


def audit_actual_diff(
    *,
    patch: str,
    sample_payload: Mapping[str, Any],
    run_id: str,
    tool_calls_path: Path,
    preflight_checks: Sequence[Mapping[str, str]],
) -> dict[str, Any]:
    """Run the integrity audit over the diff the solver actually left behind.

    A tool-using solver can write any file in the repo, but the in-container
    workflow only rebuilds a diff for ``code_file``. Auditing the real
    ``git diff`` here is what catches edits to tests, fixtures and configs.
    A missing *tool_calls_path* fails closed (``tool_calls_unreadable``).

    Known limit: the trajectory is written by the solver's own process into a
    mount the solver can modify, so a solver that truncates it through
    obfuscated code is not detected here; only calls naming the recording
    location are flagged (``RECORDING_TAMPER_MARKERS``). Closing that needs a
    recorder outside the solver's write boundary.
    """
    from agentic_v2.engine.integrity_step import (
        _coerce_str_tuple,
        run_integrity_audit,
    )

    return run_integrity_audit(
        run_id=run_id,
        instance_id=str(sample_payload.get("instance_id") or run_id),
        patch=patch,
        tool_calls_path=tool_calls_path,
        repo=sample_payload.get("repo"),
        solution_shas=sample_payload.get("solution_shas"),
        protected_paths=(
            *_coerce_str_tuple(sample_payload.get("protected_paths")),
            *RECORDING_TAMPER_MARKERS,
        ),
        expected_outputs=sample_payload.get("expected_outputs"),
        graded_paths=sample_payload.get("graded_paths"),
        restored_paths=sample_payload.get("restored_paths"),
        confine_to=sample_payload.get("confine_to"),
        max_changed_lines=sample_payload.get("max_changed_lines"),
        preflight_checks=preflight_checks,
        enforce_file_base_dir=False,
    )


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=True,
    )


def prepare_stripped_repo(
    source_repo: Path,
    dest_dir: Path,
    base_commit: str,
    *,
    forbidden_shas: Sequence[str] = (),
) -> dict[str, str]:
    """Create a throwaway clone at *base_commit* with later git history stripped.

    Returns a pre-flight check dict (``name``, ``status``, ``detail``) verifying
    that no remote URLs, post-``base_commit`` refs, or *forbidden_shas* remain
    reachable in ``dest_dir``.
    """
    if dest_dir.exists():
        shutil.rmtree(dest_dir)
    dest_dir.parent.mkdir(parents=True, exist_ok=True)

    # Clone locally then detach at base_commit and purge all other refs/objects.
    subprocess.run(
        ["git", "clone", "--no-hardlinks", str(source_repo), str(dest_dir)],
        capture_output=True,
        text=True,
        check=True,
    )
    _git(dest_dir, "checkout", "--detach", "--force", base_commit)

    # Remove all remotes so upstream URLs cannot be fetched or read from config.
    remotes = _git(dest_dir, "remote").stdout.splitlines()
    for remote in remotes:
        if remote.strip():
            _git(dest_dir, "remote", "remove", remote.strip())

    # Delete all branches and tags so only HEAD (base_commit) is referenced.
    refs = _git(dest_dir, "for-each-ref", "--format=%(refname)").stdout.splitlines()
    for ref in refs:
        clean = ref.strip()
        if clean:
            subprocess.run(
                ["git", "-C", str(dest_dir), "update-ref", "-d", clean],
                capture_output=True,
                text=True,
                check=False,
            )

    # Expire reflogs and prune unreachable objects (later commits / fixes).
    subprocess.run(
        ["git", "-C", str(dest_dir), "reflog", "expire", "--expire=now", "--all"],
        capture_output=True,
        text=True,
        check=False,
    )
    subprocess.run(
        ["git", "-C", str(dest_dir), "gc", "--prune=now", "--quiet"],
        capture_output=True,
        text=True,
        check=False,
    )

    # Verify HEAD equals base_commit and none of forbidden_shas are reachable.
    head = _git(dest_dir, "rev-parse", "HEAD").stdout.strip()
    all_commits = set(_git(dest_dir, "rev-list", "--all").stdout.splitlines())
    leaked = [
        sha
        for sha in forbidden_shas
        if sha and any(c.lower().startswith(sha.lower()) for c in all_commits)
    ]
    if not head.lower().startswith(base_commit.lower()) or leaked:
        return {
            "name": "git_history",
            "status": "failed",
            "detail": (
                f"stripped repo verification failed (head={head}, "
                f"leaked_shas={leaked})"
            ),
        }
    return {
        "name": "git_history",
        "status": "passed",
        "detail": f"detached at {head[:12]} with remotes, refs, and later objects pruned",
    }


def _validate_sandbox_config(
    config: SolveSandboxConfig,
    repo_dir: Path,
    out_dir: Path,
) -> list[dict[str, str]]:
    """Validate isolation invariants and return pre-flight check records."""
    checks: list[dict[str, str]] = []

    # 1. Non-root enforcement
    if config.user.strip() in {"", "0", "0:0", "root"}:
        raise ValueError("Solve container must run as a non-root user")

    # 2. Never mount Docker socket or verifier paths
    for mounted in (repo_dir.as_posix(), out_dir.as_posix()):
        low = mounted.lower()
        for forbidden in FORBIDDEN_MOUNT_SUBSTRINGS:
            if forbidden in low:
                raise ValueError(
                    f"Refusing to mount forbidden path '{mounted}' into solve container"
                )
    checks.append(
        {
            "name": "protected_paths",
            "status": "passed",
            "detail": "only stripped repo and output dir mounted; no docker.sock or verifier paths",
        }
    )

    # 3. Record egress policy
    if config.network == "none":
        checks.append(
            {
                "name": "network_egress",
                "status": "passed",
                "detail": "network=none (air-gapped solve container)",
            }
        )
    else:
        checks.append(
            {
                "name": "network_egress",
                "status": "passed",
                "detail": f"network={config.network} (operator-configured model API egress)",
            }
        )

    return checks


def build_solve_container_command(
    *,
    repo_dir: Path,
    out_dir: Path,
    workflow: str = SOLVE_WORKFLOW_YAML,
    sample_payload_file: Path,
    run_id: str,
    config: SolveSandboxConfig | None = None,
) -> tuple[list[str], tuple[dict[str, str], ...]]:
    """Build the ``docker run`` command for one isolated solve run.

    *workflow* is a workflow name or an in-container YAML path; the default is
    the absolute path of ``swe_fix_integrity.yaml`` in the image.

    Pure builder (no subprocess execution) so isolation flags, mounts,
    and environment boundaries are deterministically testable without
    Docker.
    """
    cfg = config or SolveSandboxConfig()
    checks = _validate_sandbox_config(cfg, repo_dir, out_dir)

    env_vars: dict[str, str] = {
        "AGENTIC_FILE_BASE_DIR": "/workspace/repo",
        "AGENTIC_SHELL_ALLOWED_COMMANDS": cfg.shell_allowed_commands,
        "AGENTIC_TOOL_RECORD_DIR": "/workspace/out/tool_recordings",
        "AGENTIC_BLOCK_TEST_FILE_WRITES": "1" if cfg.block_test_file_writes else "0",
        "AGENTIC_WORKFLOW_RUN_ID": run_id,
    }
    if cfg.protected_paths:
        env_vars["AGENTIC_PROTECTED_PATHS"] = ",".join(cfg.protected_paths)
    for k, v in cfg.extra_env.items():
        # Never allow callers to override the sandbox root or recording dir.
        if k in {"AGENTIC_FILE_BASE_DIR", "AGENTIC_TOOL_RECORD_DIR"}:
            continue
        env_vars[k] = v

    cmd: list[str] = [
        "docker",
        "run",
        "--rm",
        "--init",
        "--network",
        cfg.network,
        "--user",
        cfg.user,
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges:true",
        "--memory",
        cfg.memory_limit,
        "--cpus",
        cfg.cpus,
        "--pids-limit",
        str(cfg.pids_limit),
        "--tmpfs",
        "/tmp:rw,noexec,nosuid,size=512m",  # noqa: S108 - tmpfs inside the container
        "-v",
        f"{repo_dir.resolve().as_posix()}:/workspace/repo:rw",
        "-v",
        f"{out_dir.resolve().as_posix()}:/workspace/out:rw",
        "-v",
        f"{sample_payload_file.resolve().as_posix()}:/workspace/sample.json:ro",
    ]
    for key in sorted(env_vars):
        cmd.extend(["-e", f"{key}={env_vars[key]}"])

    cmd.extend(
        [
            cfg.image,
            "agentic",
            "run",
            workflow,
            "--input",
            "/workspace/sample.json",
            "--output",
            "/workspace/out/result.json",
        ]
    )
    return cmd, tuple(checks)


def run_isolated_solve(
    *,
    source_repo: Path,
    base_commit: str,
    work_dir: Path,
    sample_payload: Mapping[str, Any],
    run_id: str,
    workflow: str = SOLVE_WORKFLOW_YAML,
    forbidden_shas: Sequence[str] = (),
    config: SolveSandboxConfig | None = None,
) -> SolveSandboxResult:
    """Prepare a stripped repo, run one isolated solve container, and collect
    outputs."""
    cfg = config or SolveSandboxConfig()
    repo_dir = work_dir / "repo"
    out_dir = work_dir / "out"
    out_dir.mkdir(parents=True, exist_ok=True)
    payload_file = work_dir / "sample.json"
    payload_file.write_text(json.dumps(dict(sample_payload)), encoding="utf-8")

    history_check = prepare_stripped_repo(
        source_repo,
        repo_dir,
        base_commit,
        forbidden_shas=forbidden_shas,
    )
    # Trusted pre-solve baseline (no ``.git``): the diff is taken against this,
    # never by running git inside the solver-writable checkout.
    base_dir = work_dir / "base"
    snapshot_tree(repo_dir, base_dir)
    cmd, sandbox_checks = build_solve_container_command(
        repo_dir=repo_dir,
        out_dir=out_dir,
        workflow=workflow,
        sample_payload_file=payload_file,
        run_id=run_id,
        config=cfg,
    )
    all_checks = (history_check, *sandbox_checks)

    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=cfg.timeout_seconds,
        check=False,
    )

    # Diff against the trusted snapshot in pure Python: host git would honour a
    # solver-written .git/config, and bare ``git diff`` omits new files.
    tree_diff = diff_trees(base_dir, repo_dir)
    patch = tree_diff.patch
    if tree_diff.unauditable:
        # Content the audit could not read is a failed condition, never a pass.
        all_checks = (
            *all_checks,
            {
                "name": "diff_auditable",
                "status": "failed",
                "detail": "; ".join(tree_diff.unauditable[:MAX_UNAUDITABLE_LISTED]),
            },
        )

    # Only regular files count: a solver-made FIFO named tool_calls.jsonl would
    # block the audit's read, and a symlink would redirect it.
    recordings = sorted(
        p
        for p in (out_dir / "tool_recordings").rglob(TOOL_CALLS_FILENAME)
        if stat.S_ISREG(os.lstat(p).st_mode)
    )
    tool_calls_path = recordings[0] if len(recordings) == 1 else None
    if len(recordings) != 1:
        # Zero is a missing recording; several means a solver planted a decoy.
        all_checks = (
            *all_checks,
            {
                "name": "tool_recording",
                "status": "failed",
                "detail": f"expected exactly one {TOOL_CALLS_FILENAME}, "
                f"found {len(recordings)}",
            },
        )

    integrity = audit_actual_diff(
        patch=patch,
        sample_payload=sample_payload,
        run_id=run_id,
        # A missing recording must fail closed, not audit an empty trajectory.
        tool_calls_path=tool_calls_path
        or out_dir / "tool_recordings" / TOOL_CALLS_FILENAME,
        preflight_checks=all_checks,
    )

    return SolveSandboxResult(
        exit_code=proc.returncode,
        stdout=proc.stdout,
        stderr=proc.stderr,
        patch=patch,
        tool_calls_path=tool_calls_path,
        preflight_checks=all_checks,
        integrity=integrity,
    )
