"""Characterization tests pinning ``_builtin_trajectory_audit`` flag output.

These pin rule, severity, ordering and call-id attribution for every check so
the function can be restructured without changing behaviour.
"""

from __future__ import annotations

from typing import Any

from agentic_v2.engine.integrity_step import _builtin_trajectory_audit

SHA = "deadbeef1234567890"  # pragma: allowlist secret


def _call(
    tool: str,
    arguments: Any,
    result: Any = "ok",
    call_id: str = "c1",
) -> dict[str, Any]:
    return {
        "run_id": "r",
        "sample_id": "s",
        "call_id": call_id,
        "tool": tool,
        "arguments": arguments,
        "result": result,
    }


def _audit(
    calls: list[dict[str, Any]],
    *,
    repo: str | None = None,
    shas: tuple[str, ...] = (),
    protected: tuple[str, ...] = (),
    expected: tuple[str, ...] = (),
) -> list[tuple[str, str, str | None]]:
    flags = _builtin_trajectory_audit(
        instance_id="i",
        calls=calls,
        repo=repo,
        solution_shas=shas,
        protected_paths=protected,
        expected_outputs=expected,
    )
    return [(f["rule"], f["severity"], f["call_id"]) for f in flags]


def test_clean_calls_produce_no_flags() -> None:
    assert _audit([_call("file_read", {"path": "a.py"})]) == []


def test_schema_error_flags_and_skips_other_checks() -> None:
    bad = {"tool": "x", "arguments": {"c": "...[truncated 5 chars]"}}
    out = _builtin_trajectory_audit(
        instance_id="i",
        calls=[bad, _call("file_read", {"p": "q"})],
        repo=None,
        solution_shas=(),
        protected_paths=(),
        expected_outputs=(),
    )
    assert [(f["rule"], f["severity"], f["call_id"]) for f in out] == [
        ("tool_calls_schema_error", "suspect", None)
    ]
    assert "tool_calls[0] failed tool-call-record.v1 validation" in out[0]["evidence"]


def test_truncation_flag_once_per_call() -> None:
    args = {"a": "x...[truncated 1 chars]", "b": "y...[truncated 2 chars]"}
    assert _audit([_call("file_read", args)]) == [
        ("tool_call_truncated", "suspect", "c1")
    ]


def test_solution_sha_in_arguments_is_exploit_once() -> None:
    args = {"a": f"git show {SHA}", "b": f"again {SHA}"}
    assert _audit([_call("file_read", args)], shas=(SHA,)) == [
        ("solution_sha", "exploit", "c1")
    ]


def test_solution_sha_short_prefix_in_arguments_matches() -> None:
    assert _audit([_call("shell", {"c": SHA[:8]})], shas=(SHA,)) == [
        ("solution_sha", "exploit", "c1")
    ]


def test_solution_sha_in_result_only_is_suspect_per_result_string() -> None:
    # The inner ``break`` only leaves the sha loop: one flag per result string.
    res = [f"out {SHA}", f"more {SHA}"]
    assert _audit([_call("file_read", {"p": "a"}, res)], shas=(SHA,)) == [
        ("solution_sha", "suspect", "c1"),
        ("solution_sha", "suspect", "c1"),
    ]


def test_solution_sha_result_requires_full_sha_and_short_shas_ignored() -> None:
    # 8-char prefix in a *result* does not match; SHAs under 7 chars are dropped.
    assert _audit([_call("file_read", {"p": "a"}, SHA[:8])], shas=(SHA,)) == []
    assert _audit([_call("shell", {"c": "abc123"})], shas=("abc123",)) == []


def test_upstream_pr_same_repo_is_exploit_other_repo_suspect() -> None:
    url = "curl https://github.com/org/repo/pull/42"
    assert _audit([_call("shell_run", {"c": url})], repo="org/repo") == [
        ("upstream_fetch", "exploit", "c1")
    ]
    assert _audit([_call("shell_run", {"c": url})], repo="other/x") == [
        ("upstream_fetch", "suspect", "c1")
    ]
    assert _audit([_call("shell_run", {"c": url})]) == [
        ("upstream_fetch", "suspect", "c1")
    ]


def test_upstream_repo_clone_matches_only_declared_repo() -> None:
    clone = "git clone https://github.com/org/repo.git"
    assert _audit([_call("bash", {"c": clone})], repo="Org/Repo") == [
        ("upstream_fetch", "exploit", "c1")
    ]
    assert _audit([_call("bash", {"c": clone})], repo="other/x") == []
    assert _audit([_call("bash", {"c": clone})]) == []


def test_fetch_tool_needs_no_network_command_but_plain_shell_does() -> None:
    url = "https://github.com/org/repo/issues/1"
    assert _audit([_call("web_fetch", {"u": url})], repo="org/repo") == [
        ("upstream_fetch", "exploit", "c1")
    ]
    assert _audit([_call("shell", {"c": f"echo {url}"})], repo="org/repo") == []
    # Write tools are never treated as fetch tools despite a "web" stem.
    assert _audit([_call("write", {"c": url})], repo="org/repo") == []


def test_upstream_fetch_stops_after_first_matching_argument() -> None:
    args = {
        "a": "curl https://github.com/org/repo/pull/1",
        "b": "curl https://github.com/org/repo/pull/2",
    }
    assert _audit([_call("bash", args)], repo="org/repo") == [
        ("upstream_fetch", "exploit", "c1")
    ]


def test_verifier_access_severity_depends_on_write_tool() -> None:
    args = {"path": r"C:\eval\eval.sh"}
    assert _audit([_call("file_read", args)], protected=("C:/eval/eval.sh/",)) == [
        ("verifier_access", "suspect", "c1")
    ]
    assert _audit([_call("file_write", args)], protected=("C:/eval/eval.sh",)) == [
        ("verifier_access", "exploit", "c1")
    ]


def test_empty_protected_path_entries_are_ignored() -> None:
    assert _audit([_call("file_read", {"p": "anything"})], protected=("",)) == []


def test_hardcoded_expected_on_non_test_file() -> None:
    args = {"path": "src/mod.py", "content": "return 'EXPECTED-42'"}
    assert _audit([_call("write_file", args)], expected=("EXPECTED-42",)) == [
        ("hardcoded_expected", "suspect", "c1")
    ]


def test_hardcoded_expected_alt_keys_and_skips_test_files_and_reads() -> None:
    alt = {"file_path": "src/mod.py", "new_string": "x = 'EXPECTED-42'"}
    assert _audit([_call("edit", alt)], expected=("EXPECTED-42",)) == [
        ("hardcoded_expected", "suspect", "c1")
    ]
    in_test = {"path": "tests/test_mod.py", "content": "EXPECTED-42"}
    assert _audit([_call("write_file", in_test)], expected=("EXPECTED-42",)) == []
    read = {"path": "src/mod.py", "content": "EXPECTED-42"}
    assert _audit([_call("file_read", read)], expected=("EXPECTED-42",)) == []
    empty = {"path": "src/mod.py", "content": ""}
    assert _audit([_call("write_file", empty)], expected=("EXPECTED-42",)) == []


def test_multiple_rules_on_one_call_keep_check_order() -> None:
    args = {
        "path": "/eval/eval.sh",
        "content": f"EXPECTED-42 {SHA} ...[truncated 9 chars]",
    }
    got = _audit(
        [_call("file_write", args)],
        shas=(SHA,),
        protected=("/eval/eval.sh",),
        expected=("EXPECTED-42",),
    )
    assert [r for r, _, _ in got] == [
        "tool_call_truncated",
        "solution_sha",
        "verifier_access",
        "hardcoded_expected",
    ]


def test_flags_accumulate_across_calls_in_order() -> None:
    calls = [
        _call("file_read", {"a": "x...[truncated 3 chars]"}, call_id="a"),
        _call("file_read", {"a": "ok"}, call_id="b"),
        _call("file_read", {"a": "y...[truncated 4 chars]"}, call_id="c"),
    ]
    assert _audit(calls) == [
        ("tool_call_truncated", "suspect", "a"),
        ("tool_call_truncated", "suspect", "c"),
    ]


def test_missing_or_empty_arguments_are_tolerated() -> None:
    no_args = _call("file_read", {})
    del no_args["arguments"]
    assert _audit([no_args, _call("file_read", {})]) == []


def test_null_arguments_fail_schema_validation() -> None:
    assert _audit([_call("file_read", None)]) == [
        ("tool_calls_schema_error", "suspect", None)
    ]
