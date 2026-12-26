"""The suppression ratchet also counts blind ``except Exception`` handlers."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/check_suppression_ratchet.py"

BLIND = """
def swallow() -> None:
    try:
        pass
    except Exception:
        pass
"""


@pytest.fixture(scope="module")
def ratchet() -> ModuleType:
    spec = importlib.util.spec_from_file_location("suppression_ratchet", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_blind_handlers_are_counted(ratchet: ModuleType, tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text(BLIND + BLIND.replace("swallow", "again"))

    assert ratchet.count_blind_excepts(tmp_path) == 2


def test_noqa_does_not_hide_a_handler(ratchet: ModuleType, tmp_path: Path) -> None:
    source = BLIND.replace("except Exception:", "except Exception:  # noqa: BLE001")
    (tmp_path / "a.py").write_text(source)

    assert ratchet.count_blind_excepts(tmp_path) == 1


def test_narrow_handlers_are_not_counted(ratchet: ModuleType, tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text(BLIND.replace("Exception", "OSError"))

    assert ratchet.count_blind_excepts(tmp_path) == 0


def test_a_rise_is_a_regression(ratchet: ModuleType) -> None:
    baseline = dict.fromkeys(ratchet._COUNT_KEYS, 0)
    current = {**baseline, "blind_except_handlers": 1}

    assert ratchet.find_regressions(current, baseline) == [
        ("blind_except_handlers", 0, 1)
    ]


def test_a_missing_package_is_an_error_not_zero(
    ratchet: ModuleType, tmp_path: Path
) -> None:
    with pytest.raises(RuntimeError):
        ratchet.count_blind_excepts(tmp_path / "absent")
