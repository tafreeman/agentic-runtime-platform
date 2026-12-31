"""Tier 0 Git operation tools - No LLM required."""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from ...settings import get_settings
from ...utils.path_safety import ensure_within_base
from ..base import BaseTool, ToolResult
from ..subprocess_utils import minimal_subprocess_env


@dataclass(frozen=True)
class _CommandSpec:
    """Allowlisted CLI options and positional semantics for one git subcommand."""

    bool_flags: frozenset[str]
    value_flags: frozenset[str] = frozenset()
    optional_value_flags: frozenset[str] = frozenset()
    allow_numeric_short_flag: bool = False
    positional_kind: Literal["path", "ref_or_path", "ref"] = "path"


# Explicit per-subcommand allowlists. File-writing, external-read, and
# command-execution flags (e.g. --output, --no-index, --ext-diff, --textconv,
# -F, --file, -t, --template, --pathspec-from-file, --git-dir, --work-tree,
# -c) are intentionally omitted and therefore rejected before subprocess exec.
_COMMAND_SPECS: dict[str, _CommandSpec] = {
    "status": _CommandSpec(
        bool_flags=frozenset(
            {
                "-s",
                "--short",
                "-b",
                "--branch",
                "--porcelain",
                "-z",
                "--ignored",
                "--long",
                "-v",
                "--verbose",
                "-u",
                "--untracked-files",
            }
        ),
        optional_value_flags=frozenset({"--porcelain", "--untracked-files"}),
        positional_kind="path",
    ),
    "diff": _CommandSpec(
        bool_flags=frozenset(
            {
                "--cached",
                "--staged",
                "--stat",
                "--numstat",
                "--shortstat",
                "--name-only",
                "--name-status",
                "--summary",
                "--patch",
                "-p",
                "--raw",
                "--check",
                "--ignore-space-change",
                "-b",
                "--ignore-all-space",
                "-w",
                "--ignore-blank-lines",
                "--no-color",
                "--no-ext-diff",
                "--no-textconv",
                "--minimal",
                "--patience",
                "--histogram",
                "-R",
                "--compact-summary",
                "-M",
                "--no-renames",
            }
        ),
        value_flags=frozenset({"-U", "--unified", "--diff-filter", "-S", "-G"}),
        optional_value_flags=frozenset(
            {"--stat", "--abbrev", "--color", "--word-diff"}
        ),
        positional_kind="ref_or_path",
    ),
    "log": _CommandSpec(
        bool_flags=frozenset(
            {
                "--oneline",
                "--stat",
                "--numstat",
                "--shortstat",
                "--name-only",
                "--name-status",
                "--graph",
                "--all",
                "--decorate",
                "--no-decorate",
                "--abbrev-commit",
                "--no-abbrev-commit",
                "--no-merges",
                "--merges",
                "--first-parent",
                "--reverse",
                "--no-color",
                "-p",
                "--patch",
                "--no-patch",
                "-s",
                "--follow",
                "-M",
                "--no-renames",
            }
        ),
        value_flags=frozenset(
            {
                "-n",
                "--max-count",
                "--skip",
                "--since",
                "--after",
                "--until",
                "--before",
                "--author",
                "--committer",
                "--grep",
                "-S",
                "-G",
                "--format",
                "--pretty",
                "--date",
            }
        ),
        optional_value_flags=frozenset(
            {"--decorate", "--color", "--abbrev", "--pretty", "--format"}
        ),
        allow_numeric_short_flag=True,
        positional_kind="ref_or_path",
    ),
    "add": _CommandSpec(
        bool_flags=frozenset(
            {
                "-A",
                "--all",
                "-u",
                "--update",
                "-n",
                "--dry-run",
                "-v",
                "--verbose",
                "-f",
                "--force",
                "-N",
                "--intent-to-add",
            }
        ),
        positional_kind="path",
    ),
    "commit": _CommandSpec(
        bool_flags=frozenset(
            {
                "-a",
                "--all",
                "--amend",
                "--no-edit",
                "--allow-empty",
                "--allow-empty-message",
                "--no-verify",
                "-s",
                "--signoff",
                "--dry-run",
                "--short",
                "-v",
                "--verbose",
                "-q",
                "--quiet",
            }
        ),
        value_flags=frozenset({"-m", "--message", "--author", "--date"}),
        positional_kind="path",
    ),
    "branch": _CommandSpec(
        bool_flags=frozenset(
            {
                "-a",
                "--all",
                "-r",
                "--remotes",
                "-v",
                "--verbose",
                "--list",
                "--show-current",
                "--merged",
                "--no-merged",
                "--no-color",
                "-q",
                "--quiet",
            }
        ),
        value_flags=frozenset({"--format", "--sort", "--contains", "--no-contains"}),
        optional_value_flags=frozenset({"--color", "--abbrev"}),
        positional_kind="ref",
    ),
    "show": _CommandSpec(
        bool_flags=frozenset(
            {
                "--stat",
                "--numstat",
                "--shortstat",
                "--name-only",
                "--name-status",
                "--oneline",
                "--no-patch",
                "-s",
                "--patch",
                "-p",
                "--raw",
                "--no-color",
                "--no-ext-diff",
                "--no-textconv",
                "--abbrev-commit",
            }
        ),
        value_flags=frozenset({"--format", "--pretty", "--date", "-U", "--unified"}),
        optional_value_flags=frozenset(
            {"--stat", "--abbrev", "--color", "--pretty", "--format"}
        ),
        positional_kind="ref_or_path",
    ),
    "rev-parse": _CommandSpec(
        bool_flags=frozenset(
            {
                "--abbrev-ref",
                "--short",
                "--verify",
                "--show-toplevel",
                "--show-prefix",
                "--show-cdup",
                "--is-inside-work-tree",
                "--is-bare-repository",
                "--symbolic",
                "--symbolic-full-name",
                "-q",
                "--quiet",
            }
        ),
        optional_value_flags=frozenset({"--short", "--abbrev-ref"}),
        positional_kind="ref",
    ),
}

_INTEGER_VALUE_FLAGS: frozenset[str] = frozenset(
    {"-n", "--max-count", "--skip", "-U", "--unified"}
)
_STATUS_UNTRACKED_MODES: frozenset[str] = frozenset({"-uno", "-unormal", "-uall"})
_GIT_REF_PART_RE = re.compile(r"^[A-Za-z0-9_@][A-Za-z0-9._/@~^{}-]*$")
_NUMERIC_SHORT_FLAG_RE = re.compile(r"^-\d+$")


def _validate_git_ref(ref: str) -> str:
    """Validate that *ref* is a safe git revision or revision range.

    Rejects leading dashes (option injection), path traversal sequences,
    whitespace/control characters, colons, and glob/shell metacharacters.
    """
    if not isinstance(ref, str) or not ref:
        raise ValueError("Git ref must be a non-empty string")
    if ref.startswith("-"):
        raise ValueError(f"Invalid git ref (must not start with '-'): {ref!r}")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F or ch.isspace() for ch in ref):
        raise ValueError(
            f"Invalid git ref (contains whitespace or control chars): {ref!r}"
        )
    if ".." in ref:
        # Allow standard git two-dot or three-dot revision ranges (e.g.
        # main..HEAD, main...feature) while rejecting ../ traversal and
        # malformed ranges such as .... or empty endpoints.
        if "../" in ref or "/.." in ref or "...." in ref:
            raise ValueError(f"Invalid git ref: {ref!r}")
        sep = "..." if "..." in ref else ".."
        parts = ref.split(sep)
        if len(parts) != 2 or not all(parts):
            raise ValueError(f"Invalid git ref range: {ref!r}")
    else:
        parts = [ref]

    for part in parts:
        if (
            part.startswith("-")
            or part.startswith(".")
            or part.startswith("/")
            or part.endswith("/")
            or part.endswith(".")
            or part.endswith(".lock")
            or "//" in part
            or ".." in part
            or not _GIT_REF_PART_RE.fullmatch(part)
        ):
            raise ValueError(f"Invalid git ref: {ref!r}")

    return ref


def _validate_path_operand(operand: str, cwd_path: Path, base_dir: str) -> None:
    """Validate that a positional path operand stays within *base_dir*."""
    if not operand or not operand.strip():
        raise ValueError("Path argument must not be empty")
    if "\0" in operand:
        raise ValueError("Path argument must not contain null bytes")
    if operand.startswith(":"):
        raise ValueError(f"Git pathspec magic is not allowed: {operand!r}")

    candidate = Path(operand)
    if not candidate.is_absolute():
        candidate = cwd_path / candidate
    ensure_within_base(candidate, base_dir)


def _validate_positional_operand(
    operand: str,
    kind: Literal["path", "ref_or_path", "ref"],
    after_double_dash: bool,
    cwd_path: Path,
    base_dir: str,
) -> None:
    """Validate a positional argument according to subcommand semantics."""
    if after_double_dash or kind == "path":
        _validate_path_operand(operand, cwd_path, base_dir)
        return

    if kind == "ref":
        _validate_git_ref(operand)
        return

    # kind == "ref_or_path" (diff, log, show)
    if ":" in operand:
        rev_part, _, path_part = operand.partition(":")
        if not rev_part:
            raise ValueError(f"Git pathspec magic is not allowed: {operand!r}")
        _validate_git_ref(rev_part)
        if path_part:
            _validate_path_operand(path_part, cwd_path, base_dir)
        return

    _validate_path_operand(operand, cwd_path, base_dir)


def _validate_flag_value(flag: str, value: str, command: str) -> None:
    """Validate the value supplied to an allowlisted option."""
    if "\0" in value:
        raise ValueError(f"Option value for '{flag}' must not contain null bytes")
    if flag in _INTEGER_VALUE_FLAGS and not value.isdigit():
        raise ValueError(
            f"Option '{flag}' for git {command} requires a non-negative integer value"
        )


def _validate_git_args(
    command: str,
    args: list[str],
    cwd_path: Path,
    base_dir: str,
) -> list[str]:
    """Validate all CLI arguments for *command* against its allowlist and sandbox."""
    spec = _COMMAND_SPECS[command]
    validated: list[str] = []
    after_double_dash = False
    idx = 0

    while idx < len(args):
        arg = args[idx]
        if not isinstance(arg, str):
            raise ValueError("All git arguments must be strings")
        if "\0" in arg:
            raise ValueError("Git arguments must not contain null bytes")

        if after_double_dash:
            _validate_positional_operand(
                arg, spec.positional_kind, True, cwd_path, base_dir
            )
            validated.append(arg)
            idx += 1
            continue

        if arg == "--":
            after_double_dash = True
            validated.append(arg)
            idx += 1
            continue

        if arg == "-":
            raise ValueError(f"Bare '-' argument is not allowed for git {command}")

        if arg.startswith("--"):
            flag_name, has_eq, inline_value = arg.partition("=")
            if has_eq:
                if (
                    flag_name not in spec.value_flags
                    and flag_name not in spec.optional_value_flags
                ):
                    raise ValueError(
                        f"Option '{flag_name}' is not allowed for git {command}"
                    )
                _validate_flag_value(flag_name, inline_value, command)
                validated.append(arg)
                idx += 1
                continue

            if flag_name in spec.bool_flags or flag_name in spec.optional_value_flags:
                validated.append(arg)
                idx += 1
                continue

            if flag_name in spec.value_flags:
                if idx + 1 >= len(args):
                    raise ValueError(
                        f"Option '{flag_name}' for git {command} requires a value"
                    )
                next_val = args[idx + 1]
                if not isinstance(next_val, str):
                    raise ValueError("All git arguments must be strings")
                _validate_flag_value(flag_name, next_val, command)
                validated.append(arg)
                validated.append(next_val)
                idx += 2
                continue

            raise ValueError(f"Option '{flag_name}' is not allowed for git {command}")

        if arg.startswith("-"):
            if spec.allow_numeric_short_flag and _NUMERIC_SHORT_FLAG_RE.fullmatch(arg):
                validated.append(arg)
                idx += 1
                continue

            # -uno, -unormal and -uall are one option with a mode, not a cluster.
            if command == "status" and arg in _STATUS_UNTRACKED_MODES:
                validated.append(arg)
                idx += 1
                continue

            # Walk short-flag cluster (e.g. -sb, -am, -n5) so disallowed short
            # flags such as -F/etc/passwd or -aF/etc/passwd are always caught.
            consumed_next = False
            cluster = arg[1:]
            for pos, ch in enumerate(cluster):
                short_flag = f"-{ch}"
                if short_flag in spec.bool_flags:
                    continue
                if short_flag in spec.value_flags:
                    attached_value = cluster[pos + 1 :]
                    if attached_value:
                        _validate_flag_value(short_flag, attached_value, command)
                    else:
                        if idx + 1 >= len(args):
                            raise ValueError(
                                f"Option '{short_flag}' for git {command} requires a value"
                            )
                        next_val = args[idx + 1]
                        if not isinstance(next_val, str):
                            raise ValueError("All git arguments must be strings")
                        _validate_flag_value(short_flag, next_val, command)
                        consumed_next = True
                    break
                raise ValueError(
                    f"Option '{short_flag}' is not allowed for git {command}"
                )

            validated.append(arg)
            if consumed_next:
                validated.append(args[idx + 1])
                idx += 2
            else:
                idx += 1
            continue

        _validate_positional_operand(
            arg, spec.positional_kind, False, cwd_path, base_dir
        )
        validated.append(arg)
        idx += 1

    return validated


def _validate_cwd(cwd: str) -> tuple[Path, str]:
    """Resolve and validate that *cwd* is within the configured base directory.

    Mirrors ``file_ops._validate_path``: the sandbox root
    (``AGENTIC_FILE_BASE_DIR``) is read at call time via ``get_settings()``
    rather than captured at import, so a dynamic config change or
    ``monkeypatch`` of the environment is honoured by every subsequent
    validation.

    When ``AGENTIC_FILE_BASE_DIR`` is not set or empty, this function raises a
    ``ValueError`` so that every git tool fails closed. Operators must set the
    environment variable to a directory that agents are permitted to run git
    commands in.

    Raises:
        ValueError: If ``AGENTIC_FILE_BASE_DIR`` is unset/empty, or ``cwd``
            escapes the configured base directory.
    """
    file_base_dir = get_settings().agentic_file_base_dir
    if not file_base_dir:
        raise ValueError(
            "AGENTIC_FILE_BASE_DIR must be set to use git tools. "
            "Set it to the directory agents are allowed to read and write."
        )
    resolved: Path = ensure_within_base(cwd, file_base_dir)
    return resolved, file_base_dir


async def _run_git_command(
    command: str, args: list[str] | None = None, cwd: str = "."
) -> ToolResult:
    """Run one allowlisted git subcommand and return a ``ToolResult``.

    Shared by ``GitTool`` / ``GitStatusTool`` / ``GitDiffTool`` so the
    convenience wrappers reuse this logic WITHOUT calling another
    ``BaseTool``'s ``execute`` — post-ADR-047 that would re-enter the
    structural approval gate (a latent double-consult if ``GitTool`` is ever
    gated).
    """
    try:
        # Validate command
        if command not in _COMMAND_SPECS:
            return ToolResult(
                success=False,
                error=(
                    f"Command '{command}' not allowed. "
                    f"Allowed: {', '.join(sorted(_COMMAND_SPECS))}"
                ),
            )

        # Containment check: reject a cwd outside the configured sandbox
        # root before any subprocess runs (ARP#2). The validated, resolved
        # path is the one executed against, so the checked path and the
        # subprocess cwd cannot diverge.
        try:
            cwd_path, base_dir = _validate_cwd(cwd)
        except ValueError as e:
            return ToolResult(success=False, error=str(e))

        # Validate flags against per-subcommand allowlist and ensure all
        # positional path operands remain within AGENTIC_FILE_BASE_DIR.
        raw_args = list(args) if args else []
        try:
            validated_args = _validate_git_args(command, raw_args, cwd_path, base_dir)
        except ValueError as e:
            return ToolResult(success=False, error=str(e))

        # Verify working directory exists
        if not cwd_path.exists():
            return ToolResult(
                success=False, error=f"Working directory does not exist: {cwd}"
            )

        # Build command
        cmd_list = ["git", command, *validated_args]

        # Execute git command
        process = await asyncio.create_subprocess_exec(
            *cmd_list,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(cwd_path),
            env=minimal_subprocess_env(),
        )

        stdout, stderr = await process.communicate()

        if process.returncode != 0:
            return ToolResult(
                success=False,
                error=f"Git command failed (exit {process.returncode}): {stderr.decode('utf-8', errors='replace')}",
                metadata={
                    "command": command,
                    "args": args or [],
                    "exit_code": process.returncode,
                },
            )

        return ToolResult(
            success=True,
            data={
                "output": stdout.decode("utf-8", errors="replace"),
                "command": command,
                "args": args or [],
            },
            metadata={
                "exit_code": process.returncode,
                "cwd": cwd,
            },
        )
    except Exception as e:
        return ToolResult(success=False, error=f"Failed to execute git command: {e!s}")


class GitTool(BaseTool):
    """Execute git operations (status, diff, commit, log)."""

    @property
    def name(self) -> str:
        return "git"

    @property
    def description(self) -> str:
        return (
            "General-purpose git runner: pass a `command` plus an `args` list "
            "and optional `cwd`. ALLOWLISTED commands only — status, diff, log, "
            "add, commit, branch, show, rev-parse; any other command (push, "
            "checkout, reset, …) is rejected, so this cannot mutate remotes or "
            "rewrite history. `args` are validated against per-subcommand flag "
            "allowlists and sandbox path containment before execution "
            "(e.g. command='log', args=['--oneline','-n','5']). Returns raw "
            "stdout; a nonzero exit is surfaced as success=False with stderr. "
            "Edge cases: a missing `cwd` fails fast. PREFER the `git_status` / "
            "`git_diff` convenience wrappers for those two common reads; reach "
            "for this generic tool when you need log, add, commit, branch, "
            "show, or rev-parse, or need to pass custom flags."
        )

    @property
    def parameters(self) -> dict[str, Any]:
        return {
            "command": {
                "type": "string",
                "description": "Git command to execute (status, diff, log, add, commit)",
                "required": True,
            },
            "args": {
                "type": "array",
                "description": "Arguments for the git command",
                "required": False,
                "default": [],
            },
            "cwd": {
                "type": "string",
                "description": "Working directory for git command",
                "required": False,
                "default": ".",
            },
        }

    @property
    def examples(self) -> list[str]:
        return [
            "git(command='status') → Show working tree status",
            "git(command='diff', args=['HEAD']) → Show changes since HEAD",
            "git(command='log', args=['--oneline', '-n', '5']) → Show last 5 commits",
            "git(command='add', args=['file.txt']) → Stage file.txt",
            "git(command='commit', args=['-m', 'commit message']) → Create commit",
        ]

    async def execute(
        self, command: str, args: list[str] | None = None, cwd: str = "."
    ) -> ToolResult:
        """Execute git command."""
        return await _run_git_command(command, args, cwd)


class GitStatusTool(BaseTool):
    """Convenience wrapper for git status."""

    @property
    def name(self) -> str:
        return "git_status"

    @property
    def description(self) -> str:
        return (
            "Report the git working-tree status for `cwd`: which files are "
            "staged, modified, or untracked. Set `short=True` for the compact "
            "`--short` porcelain-style listing, else the verbose human format. "
            "Read-only convenience wrapper over `git status` (no other git "
            "subcommands). PREFER `git_status` to answer 'what has changed?' "
            "BEFORE staging or committing; prefer `git_diff` to see the actual "
            "line-level changes, or the generic `git` tool for "
            "log/add/commit/branch."
        )

    @property
    def parameters(self) -> dict[str, Any]:
        return {
            "cwd": {
                "type": "string",
                "description": "Working directory",
                "required": False,
                "default": ".",
            },
            "short": {
                "type": "boolean",
                "description": "Use short format",
                "required": False,
                "default": False,
            },
        }

    async def execute(self, cwd: str = ".", short: bool = False) -> ToolResult:
        """Execute git status."""
        args = ["--short"] if short else []
        return await _run_git_command("status", args, cwd)


class GitDiffTool(BaseTool):
    """Convenience wrapper for git diff."""

    @property
    def name(self) -> str:
        return "git_diff"

    @property
    def description(self) -> str:
        return (
            "Show the line-level git diff for `cwd`. With no args, diffs the "
            "working tree against the index (unstaged edits). Set `cached=True` "
            "for staged-vs-HEAD (what a commit would capture), or pass `ref` "
            "(e.g. 'HEAD', a branch, or a commit sha) to diff against that "
            "reference. Read-only convenience wrapper over `git diff`. PREFER "
            "`git_diff` to inspect WHAT changed line by line; prefer "
            "`git_status` first for the high-level list of changed files, or "
            "the generic `git` tool for log/show/commit."
        )

    @property
    def parameters(self) -> dict[str, Any]:
        return {
            "ref": {
                "type": "string",
                "description": "Reference to diff against (e.g., HEAD, branch name)",
                "required": False,
                "default": None,
            },
            "cached": {
                "type": "boolean",
                "description": "Show staged changes",
                "required": False,
                "default": False,
            },
            "cwd": {
                "type": "string",
                "description": "Working directory",
                "required": False,
                "default": ".",
            },
        }

    async def execute(
        self, ref: str | None = None, cached: bool = False, cwd: str = "."
    ) -> ToolResult:
        """Execute git diff."""
        args: list[str] = []
        if cached:
            args.append("--cached")
        if ref is not None and ref != "":
            try:
                validated_ref = _validate_git_ref(ref)
            except ValueError as e:
                return ToolResult(success=False, error=str(e))
            args.append(validated_ref)
        args.append("--")
        return await _run_git_command("diff", args, cwd)
