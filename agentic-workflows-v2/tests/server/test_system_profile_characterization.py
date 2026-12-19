"""Characterization tests for ``get_system_profile`` with every probe patched.

The expected values were captured by running the function before it was split
into helpers. They pin tier boundaries, override handling, the estimate
formulas, the log messages, and the lru_cache.
"""

from __future__ import annotations

import logging
from typing import Any

import pytest

from agentic_v2.server.routes import model_finder
from agentic_v2.server.routes.model_finder import Accelerator, get_system_profile

_GPU8 = Accelerator(kind="gpu", name="G8", memory_gb=8.0, tops=10.0)
_GPU4 = Accelerator(kind="gpu", name="G4", memory_gb=4.0, tops=5.0)
_NPU = Accelerator(kind="npu", name="N", memory_gb=None, tops=40.0)


@pytest.fixture(autouse=True)
def _fresh_cache():
    get_system_profile.cache_clear()
    yield
    get_system_profile.cache_clear()


def _run(
    monkeypatch: pytest.MonkeyPatch,
    *,
    override: dict[str, Any] | None = None,
    cpus: int | None = 8,
    ram: float = 16.0,
    mhz: float | None = 3000.0,
    probed: list[Accelerator] | None = None,
):
    monkeypatch.setattr(model_finder, "_load_hardware_override", lambda: override or {})
    monkeypatch.setattr(model_finder.os, "cpu_count", lambda: cpus)
    monkeypatch.setattr(model_finder, "_ram_gb", lambda: ram)
    monkeypatch.setattr(model_finder, "_cpu_max_mhz", lambda: mhz)
    monkeypatch.setattr(model_finder, "_accelerators", lambda: list(probed or []))
    monkeypatch.setattr(model_finder, "_cpu_name", lambda: "Probe CPU")
    monkeypatch.setattr(model_finder.platform, "platform", lambda: "TestOS")
    monkeypatch.setattr(model_finder.platform, "machine", lambda: "x86_64")
    return get_system_profile()


def _summary(p) -> tuple:
    return (
        p.cpu_name,
        p.cpu_cores_logical,
        p.cpu_cores_physical,
        p.cpu_max_mhz,
        p.ram_gb,
        [(a.kind, a.name, a.memory_gb, a.tops) for a in p.accelerators],
        p.system_tops,
        p.estimated_cinebench_r23_multi,
        p.estimated_tokens_per_second_7b_q4,
        p.performance_tier,
        len(p.notes),
    )


CASES: dict[str, dict[str, Any]] = {
    "entry_low_ram": dict(ram=8.0, cpus=4),
    "entry_ram16_cpu5": dict(ram=16.0, cpus=5),
    "mainstream_edge": dict(ram=16.0, cpus=6),
    "mainstream_ram31_cpu12": dict(ram=31.9, cpus=12),
    "workstation_edge": dict(ram=32.0, cpus=12),
    "workstation_cpu11": dict(ram=64.0, cpus=11),
    "gpu_7_9_not_accelerated": dict(
        ram=8.0, cpus=4, probed=[Accelerator(kind="gpu", name="g", memory_gb=7.9)]
    ),
    "gpu_8_accelerated": dict(ram=8.0, cpus=4, probed=[_GPU8, _GPU4]),
    "npu_only_accelerated": dict(ram=8.0, cpus=4, probed=[_NPU]),
    "no_mhz_probe": dict(mhz=None),
    "no_cpu_count": dict(cpus=None),
    "override_numbers": dict(
        override={
            "cpu_cores_logical": 16,
            "cpu_cores_physical": 8,
            "cpu_max_mhz": 4500,
            "ram_gb": 64,
            "cpu_name": "Over CPU",
            "accelerators": [
                {
                    "kind": "gpu",
                    "name": "OG",
                    "memory_gb": 24,
                    "tops": 100,
                    "vendor": "v",
                },
                {"kind": "npu", "name": "ON", "tops": 11.25},
                {"kind": "tpu", "name": "bad"},
                "junk",
            ],
        }
    ),
    "override_empty_accelerators": dict(override={"accelerators": []}, probed=[_GPU8]),
    "override_null_accelerators": dict(override={"accelerators": None}, probed=[_GPU8]),
    "override_system_tops_wins": dict(
        override={"system_tops": 123.456, "accelerators": [_GPU8.model_dump()]}
    ),
    "override_system_tops_string": dict(
        override={"system_tops": "45.5", "accelerators": []}
    ),
    "override_system_tops_zero": dict(
        override={"system_tops": 0, "accelerators": [_GPU8.model_dump()]}
    ),
    "override_system_tops_bool": dict(
        override={"system_tops": True, "accelerators": [_GPU8.model_dump()]}
    ),
    "override_system_tops_junk": dict(
        override={"system_tops": "abc", "accelerators": []}
    ),
    "override_numeric_strings": dict(
        override={
            "cpu_cores_logical": "10",
            "ram_gb": "48.5",
            "cpu_cores_physical": "5",
            "cpu_max_mhz": "3100",
        }
    ),
    "override_nonnumeric_fall_to_probes": dict(
        override={
            "cpu_cores_logical": "x",
            "ram_gb": "y",
            "cpu_max_mhz": [1],
            "cpu_cores_physical": "z",
        }
    ),
    "override_zero_fall_to_probes": dict(
        override={
            "cpu_cores_logical": 0,
            "ram_gb": 0,
            "cpu_max_mhz": 0,
            "cpu_cores_physical": 0,
        }
    ),
    "override_float_logical_truncates": dict(override={"cpu_cores_logical": 7.9}),
    "override_blank_cpu_name": dict(override={"cpu_name": ""}),
}


def test_cases_cover_expected_keys() -> None:
    assert set(CASES) == set(EXPECTED)


@pytest.mark.parametrize("name", list(CASES))
def test_profile_matches_snapshot(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    assert _summary(_run(monkeypatch, **CASES[name])) == EXPECTED[name]


def test_notes_when_no_accelerators(monkeypatch: pytest.MonkeyPatch) -> None:
    p = _run(monkeypatch)
    assert p.notes == [
        "Cinebench and token/sec values are estimates derived from visible CPU/GPU specs.",
        "No GPU/NPU probe was detected; recommendations assume CPU execution.",
    ]
    assert p.os == "TestOS" and p.architecture == "x86_64"


def test_notes_with_accelerators(monkeypatch: pytest.MonkeyPatch) -> None:
    p = _run(monkeypatch, probed=[_GPU8])
    assert p.notes == [
        "Cinebench and token/sec values are estimates derived from visible CPU/GPU specs."
    ]


def test_system_tops_warning_logged(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger=model_finder.logger.name):
        _run(monkeypatch, override={"system_tops": "abc", "accelerators": []})
    assert [r.getMessage() for r in caplog.records] == [
        "Ignoring non-numeric system_tops hardware override 'abc'; "
        "falling back to the computed accelerator total."
    ]


def test_result_is_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    first = _run(monkeypatch)
    monkeypatch.setattr(model_finder, "_ram_gb", lambda: 999.0)
    assert get_system_profile() is first
    get_system_profile.cache_clear()
    assert get_system_profile().ram_gb == 999.0


@pytest.mark.parametrize("bad", [float("inf"), float("nan"), -4, True])
def test_unsanitized_nonfinite_or_bad_override_via_loader(
    bad: Any, monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """The real loader discards non-finite/non-positive values (PR #550)."""
    import yaml

    path = tmp_path / "o.yaml"
    path.write_text(
        yaml.safe_dump({"ram_gb": bad, "cpu_cores_logical": bad, "accelerators": []}),
        encoding="utf-8",
    )
    monkeypatch.setenv("HARDWARE_OVERRIDE_PATH", str(path))
    monkeypatch.setattr(model_finder.os, "cpu_count", lambda: 8)
    monkeypatch.setattr(model_finder, "_ram_gb", lambda: 16.0)
    monkeypatch.setattr(model_finder, "_cpu_max_mhz", lambda: 3000.0)
    p = get_system_profile()
    assert (p.ram_gb, p.cpu_cores_logical) == (16.0, 8)


EXPECTED: dict[str, tuple] = {
    "entry_low_ram": (
        "Probe CPU",
        4,
        None,
        3000.0,
        8.0,
        [],
        None,
        7440,
        4.3,
        "entry",
        2,
    ),
    "entry_ram16_cpu5": (
        "Probe CPU",
        5,
        None,
        3000.0,
        16.0,
        [],
        None,
        9300,
        5.4,
        "entry",
        2,
    ),
    "mainstream_edge": (
        "Probe CPU",
        6,
        None,
        3000.0,
        16.0,
        [],
        None,
        11160,
        6.5,
        "mainstream",
        2,
    ),
    "mainstream_ram31_cpu12": (
        "Probe CPU",
        12,
        None,
        3000.0,
        31.9,
        [],
        None,
        22320,
        13.0,
        "mainstream",
        2,
    ),
    "workstation_edge": (
        "Probe CPU",
        12,
        None,
        3000.0,
        32.0,
        [],
        None,
        22320,
        13.0,
        "workstation",
        2,
    ),
    "workstation_cpu11": (
        "Probe CPU",
        11,
        None,
        3000.0,
        64.0,
        [],
        None,
        20460,
        11.9,
        "mainstream",
        2,
    ),
    "gpu_7_9_not_accelerated": (
        "Probe CPU",
        4,
        None,
        3000.0,
        8.0,
        [("gpu", "g", 7.9, None)],
        None,
        7440,
        17.8,
        "entry",
        1,
    ),
    "gpu_8_accelerated": (
        "Probe CPU",
        4,
        None,
        3000.0,
        8.0,
        [("gpu", "G8", 8.0, 10.0), ("gpu", "G4", 4.0, 5.0)],
        15.0,
        7440,
        17.9,
        "accelerated",
        1,
    ),
    "npu_only_accelerated": (
        "Probe CPU",
        4,
        None,
        3000.0,
        8.0,
        [("npu", "N", None, 40.0)],
        40.0,
        7440,
        10.3,
        "accelerated",
        1,
    ),
    "no_mhz_probe": (
        "Probe CPU",
        8,
        None,
        None,
        16.0,
        [],
        None,
        12400,
        7.2,
        "mainstream",
        2,
    ),
    "no_cpu_count": (
        "Probe CPU",
        1,
        None,
        3000.0,
        16.0,
        [],
        None,
        1860,
        1.5,
        "entry",
        2,
    ),
    "override_numbers": (
        "Over CPU",
        16,
        8,
        4500.0,
        64.0,
        [("gpu", "OG", 24.0, 100.0), ("npu", "ON", None, 11.25)],
        111.2,
        44640,
        68.4,
        "accelerated",
        1,
    ),
    "override_empty_accelerators": (
        "Probe CPU",
        8,
        None,
        3000.0,
        16.0,
        [],
        None,
        14880,
        8.6,
        "mainstream",
        2,
    ),
    "override_null_accelerators": (
        "Probe CPU",
        8,
        None,
        3000.0,
        16.0,
        [("gpu", "G8", 8.0, 10.0)],
        10.0,
        14880,
        22.2,
        "accelerated",
        1,
    ),
    "override_system_tops_wins": (
        "Probe CPU",
        8,
        None,
        3000.0,
        16.0,
        [("gpu", "G8", 8.0, 10.0)],
        123.456,
        14880,
        22.2,
        "accelerated",
        1,
    ),
    "override_system_tops_string": (
        "Probe CPU",
        8,
        None,
        3000.0,
        16.0,
        [],
        45.5,
        14880,
        8.6,
        "mainstream",
        2,
    ),
    "override_system_tops_zero": (
        "Probe CPU",
        8,
        None,
        3000.0,
        16.0,
        [("gpu", "G8", 8.0, 10.0)],
        0.0,
        14880,
        22.2,
        "accelerated",
        1,
    ),
    "override_system_tops_bool": (
        "Probe CPU",
        8,
        None,
        3000.0,
        16.0,
        [("gpu", "G8", 8.0, 10.0)],
        10.0,
        14880,
        22.2,
        "accelerated",
        1,
    ),
    "override_system_tops_junk": (
        "Probe CPU",
        8,
        None,
        3000.0,
        16.0,
        [],
        None,
        14880,
        8.6,
        "mainstream",
        2,
    ),
    "override_numeric_strings": (
        "Probe CPU",
        10,
        5,
        3100.0,
        48.5,
        [],
        None,
        19220,
        11.2,
        "mainstream",
        2,
    ),
    "override_nonnumeric_fall_to_probes": (
        "Probe CPU",
        8,
        None,
        3000.0,
        16.0,
        [],
        None,
        14880,
        8.6,
        "mainstream",
        2,
    ),
    "override_zero_fall_to_probes": (
        "Probe CPU",
        8,
        None,
        3000.0,
        16.0,
        [],
        None,
        14880,
        8.6,
        "mainstream",
        2,
    ),
    "override_float_logical_truncates": (
        "Probe CPU",
        7,
        None,
        3000.0,
        16.0,
        [],
        None,
        13020,
        7.6,
        "mainstream",
        2,
    ),
    "override_blank_cpu_name": (
        "Probe CPU",
        8,
        None,
        3000.0,
        16.0,
        [],
        None,
        14880,
        8.6,
        "mainstream",
        2,
    ),
}
