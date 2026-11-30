"""Contract tests pinning ARP tool-call records to EvalKit ``tool-call-record.v1``.

Verifies:
1. The vendored schema fixture matches upstream EvalKit ``fb5f98a`` byte-for-byte
   (pinned SHA-256).
2. Records emitted by :class:`ToolCallRecorder` validate against the closed
   Draft 2020-12 JSON Schema (``additionalProperties: false``) across normal,
   truncated, error, and approval-denied shapes.
3. None of ARP's recording modules or adapters import ``agentic_evalkit``
   (EvalKit ADR-0001 one-way dependency boundary).
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
from pathlib import Path
from typing import Any

import pytest

from agentic_v2.engine.tool_recording import ToolCallRecorder

REPO_PKG_ROOT = Path(__file__).resolve().parents[2]
VENDORED_SCHEMA_PATH = (
    REPO_PKG_ROOT / "tests" / "fixtures" / "schemas" / "tool-call-record.v1.schema.json"
)
# Pinned SHA-256 of tafreeman/agentic-evalkit@fb5f98a schemas/tool-call-record.v1.schema.json
EXPECTED_SCHEMA_SHA256 = "52774249f7b5879099a217e0ad8d508622d9ad9f73bdd558ec35af862cd4a3ad"  # pragma: allowlist secret

# Exact regex from agentic_evalkit.integrity.trajectory._TRUNCATION
EVALKIT_TRUNCATION_RE = re.compile(r"\.\.\.\[truncated \d+ chars\]$")

RECORDER_MODULE_PATHS = [
    REPO_PKG_ROOT / "agentic_v2" / "engine" / "tool_recording.py",
    REPO_PKG_ROOT / "agentic_v2" / "engine" / "tool_execution.py",
    REPO_PKG_ROOT / "agentic_v2" / "engine" / "ek_step_delegation.py",
    REPO_PKG_ROOT / "agentic_v2" / "engine" / "dag_executor.py",
    REPO_PKG_ROOT / "agentic_v2" / "engine" / "step.py",
    REPO_PKG_ROOT / "agentic_v2" / "agents" / "base.py",
    REPO_PKG_ROOT / "agentic_v2" / "langchain" / "tool_recording_callback.py",
    REPO_PKG_ROOT / "agentic_v2" / "langchain" / "runner.py",
    REPO_PKG_ROOT / "agentic_v2" / "langchain" / "graph_wiring.py",
    REPO_PKG_ROOT / "evals" / "swe_ab" / "bridge.py",
]


def _load_vendored_schema() -> dict[str, Any]:
    return json.loads(VENDORED_SCHEMA_PATH.read_text(encoding="utf-8"))


def test_vendored_schema_matches_pinned_evalkit_sha256() -> None:
    """Vendored tool-call-record.v1 schema must match upstream EvalKit digest."""
    raw = VENDORED_SCHEMA_PATH.read_bytes()
    actual = hashlib.sha256(raw).hexdigest()
    assert actual == EXPECTED_SCHEMA_SHA256, (
        f"Vendored schema SHA-256 mismatch: expected {EXPECTED_SCHEMA_SHA256}, "
        f"got {actual}. Update the pin deliberately if adopting a newer schema."
    )


def test_recorder_output_validates_against_closed_v1_schema(tmp_path: Path) -> None:
    """Every emitted JSONL record must validate under Draft 2020-12 closed schema."""
    jsonschema = pytest.importorskip("jsonschema")
    schema = _load_vendored_schema()
    validator = jsonschema.Draft202012Validator(
        schema,
        format_checker=jsonschema.FormatChecker(),
    )

    recorder = ToolCallRecorder(
        record_dir=tmp_path,
        run_id="swe_fix_direct:sample-001",
        sample_id="sample-001",
        max_result_bytes=120,
    )

    # 1. Minimal call (default optional fields)
    recorder.record(tool="read_file")
    # 2. Structured dict result + explicit call_id + step + timestamps
    recorder.record(
        tool="shell_exec",
        arguments={"command": "pytest -q tests/test_math.py", "timeout": 30},
        result={"success": True, "data": {"exit_code": 0, "stdout": "3 passed"}},
        call_id="call_abc123",
        gate_decision="approved",
        step="verify_fix",
        started_at="2026-11-30T00:00:00+00:00",
        finished_at="2026-11-30T00:00:01+00:00",
    )
    # 3. Denied approval gate with null result
    recorder.record(
        tool="file_write",
        arguments={"path": "src/app.py", "content": "x = 1"},
        result=None,
        gate_decision="denied",
        step="patch",
    )
    # 4. Oversized result triggering EvalKit-compatible truncation marker
    truncated = recorder.record(
        tool="http_get",
        arguments={"url": "https://example.invalid/" + ("a" * 300)},
        result="Z" * 500,
        step="fetch",
    )
    assert isinstance(truncated["result"], str)
    assert EVALKIT_TRUNCATION_RE.search(truncated["result"]) is not None
    # Arguments must never be truncated
    assert len(truncated["arguments"]["url"]) == len("https://example.invalid/") + 300

    lines = recorder.path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 4
    run_ids: set[str] = set()
    for line in lines:
        obj = json.loads(line)
        errors = list(validator.iter_errors(obj))
        assert errors == [], f"Schema validation failed for {obj!r}: {errors}"
        run_ids.add(obj["run_id"])

    # EvalKit audit.read_tool_calls requires exactly one run_id per JSONL file.
    assert run_ids == {"swe_fix_direct:sample-001"}

    # Confirm the schema is closed (additionalProperties: false).
    invalid_obj = json.loads(lines[0])
    invalid_obj["unexpected_extra_field"] = True
    assert list(
        validator.iter_errors(invalid_obj)
    ), "Closed schema must reject unknown fields"


def test_recorder_modules_never_import_agentic_evalkit() -> None:
    """ADR-0001 / ADR-063: no recorder module or adapter may import agentic_evalkit."""
    violations: list[str] = []
    for path in RECORDER_MODULE_PATHS:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            for name in names:
                if name.split(".", 1)[0] == "agentic_evalkit":
                    violations.append(f"{path}:{node.lineno}:{name}")
    assert violations == [], f"Forbidden agentic_evalkit import(s): {violations}"
