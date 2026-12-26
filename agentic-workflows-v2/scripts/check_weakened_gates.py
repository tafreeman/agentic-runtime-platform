"""Report changes between two git refs that weaken a CI check.

Flags, for the diff ``base...head``:

- a coverage floor lowered or removed (``fail_under`` in a ``pyproject.toml``,
  ``--cov-fail-under`` / ``--fail-under`` in workflows, vitest thresholds);
- a new test skip or deselection (a line moved within the diff does not count);
- any edit to workflows, composite actions, this script or the suppression
  ratchet.

It also reports whether the PR body (env ``PR_BODY``) has a
``Check change reason:`` line. With ``GITHUB_OUTPUT`` set it writes
``weakened=true|false`` and ``has_reason=true|false``.

The exit code is 0 whenever the comparison ran, whatever it found, and
non-zero when it could not run. Standard library only.

Usage:
    python scripts/check_weakened_gates.py --base <ref> --head <ref>
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tomllib
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import PurePosixPath

VITEST_CONFIG = "agentic-workflows-v2/ui/vitest.config.ts"
CI_DIRS = (".github/workflows/", ".github/actions/")
GUARDED_SCRIPTS = (
    "agentic-workflows-v2/scripts/check_weakened_gates.py",
    "agentic-workflows-v2/scripts/check_suppression_ratchet.py",
)

WORKFLOW_FLOOR = re.compile(r"(--(?:cov-)?fail-under)(?:=|[ \t]+)[\"']?(\d+(?:\.\d+)?)")
THRESHOLDS_START = re.compile(r"\bthresholds\s*:\s*\{")
THRESHOLD = re.compile(
    r"\b(lines|statements|functions|branches)[\"']?\s*:\s*(\d+(?:\.\d+)?)"
)
PY_SKIP = re.compile(r"\bpytest\.mark\.(?:skip|skipif|xfail)\b|\bpytest\.skip\(")
TS_SKIP = re.compile(r"\b(?:it|test|describe)(?:\.\w+)*\.(?:skip|only)\b")
WORKFLOW_SKIP = re.compile(r"--ignore=|--deselect\b|(?<!\S)-k[ \t=]+[\"']?not\b")
REASON_LINE = re.compile(r"^Check change reason:[ \t]*\S", re.MULTILINE)
HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)

Floors = dict[str, list[float]]


class GateCheckError(RuntimeError):
    """The comparison could not be carried out."""


@dataclass(frozen=True)
class Change:
    """One changed path; *status* is git's ``A``, ``M``, ``D`` or ``T``."""

    status: str
    path: str


def git(*args: str) -> str:
    """Run git and return its stdout.

    Raises:
        GateCheckError: If git cannot be started or exits non-zero.
    """
    try:
        done = subprocess.run(["git", *args], capture_output=True, check=False)
    except OSError as err:
        raise GateCheckError(f"cannot run git: {err}") from err
    if done.returncode != 0:
        detail = done.stderr.decode("utf-8", errors="replace").strip()
        raise GateCheckError(f"git {' '.join(args)} failed: {detail}")
    return done.stdout.decode("utf-8", errors="replace")


def resolve_commit(ref: str) -> str:
    """Return the commit SHA that *ref* names."""
    return git("rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}").strip()


def list_changes(base: str, head: str) -> list[Change]:
    """List the paths that differ, with renames split into delete plus add."""
    fields = git("diff", "--name-status", "--no-renames", "-z", base, head).split("\0")
    return [
        Change(status, path)
        for status, path in zip(fields[0::2], fields[1::2], strict=False)
    ]


def changed_lines(base: str, head: str, path: str) -> tuple[list[str], list[str]]:
    """Return the ``(added, removed)`` lines of one file's diff."""
    # --text so that a .gitattributes entry cannot hide the content of a file.
    diff = git(
        "diff",
        "--no-color",
        "--no-ext-diff",
        "--no-textconv",
        "--no-renames",
        "--text",
        "--unified=0",
        base,
        head,
        "--",
        f":(top,literal){path}",
    )
    added: list[str] = []
    removed: list[str] = []
    in_hunk = False
    for line in diff.split("\n"):
        if line.startswith("@@"):
            in_hunk = True
        elif line.startswith("diff --git"):
            in_hunk = False
        elif in_hunk and line.startswith("+"):
            added.append(line[1:].strip())
        elif in_hunk and line.startswith("-"):
            removed.append(line[1:].strip())
    return added, removed


def is_workflow(path: str) -> bool:
    """Whether *path* is a workflow or composite action file."""
    return path.startswith(CI_DIRS)


def pyproject_floors(text: str) -> Floors:
    """Read ``[tool.coverage.report] fail_under`` from a ``pyproject.toml``."""
    try:
        config = tomllib.loads(text.removeprefix("\ufeff"))
        value = config.get("tool", {}).get("coverage", {}).get("report", {})
        floor = value.get("fail_under")
        return {} if floor is None else {"fail_under": [float(floor)]}
    except (tomllib.TOMLDecodeError, AttributeError, TypeError, ValueError) as err:
        raise GateCheckError(f"cannot read pyproject.toml: {err}") from err


def workflow_floors(text: str) -> Floors:
    """Read every coverage floor flag on the non-comment lines of a workflow."""
    floors: Floors = {}
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            continue
        for flag, value in WORKFLOW_FLOOR.findall(line):
            floors.setdefault(flag, []).append(float(value))
    return floors


def vitest_floors(text: str) -> Floors:
    """Read the numeric thresholds of the vitest coverage config."""
    code = re.sub(r"(?m)^\s*//.*$", "", text)
    floors: Floors = {}
    for start in THRESHOLDS_START.finditer(code):
        depth = 1
        end = start.end()
        while end < len(code) and depth:
            depth += {"{": 1, "}": -1}.get(code[end], 0)
            end += 1
        block = re.sub(
            r"//.*|(?<![\w*/\"'])/\*[\s\S]*?\*/", "", code[start.end() : end]
        )
        for key, value in THRESHOLD.findall(block):
            floors.setdefault(key, []).append(float(value))
    return floors


def floor_reader(path: str) -> Callable[[str], Floors] | None:
    """Return the floor parser for *path*, or ``None`` if it can hold no floor."""
    if PurePosixPath(path).name == "pyproject.toml":
        return pyproject_floors
    if is_workflow(path):
        return workflow_floors
    if path == VITEST_CONFIG:
        return vitest_floors
    return None


def compare_floors(path: str, before: Floors, after: Floors) -> list[str]:
    """Describe each floor in *before* that is lower or missing in *after*."""
    reasons: list[str] = []
    for name, old_values in before.items():
        old = sorted(old_values, reverse=True)
        new = sorted(after.get(name, []), reverse=True)
        reasons.extend(
            f"coverage floor lowered in {path}: {name} {was:g} -> {now:g}"
            for was, now in zip(old, new, strict=False)
            if now < was
        )
        reasons.extend(
            f"coverage floor removed in {path}: {name} {was:g}"
            for was in old[len(new) :]
        )
    return reasons


def floor_reasons(base: str, head: str, changes: list[Change]) -> list[str]:
    """Compare coverage floor values at *base* and *head*."""
    reasons: list[str] = []
    for change in changes:
        reader = floor_reader(change.path)
        if reader is None or change.status == "A":
            continue
        before = reader(git("show", f"{base}:{change.path}"))
        after = (
            {} if change.status == "D" else reader(git("show", f"{head}:{change.path}"))
        )
        reasons.extend(compare_floors(change.path, before, after))
    return reasons


def skip_pattern(path: str) -> tuple[re.Pattern[str], str] | None:
    """Return ``(skip regex, comment prefix)`` for a test or workflow file."""
    if is_workflow(path):
        return WORKFLOW_SKIP, "#"
    pure = PurePosixPath(path)
    name = pure.name
    if pure.suffix == ".py":
        is_test = (
            name.startswith("test_")
            or name.endswith("_test.py")
            or name == "conftest.py"
            or "tests" in pure.parts
        )
        return (PY_SKIP, "#") if is_test else None
    if pure.suffix in {".ts", ".tsx"}:
        is_test = (
            ".test." in name
            or ".spec." in name
            or bool({"__tests__", "e2e", "tests"} & set(pure.parts))
        )
        return (TS_SKIP, "//") if is_test else None
    return None


def skip_reasons(base: str, head: str, changes: list[Change]) -> list[str]:
    """Find added skips that are not matched by an identical removed line."""
    added_skips: list[tuple[str, str]] = []
    moved: Counter[str] = Counter()
    for change in changes:
        matcher = skip_pattern(change.path)
        if matcher is None:
            continue
        pattern, comment = matcher
        added, removed = changed_lines(base, head, change.path)
        moved.update(removed)
        added_skips.extend(
            (change.path, line)
            for line in added
            if not line.startswith(comment) and pattern.search(line)
        )
    reasons: list[str] = []
    for path, line in added_skips:
        if moved[line] > 0:
            moved[line] -= 1
        else:
            reasons.append(f"new skip in {path}: {line}")
    return reasons


def edit_reasons(changes: list[Change]) -> list[str]:
    """List edits to CI definitions and to the check scripts themselves."""
    return [
        f"CI definition or check script changed: {change.path}"
        for change in changes
        if is_workflow(change.path) or change.path in GUARDED_SCRIPTS
    ]


def find_reasons(base_ref: str, head_ref: str) -> list[str]:
    """Return every way the diff ``base_ref...head_ref`` weakens a check."""
    head = resolve_commit(head_ref)
    base = git("merge-base", resolve_commit(base_ref), head).strip()
    changes = list_changes(base, head)
    return [
        *floor_reasons(base, head, changes),
        *skip_reasons(base, head, changes),
        *edit_reasons(changes),
    ]


def has_reason_line(body: str) -> bool:
    """Whether *body* explains the change, ignoring HTML comments."""
    return REASON_LINE.search(HTML_COMMENT.sub("", body)) is not None


def printable(text: str) -> str:
    """Escape control characters so PR-controlled text stays on one line."""
    return "".join(c if c.isprintable() else repr(c)[1:-1] for c in text)


def main(argv: list[str] | None = None) -> int:
    """Run the check.

    Returns:
        0 if the comparison ran, 2 if it could not.
    """
    parser = argparse.ArgumentParser(description="Report weakened CI checks.")
    parser.add_argument("--base", required=True, help="base git ref")
    parser.add_argument("--head", required=True, help="head git ref")
    args = parser.parse_args(argv)

    # A Windows console encoding cannot print every path in the repository.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")

    try:
        reasons = find_reasons(args.base, args.head)
    except GateCheckError as err:
        print(f"ERROR: {err}", file=sys.stderr)
        return 2

    has_reason = has_reason_line(os.environ.get("PR_BODY", ""))
    if reasons:
        print("This change weakens or edits CI checks:")
        for reason in reasons:
            print(f"- {printable(reason)}")
    else:
        print("No weakened CI check found.")

    output_path = os.environ.get("GITHUB_OUTPUT")
    if output_path:
        with open(output_path, "a", encoding="utf-8") as handle:
            handle.write(f"weakened={str(bool(reasons)).lower()}\n")
            handle.write(f"has_reason={str(has_reason).lower()}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
