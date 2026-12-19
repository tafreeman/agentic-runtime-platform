"""Pin the helpers behind the repo inventory scripts (ui_inventory, fs_inventory)."""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

INVENTORY_DIR = Path(__file__).resolve().parents[2] / "scripts" / "inventory"


@pytest.fixture
def inv(monkeypatch):
    """Import the scripts with their sibling ``_common`` and drop them afterwards."""
    monkeypatch.syspath_prepend(str(INVENTORY_DIR))
    names = ("_common", "ui_inventory", "fs_inventory")
    for name in names:
        monkeypatch.delitem(sys.modules, name, raising=False)
    modules = {n: importlib.import_module(n) for n in names[1:]}
    yield modules
    for name in names:
        sys.modules.pop(name, None)


def test_file_row_summarises_one_source_file(inv):
    ui = inv["ui_inventory"]
    path = f"{ui.SRC}/pages/Home.tsx"
    text = "export const Home = 1\n\nfetch('/api/a?x')\nfetch(`/api/b`)\n"
    row = ui._file_row(path, text, {path: "2026-01-02T03:04:05+00:00"})
    assert row["path"] == path
    assert row["area"] == "pages"
    assert row["loc"] == 3
    assert row["exports"] == ["Home"]
    assert row["api_calls"] == ["/api/a", "/api/b"]
    assert row["is_test"] is False
    assert row["last_commit"] == "2026-01-02"


def test_scan_files_resolves_imports_and_counts_externals(inv, monkeypatch):
    ui = inv["ui_inventory"]
    home = f"{ui.SRC}/pages/Home.tsx"
    util = f"{ui.SRC}/lib/util.ts"
    sources = {
        home: (
            "import { util } from '@/lib/util';\n"
            "import { z } from '@scope/pkg/deep';\n"
            "import React from 'react';\n"
        ),
        util: "export const util = 1\n",
    }
    monkeypatch.setattr(
        ui, "read_text", lambda p: sources[p.relative_to(ui.REPO).as_posix()]
    )
    rows, importers, externals = ui._scan_files([home, util], {})
    assert [r["path"] for r in rows] == [home, util]
    assert dict(importers) == {util: [home]}
    assert dict(externals) == {"@scope/pkg": 1, "react": 1}


def test_annotate_usage_flags_unused_and_test_only_files(inv):
    ui = inv["ui_inventory"]
    base = ui.SRC
    rows = [
        {"path": f"{base}/a.ts", "is_test": False},
        {"path": f"{base}/b.ts", "is_test": False},
        {"path": f"{base}/c.ts", "is_test": False},
        {"path": f"{base}/main.tsx", "is_test": False},
        {"path": f"{base}/__tests__/c.test.ts", "is_test": True},
    ]
    importers = {
        f"{base}/a.ts": [f"{base}/c.ts"],
        f"{base}/b.ts": [f"{base}/__tests__/c.test.ts"],
    }
    ui._annotate_usage(rows, importers)
    a, b, c, main, test = rows
    assert a["imported_by_prod"] == [f"{base}/c.ts"]
    assert (a["unused_candidate"], a["test_only"]) == (False, False)
    assert b["imported_by_tests"] == [f"{base}/__tests__/c.test.ts"]
    assert (b["unused_candidate"], b["test_only"]) == (False, True)
    assert (c["unused_candidate"], c["test_only"]) == (True, False)
    assert main["unused_candidate"] is False
    assert (test["unused_candidate"], test["test_only"]) == (False, False)


def test_package_summary_keeps_known_keys_in_order(inv):
    ui = inv["ui_inventory"]
    summary = ui._package_summary({"version": "1", "name": "n", "extra": 1})
    assert list(summary) == [
        "name",
        "version",
        "scripts",
        "dependencies",
        "devDependencies",
        "engines",
    ]
    assert summary["name"] == "n"
    assert summary["scripts"] is None


def test_summarise_dirs_rolls_up_by_directory(inv, tmp_path, monkeypatch):
    fs = inv["fs_inventory"]
    monkeypatch.setattr(fs, "REPO", tmp_path)
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "a.py").write_bytes(b"x" * 2048)
    (tmp_path / "pkg" / "b.py").write_bytes(b"y")
    (tmp_path / "pkg" / "notes").write_bytes(b"z")
    monkeypatch.setattr(fs, "LARGE_FILE_BYTES", 2048)
    dates = {
        "pkg/a.py": "2026-01-01T00:00:00+00:00",
        "pkg/b.py": "2026-03-01T00:00:00+00:00",
    }
    rows, large = fs._summarise_dirs(
        ["pkg/a.py", "pkg/b.py", "pkg/notes", "gone.txt"], ["new/u.py"], dates
    )
    assert large == [{"path": "pkg/a.py", "bytes": 2048}]
    by_dir = {r["dir"]: r for r in rows}
    assert list(by_dir) == [".", "new", "pkg"]
    pkg = by_dir["pkg"]
    assert (pkg["tracked"], pkg["untracked"]) == (3, 0)
    assert pkg["kb"] == 2.0
    assert pkg["top_exts"] == {".py": 2, "(none)": 1}
    assert pkg["last_commit"] == "2026-03-01"
    assert by_dir["new"]["untracked"] == 1
    assert by_dir["."]["tracked"] == 1


def test_top_level_entries_report_status_and_size(inv, tmp_path, monkeypatch):
    fs = inv["fs_inventory"]
    monkeypatch.setattr(fs, "REPO", tmp_path)
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_bytes(b"x" * 1024)
    (tmp_path / "README.md").write_bytes(b"y" * 512)
    (tmp_path / "local.log").write_bytes(b"")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "scratch").mkdir()
    entries = fs._top_level_entries(["src/a.py", "README.md"], ["scratch/t.txt"])
    assert {e["name"]: e for e in entries} == {
        "README.md": {
            "name": "README.md",
            "kb": 0.5,
            "tracked": 1,
            "untracked": 0,
            "status": "tracked",
        },
        "local.log": {
            "name": "local.log",
            "kb": 0.0,
            "tracked": 0,
            "untracked": 0,
            "status": "ignored/local-only",
        },
        "node_modules/": {
            "name": "node_modules/",
            "kb": None,
            "tracked": 0,
            "untracked": 0,
            "status": "ignored/local-only",
        },
        "scratch/": {
            "name": "scratch/",
            "kb": 0.0,
            "tracked": 0,
            "untracked": 1,
            "status": "untracked",
        },
        "src/": {
            "name": "src/",
            "kb": 1.0,
            "tracked": 1,
            "untracked": 0,
            "status": "tracked",
        },
    }
