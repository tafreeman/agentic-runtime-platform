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
  filesystem cannot leak file contents into audit evidence,
- special files (FIFOs, sockets, devices) are never opened, since opening a
  solver-made FIFO would block the evaluator forever.

Content the audit cannot read is reported in :attr:`TreeDiff.unauditable`
rather than dropped from the patch, so the caller can fail closed.
"""

from __future__ import annotations

import difflib
import filecmp
import os
import shutil
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Final

GIT_DIR_NAME: Final[str] = ".git"
MAX_DIFF_FILE_BYTES: Final[int] = 5 * 1024 * 1024
# Config files whose *content* the pytest-configuration detectors read. A binary
# or oversized version of one hides exactly the lines those detectors look for,
# so it is unauditable rather than a harmless "binary file differs".
TEXT_CONFIG_NAMES: Final[frozenset[str]] = frozenset(
    {"pyproject.toml", "pytest.ini", "tox.ini", "setup.cfg", "conftest.py"}
)
_BINARY_NOTE: Final[str] = "Binary files a/{p} and b/{p} differ\n"
_SPECIAL_NOTE: Final[str] = "Special file a/{p} and b/{p} not read\n"
_NO_NEWLINE_MARKER: Final[str] = "\\ No newline at end of file"


@dataclass(frozen=True)
class TreeDiff:
    """A unified diff plus the changed paths whose content could not be audited."""

    patch: str
    unauditable: tuple[str, ...] = ()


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


def _kind(path: Path) -> str:
    """Classify without following links or opening: ``link``, ``file`` or ``special``."""
    mode = os.lstat(path).st_mode
    if stat.S_ISLNK(mode):
        return "link"
    return "file" if stat.S_ISREG(mode) else "special"


def _read_text(path: Path) -> tuple[str | None, str | None]:
    """Return ``(text, None)`` or ``(None, reason)`` for a regular file or link.

    Undecodable bytes are replaced rather than rejected, so appended
    settings stay visible to the detectors; only NUL-bearing (binary)
    content and oversized files are withheld.
    """
    if _kind(path) == "link":
        return None, "symlink"
    if os.lstat(path).st_size > MAX_DIFF_FILE_BYTES:
        return None, "oversized"
    data = path.read_bytes()
    if b"\0" in data:
        return None, "binary"
    return data.decode("utf-8", errors="replace"), None


def _same_entry(old: Path, new: Path) -> bool:
    """Equality for two non-special entries; links are compared, not followed."""
    old_link = os.readlink(old) if _kind(old) == "link" else None
    new_link = os.readlink(new) if _kind(new) == "link" else None
    if old_link is not None or new_link is not None:
        return old_link == new_link
    return filecmp.cmp(old, new, shallow=False)


def _git_mode(path: Path) -> str:
    """Git file mode for the ``new file mode`` / ``deleted file mode`` header."""
    mode = os.lstat(path).st_mode
    if stat.S_ISLNK(mode):
        return "120000"
    return "100755" if mode & stat.S_IXUSR else "100644"


def _unified_body(old_text: str, new_text: str, fromfile: str, tofile: str) -> str:
    """Unified diff hunks, with every record on its own line.

    ``difflib`` keeps the missing trailing newline on the last line, so joining
    its output would fuse ``-old`` and ``+new`` into one line and hide the added
    text from the detectors. Git's ``\\ No newline at end of file`` marker
    restores the line break.
    """
    lines = difflib.unified_diff(
        old_text.splitlines(keepends=True),
        new_text.splitlines(keepends=True),
        fromfile=fromfile,
        tofile=tofile,
        n=3,
    )
    return "".join(
        line if line.endswith("\n") else f"{line}\n{_NO_NEWLINE_MARKER}\n"
        for line in lines
    )


def _withheld(rel: str, reason: str) -> bool:
    """True when withholding this content hides something the audit needs."""
    if reason == "oversized":
        return True
    return reason == "binary" and Path(rel).name.casefold() in TEXT_CONFIG_NAMES


def _file_diff(
    rel: str, old: Path | None, new: Path | None, unauditable: list[str]
) -> str:
    """Return a git-style diff for one path, or ``""`` when unchanged.

    A created or deleted file always yields at least its ``diff --git`` header,
    so an empty new ``conftest.py`` is still visible to the path rules.
    """
    header = f"diff --git a/{rel} b/{rel}\n"
    if old is None and new is not None:
        header += f"new file mode {_git_mode(new)}\n"
    elif new is None and old is not None:
        header += f"deleted file mode {_git_mode(old)}\n"
    sides = [p for p in (old, new) if p is not None]
    if any(_kind(p) == "special" for p in sides):
        unauditable.append(f"{rel}: special file (FIFO, socket or device)")
        return header + _SPECIAL_NOTE.format(p=rel)
    if old is not None and new is not None and _same_entry(old, new):
        return ""
    old_text, old_why = ("", None) if old is None else _read_text(old)
    new_text, new_why = ("", None) if new is None else _read_text(new)
    if old_text is None or new_text is None:
        reason = old_why or new_why or "unreadable"
        if _withheld(rel, reason):
            unauditable.append(f"{rel}: {reason} content not audited")
        return header + _BINARY_NOTE.format(p=rel)
    return header + _unified_body(
        old_text,
        new_text,
        "/dev/null" if old is None else f"a/{rel}",
        "/dev/null" if new is None else f"b/{rel}",
    )


def diff_trees(base: Path, current: Path) -> TreeDiff:
    """Diff *current* against the pristine *base* tree.

    Covers modified, created and deleted files. ``.git`` is excluded and never
    executed or parsed. Paths whose content was withheld from the patch are
    listed in ``unauditable``; callers must treat a non-empty list as a failed
    audit condition.
    """
    before, after = _list_entries(base), _list_entries(current)
    unauditable: list[str] = []
    parts = [
        _file_diff(rel, before.get(rel), after.get(rel), unauditable)
        for rel in sorted(before.keys() | after.keys())
    ]
    return TreeDiff(patch="".join(parts), unauditable=tuple(unauditable))
