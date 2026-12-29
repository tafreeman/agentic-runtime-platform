"""Repo-relative paths for committed eval indexes and reports.

Case indexes and run reports used to record absolute paths from the machine
that produced them, including the local username. These helpers keep newly
written files portable: paths under the kit or the repository are stored
relative, and leftover paths from that local checkout are redacted.
"""

from __future__ import annotations

from pathlib import Path

KIT_ROOT = Path(__file__).resolve().parent
REPO_ROOT = KIT_ROOT.parents[1]

# Historical checkout prefix from the machine that produced the committed
# reports. New writes use the live repo root; rewrites of old files still
# need this literal.
_HISTORICAL_REPO_PREFIXES = (
    r"C:\Users\tandf\source\agentic-runtime-platform",
    "C:/Users/tandf/source/agentic-runtime-platform",
    "/Users/tandf/source/agentic-runtime-platform",
)

# Remaining local-machine prefixes after the repo root is stripped. Only the
# account that produced the committed files is rewritten; third-party
# SWE-bench issue text can mention other home directories and is left intact.
_LOCAL_HOME_PREFIXES = (
    r"C:\Users\tandf",
    "C:/Users/tandf",
    "/Users/tandf",
    "/home/tandf",
)


def kit_relative(path: Path) -> str:
    """Return *path* relative to the kit root, using POSIX separators."""
    resolved = path.resolve()
    try:
        return resolved.relative_to(KIT_ROOT).as_posix()
    except ValueError:
        try:
            return resolved.relative_to(REPO_ROOT).as_posix()
        except ValueError:
            return resolved.as_posix()


def resolve_case_dir(existing: str, sample_id: str) -> Path:
    """Resolve a case directory from an index ``repo_path``.

    Accepts absolute paths (legacy indexes), kit-relative paths, and
    repo-relative paths. Falls back to the mutation-case layout.
    """
    candidates: list[Path] = []
    if existing:
        raw = Path(existing)
        candidates.append(raw)
        if not raw.is_absolute():
            candidates.append(KIT_ROOT / raw)
            candidates.append(REPO_ROOT / raw)
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    swebench = KIT_ROOT / "dataset" / "swebench_cases" / sample_id
    if swebench.is_dir():
        return swebench
    rebench = KIT_ROOT / "dataset" / "rebench_cases" / sample_id
    if rebench.is_dir():
        return rebench
    return KIT_ROOT / "dataset" / "cases" / sample_id


def _prefix_variants(prefix: str) -> list[str]:
    variants = {
        prefix,
        prefix.replace("\\", "/"),
        prefix.replace("\\", "\\\\"),
        prefix.replace("/", "\\"),
        prefix.replace("/", "\\\\"),
    }
    return sorted(variants, key=len, reverse=True)


def _repo_prefixes() -> list[str]:
    prefixes = [str(REPO_ROOT), REPO_ROOT.as_posix(), *_HISTORICAL_REPO_PREFIXES]
    expanded: list[str] = []
    for prefix in prefixes:
        expanded.extend(_prefix_variants(prefix))
    return sorted(set(expanded), key=len, reverse=True)


def _home_prefixes() -> list[str]:
    expanded: list[str] = []
    for prefix in _LOCAL_HOME_PREFIXES:
        expanded.extend(_prefix_variants(prefix))
    return sorted(set(expanded), key=len, reverse=True)


def redact_local_paths(text: str) -> str:
    """Rewrite local filesystem paths in *text* to portable forms."""
    redacted = text
    for prefix in _repo_prefixes():
        redacted = redacted.replace(prefix + "\\\\", "")
        redacted = redacted.replace(prefix + "\\", "")
        redacted = redacted.replace(prefix + "/", "")
        redacted = redacted.replace(prefix, ".")
    for prefix in _home_prefixes():
        redacted = redacted.replace(prefix, prefix.replace("tandf", "<user>"))
    # Pytest and Claude scratch dirs embed the account name without a slash.
    redacted = redacted.replace("pytest-of-tandf", "pytest-of-<user>")
    redacted = redacted.replace("Users-tandf", "Users-<user>")
    redacted = redacted.replace("Users\\tandf", "Users\\<user>")
    return redacted


def redact_local_paths_in_file(path: Path) -> bool:
    """Rewrite *path* in place. Return True if the contents changed."""
    original = path.read_text(encoding="utf-8")
    updated = redact_local_paths(original)
    if updated == original:
        return False
    path.write_text(updated, encoding="utf-8")
    return True
