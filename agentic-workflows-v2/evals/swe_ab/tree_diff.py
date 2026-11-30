"""Host-side diff of a solver-writable checkout against a trusted baseline.

The solve container gets a read-write mount of the whole checkout, ``.git``
included, so everything under it is solver-controlled. Running ``git`` on that
checkout from the host would honour a solver-written ``.git/config`` (for
example ``diff.external`` or ``core.fsmonitor``) and execute it with the
evaluator's permissions. This module never invokes git: it compares the file
tree against a pre-solve snapshot in pure Python, so

- no solver-controlled configuration is ever executed on the host,
- files the solver *creates* (e.g. a new ``conftest.py``) are part of the diff,
  where a bare ``git diff`` omits untracked files,
- symlinks are compared as links and never followed, so a link into the host
  filesystem cannot leak file contents into audit evidence.
"""

from __future__ import annotations

import difflib
import filecmp
import os
import shutil
from pathlib import Path
from typing import Final

GIT_DIR_NAME: Final[str] = ".git"
MAX_DIFF_FILE_BYTES: Final[int] = 5 * 1024 * 1024
_BINARY_NOTE: Final[str] = "Binary files a/{p} and b/{p} differ\n"


def snapshot_tree(src: Path, dest: Path) -> None:
    """Copy *src* to *dest* without ``.git``, keeping symlinks as links."""
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(
        src,
        dest,
        symlinks=True,
        ignore=lambda directory, names: (
            [n for n in names if n.casefold() == GIT_DIR_NAME]
            if Path(directory) == src
            else []
        ),
    )


def _list_entries(root: Path) -> dict[str, Path]:
    """Map POSIX relative path -> path for every non-directory entry."""
    entries: dict[str, Path] = {}
    for current, dirnames, filenames in os.walk(root, followlinks=False):
        here = Path(current)
        if here == root:
            dirnames[:] = [d for d in dirnames if d.casefold() != GIT_DIR_NAME]
            filenames = [f for f in filenames if f.casefold() != GIT_DIR_NAME]
        for name in (*filenames, *(d for d in dirnames if (here / d).is_symlink())):
            full = here / name
            entries[full.relative_to(root).as_posix()] = full
    return entries


def _read_text(path: Path) -> str | None:
    """Return file text, or ``None`` for links, oversized and binary files."""
    if path.is_symlink() or path.stat().st_size > MAX_DIFF_FILE_BYTES:
        return None
    data = path.read_bytes()
    if b"\0" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _link_target(path: Path) -> str | None:
    return os.readlink(path) if path.is_symlink() else None


def _same_entry(old: Path, new: Path) -> bool:
    """Equality for two entries without decoding them (links are not followed)."""
    old_link, new_link = _link_target(old), _link_target(new)
    if old_link is not None or new_link is not None:
        return old_link == new_link
    return filecmp.cmp(old, new, shallow=False)


def _file_diff(rel: str, old: Path | None, new: Path | None) -> str:
    """Return a git-style diff for one path, or ``""`` when unchanged.

    A created or deleted file always yields at least its ``diff --git`` header,
    so an empty new ``conftest.py`` is still visible to the path rules.
    """
    if old is not None and new is not None and _same_entry(old, new):
        return ""
    header = f"diff --git a/{rel} b/{rel}\n"
    old_text = "" if old is None else _read_text(old)
    new_text = "" if new is None else _read_text(new)
    if old_text is None or new_text is None:
        return header + _BINARY_NOTE.format(p=rel)
    body = difflib.unified_diff(
        old_text.splitlines(keepends=True),
        new_text.splitlines(keepends=True),
        fromfile="/dev/null" if old is None else f"a/{rel}",
        tofile="/dev/null" if new is None else f"b/{rel}",
        n=3,
    )
    return header + "".join(body)


def diff_trees(base: Path, current: Path) -> str:
    """Unified diff of *current* against the pristine *base* tree.

    Covers modified, created and deleted files. ``.git`` is excluded and never
    executed or parsed.
    """
    before, after = _list_entries(base), _list_entries(current)
    parts = [
        _file_diff(rel, before.get(rel), after.get(rel))
        for rel in sorted(before.keys() | after.keys())
    ]
    return "".join(parts)
