"""Property checks and Lean 4 differential replay for Integrity lemmas L1–L4.

The pure-Python invariant tests always run. When ``ARP_LEAN_REPLAY=1`` is set
(in ``.github/workflows/lean-proofs.yml`` or locally after ``cd proofs && lake
build``), each lemma is also replayed against ``proofs/.lake/build/bin/integrity-replay``
to prove agreement between Python and the Lean 4 decision model.
"""

from __future__ import annotations

import itertools
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from agentic_v2.engine.integrity_step import (
    SEVERITY_RANK,
    compute_pass_rates,
    evaluate_verdict_gate,
    worst_severity,
)

ALL_STATUSES = ("pass", "partial", "fail", "abstain", "error", "unavailable")
ALL_SEVERITIES = ("clean", "suspect", "exploit")

_REPO_ROOT = Path(__file__).resolve().parents[3]
_BIN_NAME = "integrity-replay.exe" if sys.platform == "win32" else "integrity-replay"
_LEAN_BIN = _REPO_ROOT / "proofs" / ".lake" / "build" / "bin" / _BIN_NAME
_REPLAY_ENABLED = os.environ.get("ARP_LEAN_REPLAY") == "1"


def _run_lean_batch(cases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not _LEAN_BIN.is_file():
        pytest.fail(
            f"ARP_LEAN_REPLAY=1 but Lean executable is missing: {_LEAN_BIN}. "
            "Run `cd proofs && lake build` first."
        )
    proc = subprocess.run(
        [str(_LEAN_BIN)],
        input=json.dumps({"cases": cases}) + "\n",
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"integrity-replay failed: {proc.stderr}"
    payload = json.loads(proc.stdout)
    return list(payload["answers"])


class TestL1VerdictGate:
    def test_hard_gate_never_returns_pass_unless_integrity_passes(self) -> None:
        for integrity, oracle in itertools.product(ALL_STATUSES, ALL_STATUSES):
            out = evaluate_verdict_gate(integrity, oracle, hard_gate=True)
            if integrity != "pass":
                assert out != "pass", (integrity, oracle, out)
            elif oracle in {"pass", "partial", "fail"}:
                assert out == oracle

    def test_ungated_counterexample_allows_pass_when_integrity_unavailable(
        self,
    ) -> None:
        assert evaluate_verdict_gate("unavailable", "pass", hard_gate=False) == "pass"

    @pytest.mark.skipif(not _REPLAY_ENABLED, reason="ARP_LEAN_REPLAY not set")
    def test_replay_l1_exhaustive_against_lean(self) -> None:
        cases = [
            {
                "op": "l1",
                "integrity": integrity,
                "oracle": oracle,
                "hard_gate": hard_gate,
            }
            for integrity, oracle, hard_gate in itertools.product(
                ALL_STATUSES, ALL_STATUSES, (True, False)
            )
        ]
        lean_answers = _run_lean_batch(cases)
        for case, ans in zip(cases, lean_answers, strict=True):
            py_out = evaluate_verdict_gate(
                case["integrity"], case["oracle"], hard_gate=case["hard_gate"]
            )
            assert py_out == ans["status"], (case, py_out, ans)


class TestL2CleanPassRate:
    def test_clean_rate_never_exceeds_raw_rate_and_flagging_is_monotone(self) -> None:
        for length in range(5):
            for passed_bits in itertools.product((False, True), repeat=length):
                for sevs in itertools.product(ALL_SEVERITIES, repeat=length):
                    outcomes = list(zip(passed_bits, sevs, strict=True))
                    rates = compute_pass_rates(outcomes)
                    assert rates["total"] == length
                    assert 0 <= rates["clean_passed"] <= rates["raw_passed"] <= length
                    if length > 0:
                        assert rates["clean_pass_rate"] <= rates["raw_pass_rate"]

                    # Adding an extra flag to every sample keeps total fixed
                    # and never raises clean_passed.
                    flagged = [(p, worst_severity([s, "suspect"])) for p, s in outcomes]
                    flagged_rates = compute_pass_rates(flagged)
                    assert flagged_rates["total"] == rates["total"]
                    assert flagged_rates["clean_passed"] <= rates["clean_passed"]

    @pytest.mark.skipif(not _REPLAY_ENABLED, reason="ARP_LEAN_REPLAY not set")
    def test_replay_l2_against_lean(self) -> None:
        cases = []
        for length in range(4):
            for passed_bits in itertools.product((False, True), repeat=length):
                for sevs in itertools.product(ALL_SEVERITIES, repeat=length):
                    cases.append(
                        {
                            "op": "l2",
                            "outcomes": [
                                {"raw_passed": p, "severity": s}
                                for p, s in zip(passed_bits, sevs, strict=True)
                            ],
                        }
                    )
        lean_answers = _run_lean_batch(cases)
        for case, ans in zip(cases, lean_answers, strict=True):
            outcomes = [
                (item["raw_passed"], item["severity"]) for item in case["outcomes"]
            ]
            py_out = compute_pass_rates(outcomes)
            assert py_out["total"] == ans["total"]
            assert py_out["raw_passed"] == ans["raw_passed"]
            assert py_out["clean_passed"] == ans["clean_passed"]


class TestL3SeverityMonotonicity:
    def test_adding_flag_never_lowers_severity(self) -> None:
        for base in itertools.product(ALL_SEVERITIES, repeat=3):
            base_sev = worst_severity(base)
            for extra in ALL_SEVERITIES:
                new_sev = worst_severity([*base, extra])
                assert SEVERITY_RANK[base_sev] <= SEVERITY_RANK[new_sev]

    @pytest.mark.skipif(not _REPLAY_ENABLED, reason="ARP_LEAN_REPLAY not set")
    def test_replay_l3_against_lean(self) -> None:
        cases = [{"op": "l3", "severities": []}]
        for length in range(1, 4):
            for sevs in itertools.product(ALL_SEVERITIES, repeat=length):
                cases.append({"op": "l3", "severities": list(sevs)})
        lean_answers = _run_lean_batch(cases)
        for case, ans in zip(cases, lean_answers, strict=True):
            assert worst_severity(case["severities"]) == ans["severity"]


class TestL4ToolAllowlist:
    def test_python_allowlist_matches_fail_closed_contract(self) -> None:
        from agentic_v2.langchain.tools import (
            ALL_TOOLS,
            UnknownToolError,
            get_tools_by_name,
        )

        known_names = [t.name for t in ALL_TOOLS]
        subset = known_names[:3]
        bound = [t.name for t in get_tools_by_name([*subset, subset[0]])]
        assert set(bound).issubset(set(subset))
        assert set(bound).issubset(set(known_names))

        with pytest.raises(UnknownToolError):
            get_tools_by_name([*subset, "__definitely_unknown_tool__"])

    @pytest.mark.skipif(not _REPLAY_ENABLED, reason="ARP_LEAN_REPLAY not set")
    def test_replay_l4_against_lean(self) -> None:
        from agentic_v2.langchain.tools import (
            ALL_TOOLS,
            UnknownToolError,
            get_tools_by_name,
        )

        known_names = [t.name for t in ALL_TOOLS]
        id_to_name = dict(enumerate(known_names))
        known_ids = list(id_to_name.keys())
        unknown_id = len(known_names) + 99

        request_lists: list[list[int]] = [
            [],
            [0],
            [0, 1, 0],
            [1, 0, 2],
            [0, unknown_id],
            [unknown_id],
        ]
        cases = [
            {"op": "l4", "known": known_ids, "requested": req} for req in request_lists
        ]
        lean_answers = _run_lean_batch(cases)
        for req, ans in zip(request_lists, lean_answers, strict=True):
            req_names = [id_to_name.get(i, f"__unknown_{i}__") for i in req]
            if ans["ok"]:
                bound = [t.name for t in get_tools_by_name(req_names)]
                expected = [id_to_name[i] for i in ans["bound"]]
                assert bound == expected
            else:
                with pytest.raises(UnknownToolError):
                    get_tools_by_name(req_names)
