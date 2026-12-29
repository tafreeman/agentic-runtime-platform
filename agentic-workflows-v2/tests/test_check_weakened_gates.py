"""Tests for ``scripts/check_weakened_gates.py`` against real temporary git repos."""

from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest
import yaml

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_weakened_gates.py"

PYPROJECT = "[tool.coverage.report]\nfail_under = {}\n"
VITEST = """export default defineConfig({{
  test: {{
    exclude: ["e2e/**", "node_modules/**"],
    coverage: {{
      // thresholds: {{ lines: 99 }}
      thresholds: {{ lines: 60, branches: {} }},
    }},
  }},
}});
"""
VITEST_PATH = "agentic-workflows-v2/ui/vitest.config.ts"
CI_PATH = ".github/workflows/ci.yml"
SKIP = '@pytest.mark.skip(reason="flaky")'


@dataclass
class Result:
    code: int
    out: str
    err: str
    outputs: str


class Repo:
    """A throwaway git repository with helpers to commit and run the check."""

    def __init__(self, root: Path) -> None:
        self.root = root / "repo"
        self.root.mkdir()
        self.output_file = root / "github_output"
        self.env = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith(("GIT_", "GITHUB_")) and key != "PR_BODY"
        }
        self.env["GIT_CONFIG_GLOBAL"] = os.devnull
        self.env["GIT_CONFIG_NOSYSTEM"] = "1"
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.invalid")

    def git(self, *args: str) -> str:
        done = subprocess.run(
            ["git", *args],
            cwd=self.root,
            env=self.env,
            check=True,
            capture_output=True,
            text=True,
        )
        return done.stdout.strip()

    def commit(self, files: dict[str, str | None]) -> str:
        """Write (or delete, for ``None``) *files* and return the commit SHA."""
        for name, content in files.items():
            path = self.root / name
            if content is None:
                path.unlink()
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8", newline="\n")
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", "change")
        return self.git("rev-parse", "HEAD")

    def check(self, base: str, head: str, body: str | None = None) -> Result:
        env = dict(self.env, GITHUB_OUTPUT=str(self.output_file))
        env["PYTHONIOENCODING"] = "cp1252"
        if body is not None:
            env["PR_BODY"] = body
        self.output_file.write_text("", encoding="utf-8")
        done = subprocess.run(
            [sys.executable, str(SCRIPT), "--base", base, "--head", head],
            cwd=self.root,
            env=env,
            check=False,
            capture_output=True,
        )
        return Result(
            done.returncode,
            done.stdout.decode("cp1252"),
            done.stderr.decode("cp1252", errors="replace"),
            self.output_file.read_text(encoding="utf-8"),
        )

    def run_change(
        self, before: dict[str, str | None], after: dict[str, str | None]
    ) -> Result:
        return self.check(self.commit(before), self.commit(after))


@pytest.fixture
def repo(tmp_path: Path) -> Repo:
    return Repo(tmp_path)


def assert_flagged(result: Result, *needles: str) -> None:
    assert result.code == 0, result.err
    assert "weakened=true" in result.outputs
    for needle in needles:
        assert needle in result.out


def assert_clean(result: Result) -> None:
    assert result.code == 0, result.err
    assert "weakened=false" in result.outputs, result.out


@pytest.mark.parametrize(
    ("path", "template"),
    [("pkg/pyproject.toml", PYPROJECT), (VITEST_PATH, VITEST)],
)
def test_floor_lowered_is_flagged_and_raised_is_not(
    repo: Repo, path: str, template: str
) -> None:
    high = repo.commit({path: template.format(80)})
    low = repo.commit({path: template.format(56)})
    raised = repo.commit({path: template.format(90)})
    assert_flagged(repo.check(high, low), "coverage floor lowered", path)
    assert_clean(repo.check(low, raised))


@pytest.mark.parametrize("after", ["[tool.coverage.report]\n", None])
def test_fail_under_removed_is_flagged(repo: Repo, after: str | None) -> None:
    result = repo.run_change(
        {"pyproject.toml": PYPROJECT.format(80)}, {"pyproject.toml": after}
    )
    assert_flagged(result, "coverage floor removed")


def test_vitest_thresholds_removed_is_flagged(repo: Repo) -> None:
    result = repo.run_change(
        {VITEST_PATH: VITEST.format(56)}, {VITEST_PATH: "export default {};\n"}
    )
    assert_flagged(result, "coverage floor removed", "branches")


@pytest.mark.parametrize("flag", ["--cov-fail-under", "--fail-under"])
def test_workflow_floor_lowered_is_flagged(repo: Repo, flag: str) -> None:
    result = repo.run_change(
        {CI_PATH: f"run: coverage {flag}=80\n"},
        {CI_PATH: f"run: coverage {flag}=70\n"},
    )
    assert_flagged(result, "coverage floor lowered", flag)


def test_workflow_floor_commented_out_is_flagged(repo: Repo) -> None:
    result = repo.run_change(
        {CI_PATH: "run: coverage report --fail-under=80\n"},
        {CI_PATH: "# run: coverage report --fail-under=80\n"},
    )
    assert_flagged(result, "coverage floor removed")


@pytest.mark.parametrize(
    ("path", "line"),
    [
        ("tests/test_a.py", SKIP),
        ("tests/test_a.py", "@pytest.mark.skipif(True, reason='x')"),
        ("tests/test_a.py", "@pytest.mark.xfail"),
        ("tests/test_a.py", "    pytest.skip('later')"),
        ("ui/src/__tests__/a.test.tsx", "it.skip('x', () => {});"),
        ("ui/e2e/a.spec.ts", "test.describe.only('x', () => {});"),
    ],
)
def test_new_skip_is_flagged(repo: Repo, path: str, line: str) -> None:
    result = repo.run_change({path: "x\n"}, {path: f"x\n{line}\n"})
    assert_flagged(result, "new skip", path)


@pytest.mark.parametrize(
    "line",
    ["--ignore=tests/slow", "--deselect tests/test_a.py::test_x", '-k "not test_x"'],
)
def test_new_workflow_deselection_is_flagged(repo: Repo, line: str) -> None:
    result = repo.run_change(
        {CI_PATH: "run: pytest\n"}, {CI_PATH: f"run: pytest {line}\n"}
    )
    assert_flagged(result, "new skip")


def test_moved_skip_is_not_flagged(repo: Repo) -> None:
    result = repo.run_change(
        {"tests/test_a.py": f"{SKIP}\ndef test_x(): ...\n", "tests/test_b.py": "\n"},
        {"tests/test_a.py": "\n", "tests/test_b.py": f"    {SKIP}\n"},
    )
    assert_clean(result)


def test_skip_added_twice_after_one_removal_is_flagged(repo: Repo) -> None:
    result = repo.run_change(
        {"tests/test_a.py": f"{SKIP}\n", "tests/test_b.py": "\n"},
        {"tests/test_a.py": "\n", "tests/test_b.py": f"{SKIP}\n{SKIP}\n"},
    )
    assert_flagged(result, "new skip")


def test_skip_outside_tests_is_not_flagged(repo: Repo) -> None:
    result = repo.run_change({"src/a.py": "\n"}, {"src/a.py": "pytest.skip('x')\n"})
    assert_clean(result)


@pytest.mark.parametrize(
    "path",
    [
        CI_PATH,
        ".github/actions/setup/action.yml",
        "agentic-workflows-v2/scripts/check_weakened_gates.py",
        "agentic-workflows-v2/scripts/check_suppression_ratchet.py",
    ],
)
def test_guarded_file_edit_is_flagged(repo: Repo, path: str) -> None:
    result = repo.run_change({path: "a\n"}, {path: "b\n"})
    assert_flagged(result, path)


def test_only_changes_on_the_head_side_count(repo: Repo) -> None:
    repo.commit({"README.md": "a\n"})
    repo.git("checkout", "-q", "-b", "feature")
    head = repo.commit({"README.md": "b\n"})
    repo.git("checkout", "-q", "main")
    base = repo.commit({CI_PATH: "on: push\n"})
    assert_clean(repo.check(base, head))


def test_non_ascii_path_and_content_do_not_crash(repo: Repo) -> None:
    path = "tests/test_caf\u00e9_\u65e5\u672c.py"
    result = repo.run_change({path: "x\n"}, {path: f"x\n{SKIP}  # \u65e5\u672c\n"})
    assert_flagged(result, "new skip")


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("Intro\r\nCheck change reason: flaky upstream\r\n", "true"),
        ("Check change reason:\nnext line", "false"),
        ("Check change reason:   \r\n", "false"),
        ("<!--\nCheck change reason: placeholder\n-->", "false"),
        ("no reason here", "false"),
        (None, "false"),
    ],
)
def test_reason_line(repo: Repo, body: str | None, expected: str) -> None:
    sha = repo.commit({"README.md": "a\n"})
    result = repo.check(sha, sha, body)
    assert result.code == 0, result.err
    assert f"has_reason={expected}" in result.outputs


def test_git_failure_exits_non_zero(repo: Repo) -> None:
    sha = repo.commit({"README.md": "a\n"})
    result = repo.check("no-such-ref", sha)
    assert result.code != 0
    assert "weakened=" not in result.outputs
    assert "nothing weakened" not in result.out.lower()


WORKFLOW = Path(__file__).resolve().parents[2] / ".github/workflows/check-weakening.yml"


def test_workflow_runs_only_trusted_code() -> None:
    """The script that judges a PR comes from the base, not from the PR."""
    text = WORKFLOW.read_text(encoding="utf-8")
    workflow = yaml.safe_load(text)

    # pull_request_target is blocked by default on public repositories, so
    # this workflow uses pull_request and pins checkout to the base SHA.
    assert list(workflow[True]) == ["pull_request"]  # YAML 1.1 "on"

    steps = workflow["jobs"]["check"]["steps"]
    checkouts = [
        step for step in steps if step.get("uses", "").startswith("actions/checkout@")
    ]
    # Base SHA: the trusted script is checked out, never the PR's files.
    assert [step["with"].get("ref") for step in checkouts] == [
        "${{ github.event.pull_request.base.sha }}"
    ]

    run = "\n".join(step.get("run", "") for step in steps)
    assert "git checkout" not in run
    assert "git show" not in run
    assert 'python3 -I "${SCRIPT}"' in run
    assert "refs/pull/${PR_NUMBER}/head" in run
