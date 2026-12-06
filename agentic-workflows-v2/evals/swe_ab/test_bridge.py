"""Unit tests for bridge.py's cost-lane preflight.

Run from the kit under **ARP's** venv, not EvalKit's -- ``bridge.py`` imports
``agentic_v2``, which EvalKit is forbidden to do (ADR-0001), so this cannot
share a pytest run with ``test_run_ab.py``:

    ../../../.venv/Scripts/python.exe -m pytest test_bridge.py -q
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

import pytest

KIT_ROOT = Path(__file__).resolve().parent
if str(KIT_ROOT) not in sys.path:
    sys.path.insert(0, str(KIT_ROOT))

import bridge

#: Curated ``cost_lane: free`` in model_registry.yaml, verified twice on
#: 2026-09-07 by live completions returning ``usage.cost == 0``. Deliberately
#: not a minimax ":free" id: both of those went from serving at zero cost to
#: delisted within ninety minutes that same day, which is why this constant
#: names a model and not just any id the provider advertises as free.
CURATED_FREE = "openrouter:cohere/north-mini-code:free"

#: The campaign's own model. Ollama Cloud is metered (ollama.com/pricing), so
#: this is curated ``paid`` and the ceiling must refuse it -- the single most
#: important case here, because the whole campaign ran on it believing
#: otherwise.
CAMPAIGN_MODEL = "ollama:deepseek-v4-flash:0731-cloud"


def test_curated_free_model_passes_under_the_ceiling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENTIC_MAX_COST_LANE", "free")

    bridge._require_model_within_cost_lane(CURATED_FREE)  # must not raise


def test_uncurated_model_is_refused_before_the_run_starts(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """cost_lane_for fails closed, so an uncurated id would be filtered out.

    The filter does not raise on its own -- the registry's local Ollama
    tail survives it -- so without this check the wave would run to
    completion on a different model and be rejected sample by sample
    afterwards.
    """
    monkeypatch.setenv("AGENTIC_MAX_COST_LANE", "free")

    with pytest.raises(SystemExit) as excinfo:
        bridge._require_model_within_cost_lane("ollama:not-curated:cloud")

    assert excinfo.value.code == 6
    message = capsys.readouterr().err
    assert "ollama:not-curated:cloud" in message
    assert "model_registry.yaml" in message


def test_paid_model_is_refused_under_a_free_ceiling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENTIC_MAX_COST_LANE", "free")

    with pytest.raises(SystemExit) as excinfo:
        bridge._require_model_within_cost_lane("anthropic:claude-haiku-4-5-20251001")

    assert excinfo.value.code == 6


def test_ollama_cloud_is_refused_because_it_is_metered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ollama Cloud bills per token; the ``-cloud`` suffix is not a free tier.

    This is the case the ceiling exists for and the one the campaign got
    wrong. It also cannot be caught by ``PAID_CREDENTIALS``: auth for this
    path lives in the local ollama daemon, not the environment, so blanking
    ``OLLAMA_API_KEY`` leaves it fully reachable.
    """
    monkeypatch.setenv("AGENTIC_MAX_COST_LANE", "free")

    with pytest.raises(SystemExit) as excinfo:
        bridge._require_model_within_cost_lane(CAMPAIGN_MODEL)

    assert excinfo.value.code == 6


def test_no_ceiling_is_a_no_op(monkeypatch: pytest.MonkeyPatch) -> None:
    """Unset must behave exactly as it did before the ceiling existed."""
    monkeypatch.delenv("AGENTIC_MAX_COST_LANE", raising=False)

    bridge._require_model_within_cost_lane("anthropic:claude-haiku-4-5-20251001")


def test_preflight_mode_refuses_without_reading_a_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exit 6, not exit 1: an empty stdin would fail with 1 if it were read."""
    monkeypatch.setenv("AGENTIC_MAX_COST_LANE", "free")
    monkeypatch.setenv("AB_MODEL", CAMPAIGN_MODEL)
    monkeypatch.setattr(sys, "argv", ["bridge.py", bridge.PREFLIGHT_FLAG])
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))

    with pytest.raises(SystemExit) as excinfo:
        bridge.main()

    assert excinfo.value.code == 6


def test_preflight_mode_passes_a_curated_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENTIC_MAX_COST_LANE", "free")
    monkeypatch.setenv("AB_MODEL", CURATED_FREE)
    monkeypatch.setattr(sys, "argv", ["bridge.py", bridge.PREFLIGHT_FLAG])
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))

    assert bridge.main() == 0


def test_build_tool_telemetry_caps_stdout_results_and_flags_write_failure() -> None:
    import json
    import re

    big_result = "R" * 100_000
    big_arg = "A" * 5_000
    records = [
        {
            "schema_version": "1",
            "run_id": "swe_fix_direct:s1",
            "sample_id": "s1",
            "call_id": "call_1",
            "tool": "read_file",
            "arguments": {"path": big_arg},
            "result": big_result,
            "gate_decision": None,
            "step": "patch",
            "started_at": "2026-11-30T00:00:00+00:00",
            "finished_at": "2026-11-30T00:00:01+00:00",
        }
    ]

    telemetry = bridge._build_tool_telemetry(
        records,
        write_failed=True,
        max_result_bytes=1024,
        max_total_bytes=64_000,
    )
    assert len(telemetry["tool_calls"]) == 1
    emitted = telemetry["tool_calls"][0]
    # Arguments are never truncated; result is capped with EvalKit marker.
    assert emitted["arguments"]["path"] == big_arg
    assert re.search(r"\.\.\.\[truncated \d+ chars\]$", emitted["result"]) is not None
    assert len(json.dumps(emitted["result"]).encode("utf-8")) <= 1024
    # Disk record in caller's list is never mutated.
    assert records[0]["result"] == big_result
    assert telemetry["environment_metadata"]["tool_record_incomplete"] is True


def test_build_tool_telemetry_enforces_cumulative_stdout_budget() -> None:
    records = [
        {
            "schema_version": "1",
            "run_id": "swe_fix_direct:s2",
            "sample_id": "s2",
            "call_id": f"call_{i}",
            "tool": "read_file",
            "arguments": {"path": f"file_{i}.py"},
            "result": "x" * 200,
            "gate_decision": None,
            "step": "patch",
            "started_at": None,
            "finished_at": None,
        }
        for i in range(10)
    ]

    telemetry = bridge._build_tool_telemetry(
        records,
        write_failed=False,
        max_result_bytes=1024,
        max_total_bytes=900,
    )
    assert len(telemetry["tool_calls"]) < len(records)
    env_meta = telemetry["environment_metadata"]
    assert env_meta["tool_calls_stdout_truncated"] is True
    assert env_meta["tool_calls_total"] == 10


def test_main_omits_telemetry_when_recording_disabled_and_emits_when_enabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json

    from agentic_v2.engine.tool_recording import get_active_recording, record_tool_call
    from agentic_v2.settings import get_settings

    request_line = json.dumps({"sample_id": "sample-7", "input": {}}) + "\n"

    async def _fake_run(
        request: dict[str, object], *, recorder: object = None
    ) -> dict[str, object]:
        del request
        if recorder is not None:
            from agentic_v2.engine.tool_recording import activate_recording

            with activate_recording(recorder):  # type: ignore[arg-type]
                assert get_active_recording() is not None
                record_tool_call(
                    tool="read_file",
                    arguments={"path": "broken.py"},
                    result="X" * 50_000,
                    call_id="call_bridge_1",
                    step="patch",
                )
        return {"patched_source": "x = 1\n"}

    monkeypatch.setattr(bridge, "_run", _fake_run)
    monkeypatch.setenv("AB_SANDBOX", str(tmp_path / "sandbox"))
    monkeypatch.setenv("AB_WORKFLOW", "swe_fix_direct")

    # 1. Unset AGENTIC_TOOL_RECORD_DIR -> no telemetry key, no disk files.
    monkeypatch.delenv("AGENTIC_TOOL_RECORD_DIR", raising=False)
    get_settings.cache_clear()
    out_off = io.StringIO()
    monkeypatch.setattr(sys, "argv", ["bridge.py"])
    monkeypatch.setattr(sys, "stdin", io.StringIO(request_line))
    monkeypatch.setattr(sys, "stdout", out_off)

    assert bridge.main() == 0
    resp_off = json.loads(out_off.getvalue())
    assert set(resp_off.keys()) == {"schema_version", "sample_id", "output"}

    # 2. Enabled AGENTIC_TOOL_RECORD_DIR -> telemetry.tool_calls + full JSONL on disk.
    rec_dir = tmp_path / "recordings"
    monkeypatch.setenv("AGENTIC_TOOL_RECORD_DIR", str(rec_dir))
    get_settings.cache_clear()
    out_on = io.StringIO()
    monkeypatch.setattr(sys, "argv", ["bridge.py"])
    monkeypatch.setattr(sys, "stdin", io.StringIO(request_line))
    monkeypatch.setattr(sys, "stdout", out_on)

    assert bridge.main() == 0
    resp_on = json.loads(out_on.getvalue())
    assert "telemetry" in resp_on
    calls = resp_on["telemetry"]["tool_calls"]
    assert len(calls) == 1
    assert calls[0]["call_id"] == "call_bridge_1"
    # Stdout capped to _STDOUT_MAX_RESULT_BYTES while disk retains full 50k chars.
    assert len(calls[0]["result"]) < 50_000
    jsonl_files = list(rec_dir.rglob("tool_calls.jsonl"))
    assert len(jsonl_files) == 1
    disk_row = json.loads(jsonl_files[0].read_text(encoding="utf-8").splitlines()[0])
    assert disk_row["result"] == "X" * 50_000
    assert disk_row["run_id"] == "swe_fix_direct:sample-7"
    assert disk_row["sample_id"] == "sample-7"
