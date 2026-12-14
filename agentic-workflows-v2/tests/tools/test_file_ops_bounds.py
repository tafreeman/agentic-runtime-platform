"""Canonical-path use and size caps for ``agentic_v2.tools.builtin.file_ops``."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from agentic_v2.settings import get_settings
from agentic_v2.tools.builtin import file_ops

pytestmark = pytest.mark.usefixtures("auto_approve_tools")


@pytest.fixture
def base_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("AGENTIC_FILE_BASE_DIR", str(tmp_path))
    get_settings.cache_clear()
    yield tmp_path
    get_settings.cache_clear()


def _redirect(monkeypatch: pytest.MonkeyPatch, mapping: dict[str, Path]) -> None:
    """Make validation return a canonical path different from the raw input."""

    def fake(path: str) -> Path:
        return mapping[path]

    monkeypatch.setattr(file_ops, "_validate_path", fake)


async def test_read_uses_canonical_path(
    base_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = base_dir / "real.txt"
    real.write_text("canonical", encoding="utf-8")
    _redirect(monkeypatch, {"decoy.txt": real})
    result = await file_ops.FileReadTool().execute("decoy.txt")
    assert result.success is True
    assert result.data["content"] == "canonical"


async def test_write_uses_canonical_path(
    base_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = base_dir / "real.txt"
    _redirect(monkeypatch, {"decoy.txt": real})
    result = await file_ops.FileWriteTool().execute("decoy.txt", "hi")
    assert result.success is True
    assert real.read_text(encoding="utf-8") == "hi"
    assert not Path("decoy.txt").exists()


async def test_delete_uses_canonical_path(
    base_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = base_dir / "real.txt"
    real.write_text("x", encoding="utf-8")
    _redirect(monkeypatch, {"decoy.txt": real})
    result = await file_ops.FileDeleteTool().execute("decoy.txt")
    assert result.success is True
    assert not real.exists()


async def test_mkdir_uses_canonical_path(
    base_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = base_dir / "newdir"
    _redirect(monkeypatch, {"decoy_dir": real})
    result = await file_ops.DirectoryCreateTool().execute("decoy_dir")
    assert result.success is True
    assert real.is_dir()
    assert not Path("decoy_dir").exists()


@pytest.mark.parametrize("tool_cls", [file_ops.FileCopyTool, file_ops.FileMoveTool])
async def test_copy_and_move_use_canonical_paths(
    base_dir: Path, monkeypatch: pytest.MonkeyPatch, tool_cls: Any
) -> None:
    src = base_dir / "src.txt"
    dst = base_dir / "dst.txt"
    src.write_text("data", encoding="utf-8")
    _redirect(monkeypatch, {"decoy_src": src, "decoy_dst": dst})
    result = await tool_cls().execute("decoy_src", "decoy_dst")
    assert result.success is True
    assert dst.read_text(encoding="utf-8") == "data"
    assert not Path("decoy_dst").exists()


async def test_read_rejects_file_over_cap(
    base_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(file_ops, "MAX_READ_BYTES", 10)
    big = base_dir / "big.txt"
    big.write_text("x" * 11, encoding="utf-8")
    result = await file_ops.FileReadTool().execute(str(big))
    assert result.success is False
    assert "exceeds" in (result.error or "")


async def test_read_allows_file_at_cap(
    base_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(file_ops, "MAX_READ_BYTES", 10)
    ok = base_dir / "ok.txt"
    ok.write_text("x" * 10, encoding="utf-8")
    result = await file_ops.FileReadTool().execute(str(ok))
    assert result.success is True


async def test_write_rejects_payload_over_cap_without_writing(
    base_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(file_ops, "MAX_WRITE_BYTES", 10)
    target = base_dir / "out.txt"
    result = await file_ops.FileWriteTool().execute(str(target), "x" * 11)
    assert result.success is False
    assert "exceeds" in (result.error or "")
    assert not target.exists()


async def test_write_cap_counts_encoded_bytes_and_reports_them(
    base_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(file_ops, "MAX_WRITE_BYTES", 8)
    target = base_dir / "out.txt"
    # 3 chars but 6 bytes in UTF-8 -> allowed; 5 chars / 10 bytes -> rejected
    ok = await file_ops.FileWriteTool().execute(str(target), "\u00e9\u00e9\u00e9")
    assert ok.success is True
    assert ok.data["bytes_written"] == 6
    too_big = await file_ops.FileWriteTool().execute(
        str(target), "\u00e9" * 5, overwrite=True
    )
    assert too_big.success is False
