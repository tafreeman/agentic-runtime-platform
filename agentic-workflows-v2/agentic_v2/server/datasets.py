"""Dataset loading, listing, and discovery utilities.

Handles three dataset sources:

* **Repository datasets** -- loaded via ``tools.agents.benchmarks`` from
  HuggingFace or GitHub, with fallback to ``evaluation.yaml`` config.
* **Local datasets** -- JSON files discovered under ``tests/fixtures/datasets/``,
  ``evaluation/datasets/``, or ``tools/agents/benchmarks/gold_standards/``.
* **Eval sets** -- predefined groupings of datasets from ``evaluation.yaml``.

Key responsibilities:

* **Discovery** (:func:`list_repository_datasets`, :func:`list_local_datasets`,
  :func:`list_eval_sets`) -- enumerate available datasets for UI selection.
* **Loading** (:func:`load_repository_dataset_sample`,
  :func:`load_local_dataset_sample`) -- fetch a single indexed sample and
  return ``(sample_dict, metadata_dict)``.

Dataset-to-workflow matching and sample adaptation logic lives in
:mod:`~agentic_v2.scoring.dataset_matching` and is re-exported here for
backward compatibility.

All public names are re-exported by :mod:`~agentic_v2.server.evaluation`
for backward compatibility.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import re
import tempfile
import threading
from collections import OrderedDict
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from ..core.tenant import DEFAULT_TENANT_ID, sanitize_tenant_id, tenant_dataset_dir
from ..models.model_registry import _resolve_project_root

# Re-export matching/adaptation functions for backward compatibility. These now
# live in the ``scoring`` domain package; ``server`` depends on ``scoring`` (not
# the reverse) -- see ADR-0007.
from ..scoring.dataset_matching import (
    _dataset_value_for_input,
    _extract_message_text,
    _is_empty_value,
    _materialize_file_input,
    _pick_first,
    adapt_sample_to_workflow_inputs,
    match_workflow_dataset,
    validate_required_inputs_present,
)

# Re-export the eval-config loader (also relocated to ``scoring``) so existing
# ``from .datasets import _load_eval_config`` importers keep working.
from ..scoring.eval_config import _load_eval_config
from ..scoring.scoring_criteria import (
    GOLDEN_OUTPUT_TEXT_KEY,
    has_content_leaves,
    has_scoring_tokens,
    serialize_output_text,
)

# Refuse to inline goldens beyond this size: the text is copied into every
# loaded sample and persisted into run logs.
_GOLDEN_MAX_BYTES = 5 * 1024 * 1024

# Bounded thread-safe LRU cache for local JSON dataset metadata keyed by
# (resolved_path, st_mtime_ns, st_size).
_LOCAL_METADATA_CACHE_MAX_ENTRIES = 256


@dataclass(frozen=True)
class _LocalDatasetCacheEntry:
    """Cached metadata and first-sample snapshot from a single local JSON parse."""

    sample_count: int | None
    first_sample: dict[str, Any] | None
    first_task_id: str | None
    first_sample_error: str | None = None
    name: str | None = None
    description: str | None = None
    accepts_samples: bool = False


_LOCAL_METADATA_CACHE: OrderedDict[tuple[str, int, int], _LocalDatasetCacheEntry] = (
    OrderedDict()
)
_LOCAL_METADATA_CACHE_LOCK = threading.Lock()
_DATASET_FILE_LOCKS: dict[str, threading.Lock] = {}
_DATASET_FILE_LOCKS_GUARD = threading.Lock()
_SLUG_NON_ALNUM_RE = re.compile(r"[^a-z0-9_-]+")
_MAX_DATASET_SLUG_LEN = 80


class DatasetWriteForbiddenError(PermissionError):
    """Raised when a dataset write targets a read-only or out-of-scope path."""


class DatasetNotFoundError(FileNotFoundError):
    """Raised when a tenant-scoped local dataset file does not exist."""


class DatasetAlreadyExistsError(FileExistsError):
    """Raised when creating a local dataset whose target file already exists."""


def _clear_local_dataset_cache() -> None:
    """Clear the in-memory local dataset metadata cache."""
    with _LOCAL_METADATA_CACHE_LOCK:
        _LOCAL_METADATA_CACHE.clear()


__all__ = [
    "DatasetAlreadyExistsError",
    "DatasetNotFoundError",
    "DatasetWriteForbiddenError",
    "_dataset_value_for_input",
    "_extract_message_text",
    "_is_empty_value",
    "_materialize_file_input",
    "_pick_first",
    "adapt_sample_to_workflow_inputs",
    "append_local_dataset_sample",
    "create_local_dataset",
    "match_workflow_dataset",
    "sanitize_dataset_slug",
    "validate_required_inputs_present",
]

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Project root helpers
# ---------------------------------------------------------------------------


_PROJECT_ROOT = _resolve_project_root()
_WORKSPACE_ROOT = _PROJECT_ROOT.parent


# ---------------------------------------------------------------------------
# Dataset discovery & listing
# ---------------------------------------------------------------------------


def list_repository_datasets() -> list[dict[str, Any]]:
    """Return repository-backed dataset options from benchmark registries.

    Attempts to load from ``tools.agents.benchmarks.datasets.BENCHMARK_DEFINITIONS``.
    Falls back to the ``evaluation.datasets`` section of the eval config.

    Returns:
        Sorted list of dataset option dicts with ``id``, ``name``,
        ``source``, ``description``, and ``sample_count`` keys.
    """
    options: list[dict[str, Any]] = []
    try:
        from tools.agents.benchmarks.datasets import BENCHMARK_DEFINITIONS

        for dataset_id, definition in BENCHMARK_DEFINITIONS.items():
            source = getattr(getattr(definition, "source", None), "value", "")
            if source not in {"huggingface", "github"}:
                continue
            options.append(
                {
                    "id": dataset_id,
                    "name": definition.name,
                    "source": "repository",
                    "description": definition.description,
                    "sample_count": definition.size,
                }
            )
        return sorted(options, key=lambda x: x["id"])
    except (ImportError, AttributeError, TypeError) as exc:
        logger.info("Repository benchmark definitions unavailable: %s", exc)

    fallback = _load_eval_config().get("evaluation", {}).get("datasets", {})
    for dataset_id, cfg in fallback.items():
        if not isinstance(cfg, dict):
            continue
        if cfg.get("type") and cfg.get("url"):
            options.append(
                {
                    "id": str(dataset_id),
                    "name": str(dataset_id).replace("_", " ").title(),
                    "source": "repository",
                    "description": cfg.get("description", ""),
                    "sample_count": None,
                }
            )
    return sorted(options, key=lambda x: x["id"])


def _local_dataset_roots(tenant_id: str | None = None) -> list[Path]:
    """Return existing directories that may contain local JSON datasets.

    Returns:
        List of existing directory paths under fixtures, evaluation, and tools.
    """
    legacy_candidates = [
        _PROJECT_ROOT / "tests" / "fixtures" / "datasets",
        _PROJECT_ROOT / "evaluation" / "datasets",
        _WORKSPACE_ROOT / "tools" / "agents" / "benchmarks" / "gold_standards",
    ]
    if tenant_id is None:
        candidates = legacy_candidates
    else:
        safe_tenant = sanitize_tenant_id(tenant_id)
        candidates = [
            tenant_dataset_dir(safe_tenant, create=False),
        ]
        if safe_tenant == DEFAULT_TENANT_ID:
            candidates.extend(legacy_candidates)
    return [p for p in candidates if p.exists() and p.is_dir()]


def _safe_relative_id(path: Path) -> str:
    """Convert an absolute path to a workspace-relative POSIX identifier.

    Args:
        path: Absolute file path.

    Returns:
        POSIX-style relative path string, or absolute fallback.
    """
    try:
        return path.relative_to(_WORKSPACE_ROOT).as_posix()
    except ValueError:
        return path.as_posix()


def _sample_count_from_payload(data: Any) -> int | None:
    """Compute the number of samples from an already-parsed JSON payload."""
    if isinstance(data, list):
        return len(data)
    if isinstance(data, dict):
        for key in ("tasks", "samples", "items"):
            value = data.get(key)
            if isinstance(value, list):
                return len(value)
        return 1
    return None


def _accepts_appended_samples(payload: Any) -> bool:
    """Return whether a sample may be appended to this dataset file.

    Only the shape ``create_local_dataset`` writes qualifies: an object whose
    samples sit in one ``samples`` list. The tenant folder also holds committed
    files, such as the golden cases the eval gate reads (a bare list) and golden
    outputs (plain objects). Appending a run to one of those would change what
    the gate measures.
    """
    return (
        isinstance(payload, dict)
        and isinstance(payload.get("samples"), list)
        and not isinstance(payload.get("tasks"), list)
    )


def _build_local_metadata_entry(payload: Any) -> _LocalDatasetCacheEntry:
    """Build a cache entry (sample count + first sample) from a parsed payload."""
    sample_count = _sample_count_from_payload(payload)
    dataset_name: str | None = None
    dataset_description: str | None = None
    if isinstance(payload, dict):
        raw_name = payload.get("name")
        if isinstance(raw_name, str) and raw_name.strip():
            dataset_name = raw_name.strip()
        raw_desc = payload.get("description")
        if isinstance(raw_desc, str) and raw_desc.strip():
            dataset_description = raw_desc.strip()
    try:
        if sample_count == 0:
            # A dataset created without a first sample would otherwise show its
            # own name and description as if they were one.
            raise ValueError("Dataset has no samples")
        first_sample, first_task_id = _extract_sample(payload, 0)
    except ValueError as exc:
        return _LocalDatasetCacheEntry(
            sample_count=sample_count,
            first_sample=None,
            first_task_id=None,
            first_sample_error=str(exc),
            name=dataset_name,
            description=dataset_description,
            accepts_samples=_accepts_appended_samples(payload),
        )
    return _LocalDatasetCacheEntry(
        sample_count=sample_count,
        first_sample=first_sample,
        first_task_id=first_task_id,
        first_sample_error=None,
        name=dataset_name,
        description=dataset_description,
        accepts_samples=_accepts_appended_samples(payload),
    )


def _store_local_metadata_entry(
    key: tuple[str, int, int],
    entry: _LocalDatasetCacheEntry,
) -> None:
    """Insert or update a cache entry while enforcing the bounded LRU limit."""
    with _LOCAL_METADATA_CACHE_LOCK:
        _LOCAL_METADATA_CACHE[key] = entry
        _LOCAL_METADATA_CACHE.move_to_end(key)
        while len(_LOCAL_METADATA_CACHE) > _LOCAL_METADATA_CACHE_MAX_ENTRIES:
            _LOCAL_METADATA_CACHE.popitem(last=False)


def _local_metadata_cache_key(path: Path) -> tuple[str, int, int]:
    """Return the mtime-and-size cache key for a local JSON dataset file."""
    resolved = path.resolve()
    stat = resolved.stat()
    return (str(resolved), stat.st_mtime_ns, stat.st_size)


def _get_local_dataset_metadata(path: Path) -> _LocalDatasetCacheEntry:
    """Return cached metadata + first sample for ``path``, parsing at most once."""
    key = _local_metadata_cache_key(path)
    with _LOCAL_METADATA_CACHE_LOCK:
        cached = _LOCAL_METADATA_CACHE.get(key)
        if cached is not None:
            _LOCAL_METADATA_CACHE.move_to_end(key)
            return cached

    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        entry = _LocalDatasetCacheEntry(
            sample_count=None,
            first_sample=None,
            first_task_id=None,
            first_sample_error=str(exc),
        )
        _store_local_metadata_entry(key, entry)
        return entry

    entry = _build_local_metadata_entry(payload)
    _store_local_metadata_entry(key, entry)
    return entry


def _estimate_sample_count(path: Path) -> int | None:
    """Estimate the number of samples in a local JSON dataset file.

    Args:
        path: Path to the JSON file.

    Returns:
        Sample count, or None if the file cannot be parsed.
    """
    try:
        return _get_local_dataset_metadata(path).sample_count
    except (OSError, ValueError):
        return None


def _is_under_tenant_dataset_root(path: Path, tenant_id: str | None) -> bool:
    """Return True if ``path`` resolves strictly inside the tenant's dataset dir."""
    if tenant_id is None:
        return False
    safe_tenant = sanitize_tenant_id(tenant_id)
    tenant_root = tenant_dataset_dir(safe_tenant, create=False).resolve()
    try:
        path.resolve().relative_to(tenant_root)
        return True
    except ValueError:
        return False


def list_local_datasets(tenant_id: str | None = None) -> list[dict[str, Any]]:
    """Discover and return local JSON dataset files from known directories.

    Scans ``_local_dataset_roots()`` recursively for ``*.json`` files,
    deduplicates by workspace-relative ID, and estimates sample counts.

    Returns:
        Sorted list of dataset option dicts.
    """
    options: list[dict[str, Any]] = []
    for root in _local_dataset_roots(tenant_id):
        for json_path in sorted(root.rglob("*.json")):
            entry: _LocalDatasetCacheEntry | None = None
            try:
                entry = _get_local_dataset_metadata(json_path)
            except (OSError, ValueError):
                entry = None
            options.append(
                {
                    "id": _safe_relative_id(json_path),
                    "name": (
                        entry.name
                        if entry and entry.name
                        else json_path.stem.replace("_", " ")
                    ),
                    "source": "local",
                    "description": (
                        entry.description
                        if entry and entry.description
                        else f"Local JSON dataset ({json_path.parent.name})"
                    ),
                    "sample_count": entry.sample_count if entry else None,
                    "writable": bool(
                        entry
                        and entry.accepts_samples
                        and _is_under_tenant_dataset_root(json_path, tenant_id)
                    ),
                }
            )
    dedup: dict[str, dict[str, Any]] = {}
    for option in options:
        dedup[option["id"]] = option
    return sorted(dedup.values(), key=lambda x: x["id"])


def list_eval_sets() -> list[dict[str, Any]]:
    """Return predefined evaluation sets from the ``evaluation.eval_sets`` config
    section.

    Returns:
        Sorted list of eval set dicts with ``id``, ``name``,
        ``description``, and ``datasets`` keys.
    """
    config = _load_eval_config()
    eval_sets_config = config.get("evaluation", {}).get("eval_sets", {})

    if not isinstance(eval_sets_config, dict):
        return []

    eval_sets: list[dict[str, Any]] = []
    for set_id, set_config in eval_sets_config.items():
        if not isinstance(set_config, dict):
            continue

        eval_sets.append(
            {
                "id": str(set_id),
                "name": set_config.get("name", str(set_id).replace("_", " ").title()),
                "description": set_config.get("description", ""),
                "datasets": set_config.get("datasets", []),
            }
        )

    return sorted(eval_sets, key=lambda x: x["id"])


# ---------------------------------------------------------------------------
# Dataset loading
# ---------------------------------------------------------------------------


def _is_under_allowed_root(path: Path, tenant_id: str | None = None) -> bool:
    """Check whether a resolved path falls under an allowed dataset root.

    Args:
        path: File path to check.

    Returns:
        True if the path is within a known dataset directory.
    """
    resolved = path.resolve()
    for root in _local_dataset_roots(tenant_id):
        try:
            resolved.relative_to(root.resolve())
            return True
        except ValueError:
            continue
    return False


def _resolve_local_dataset(dataset_ref: str, tenant_id: str | None = None) -> Path:
    """Resolve a local dataset reference to a JSON file path under an allowed root.

    Args:
        dataset_ref: Dataset ID string matching a known local dataset.

    Returns:
        Resolved filesystem path to the JSON file.

    Raises:
        ValueError: If the dataset is not found or is outside allowed roots.
    """
    if not dataset_ref or "\x00" in dataset_ref:
        raise ValueError(f"Local dataset not found or not allowed: {dataset_ref}")

    try:
        candidate = (_WORKSPACE_ROOT / dataset_ref).resolve()
    except (OSError, ValueError) as exc:
        raise ValueError(
            f"Local dataset not found or not allowed: {dataset_ref}"
        ) from exc

    if (
        candidate.exists()
        and candidate.is_file()
        and candidate.suffix == ".json"
        and _is_under_allowed_root(candidate, tenant_id)
    ):
        return candidate

    raise ValueError(f"Local dataset not found or not allowed: {dataset_ref}")


# ---------------------------------------------------------------------------
# Tenant-scoped local dataset mutations (atomic write + per-file locking)
# ---------------------------------------------------------------------------


def sanitize_dataset_slug(name: str) -> str:
    """Return a filesystem-safe lowercase slug for a local dataset filename."""
    cleaned = _SLUG_NON_ALNUM_RE.sub("_", name.strip().lower()).strip("._-")
    slug = cleaned[:_MAX_DATASET_SLUG_LEN].strip("._-")
    if not slug or slug in {".", ".."}:
        raise ValueError("Dataset name must contain at least one letter or number")
    return slug


def _file_lock(resolved_path: Path) -> threading.Lock:
    """Return a process-wide mutex dedicated to ``resolved_path``."""
    key = str(resolved_path)
    with _DATASET_FILE_LOCKS_GUARD:
        lock = _DATASET_FILE_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _DATASET_FILE_LOCKS[key] = lock
        return lock


def _atomic_write_json(path: Path, payload: Any) -> None:
    """Atomically write ``payload`` as UTF-8 JSON to ``path``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.stem}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(serialized)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
        raise


def _resolve_writable_local_dataset(dataset_ref: str, tenant_id: str) -> Path:
    """Resolve ``dataset_ref`` to an existing JSON file under ``tenant_dataset_dir``.

    Rejects path traversal, symlinks escaping the tenant root, read-only
    fixture/legacy roots, and repository dataset identifiers with
    :class:`DatasetWriteForbiddenError`.
    """
    if not dataset_ref or "\x00" in dataset_ref or "\\" in dataset_ref:
        raise DatasetWriteForbiddenError(
            "Invalid local dataset identifier for write operation"
        )

    raw_path = Path(dataset_ref)
    if raw_path.is_absolute() or ".." in raw_path.parts:
        raise DatasetWriteForbiddenError(
            "Path traversal or absolute paths are not permitted for dataset writes"
        )

    safe_tenant = sanitize_tenant_id(tenant_id)
    tenant_root = tenant_dataset_dir(safe_tenant, create=False).resolve()

    try:
        candidate = (_WORKSPACE_ROOT / raw_path).resolve()
    except (OSError, ValueError) as exc:
        raise DatasetWriteForbiddenError(
            "Invalid local dataset path for write operation"
        ) from exc

    if candidate.suffix != ".json":
        raise DatasetWriteForbiddenError(
            "Writes are only permitted to tenant-scoped local JSON datasets"
        )

    try:
        candidate.relative_to(tenant_root)
    except ValueError as exc:
        raise DatasetWriteForbiddenError(
            "Writes are only permitted inside the tenant dataset directory"
        ) from exc

    if not candidate.exists() or not candidate.is_file():
        raise DatasetNotFoundError(f"Local dataset not found: {dataset_ref}")

    return candidate


def _build_curated_sample(
    *,
    inputs: dict[str, Any],
    expected_output: Any = None,
    source_run_id: str | None = None,
    workflow_name: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a normalized dataset sample compatible with ``match_workflow_dataset``."""
    sample_id = (
        f"run-{source_run_id}-{uuid4().hex[:8]}"
        if source_run_id
        else f"sample-{uuid4().hex[:10]}"
    )
    sample: dict[str, Any] = {
        "id": sample_id,
        "inputs": copy.deepcopy(inputs),
    }
    if expected_output is not None:
        sample["expected_output"] = copy.deepcopy(expected_output)
    if source_run_id:
        sample["source_run_id"] = source_run_id
    if workflow_name:
        sample["workflow_name"] = workflow_name
    if metadata:
        sample["metadata"] = copy.deepcopy(metadata)
    return sample


def create_local_dataset(
    *,
    name: str,
    description: str = "",
    tenant_id: str,
    initial_sample: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], int | None, dict[str, Any] | None]:
    """Create a new tenant-scoped local JSON dataset under ``tenant_dataset_dir``.

    Optionally stores ``initial_sample`` atomically in the same write.
    Invalidates :data:`_LOCAL_METADATA_CACHE` after writing.
    """
    display_name = name.strip()
    if not display_name:
        raise ValueError("Dataset name must not be empty")
    slug = sanitize_dataset_slug(display_name)
    safe_tenant = sanitize_tenant_id(tenant_id)
    tenant_root = tenant_dataset_dir(safe_tenant, create=True).resolve()
    target_path = (tenant_root / f"{slug}.json").resolve()

    try:
        target_path.relative_to(tenant_root)
    except ValueError as exc:
        raise DatasetWriteForbiddenError(
            "Dataset target escaped tenant dataset directory"
        ) from exc

    samples: list[dict[str, Any]] = []
    stored_sample: dict[str, Any] | None = None
    sample_index: int | None = None
    if initial_sample is not None:
        stored_sample = _build_curated_sample(
            inputs=initial_sample["inputs"],
            expected_output=initial_sample.get("expected_output"),
            source_run_id=initial_sample.get("source_run_id"),
            workflow_name=initial_sample.get("workflow_name"),
            metadata=initial_sample.get("metadata"),
        )
        samples.append(stored_sample)
        sample_index = 0

    clean_description = description.strip()
    payload: dict[str, Any] = {
        "name": display_name,
        "description": clean_description,
        "samples": samples,
    }

    with _file_lock(target_path):
        if target_path.exists():
            raise DatasetAlreadyExistsError(
                f"Local dataset '{slug}.json' already exists"
            )
        _atomic_write_json(target_path, payload)

    _clear_local_dataset_cache()

    dataset_option: dict[str, Any] = {
        "id": _safe_relative_id(target_path),
        "name": display_name,
        "source": "local",
        "description": (
            clean_description or f"Local JSON dataset ({target_path.parent.name})"
        ),
        "sample_count": len(samples),
        "writable": True,
    }
    return dataset_option, sample_index, stored_sample


def append_local_dataset_sample(
    dataset_ref: str,
    *,
    inputs: dict[str, Any],
    expected_output: Any = None,
    source_run_id: str | None = None,
    workflow_name: str | None = None,
    metadata: dict[str, Any] | None = None,
    tenant_id: str,
) -> tuple[dict[str, Any], int, dict[str, Any]]:
    """Atomically append a curated sample to an existing tenant-scoped dataset.

    Acquires a per-file lock, updates the JSON structure in place via atomic
    temp-file rename, and invalidates :data:`_LOCAL_METADATA_CACHE`.
    """
    target_path = _resolve_writable_local_dataset(dataset_ref, tenant_id)
    stored_sample = _build_curated_sample(
        inputs=inputs,
        expected_output=expected_output,
        source_run_id=source_run_id,
        workflow_name=workflow_name,
        metadata=metadata,
    )

    dataset_name = target_path.stem.replace("_", " ")
    dataset_description = f"Local JSON dataset ({target_path.parent.name})"

    with _file_lock(target_path):
        if not target_path.exists() or not target_path.is_file():
            raise DatasetNotFoundError(f"Local dataset not found: {dataset_ref}")
        try:
            payload = json.loads(target_path.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise ValueError(
                f"Existing local dataset is not valid JSON: {dataset_ref}"
            ) from exc

        if not _accepts_appended_samples(payload):
            raise DatasetWriteForbiddenError(
                "Samples can only be added to a dataset that keeps them in a "
                "'samples' list; create a new dataset instead"
            )
        raw_name = payload.get("name")
        if isinstance(raw_name, str) and raw_name.strip():
            dataset_name = raw_name.strip()
        raw_desc = payload.get("description")
        if isinstance(raw_desc, str) and raw_desc.strip():
            dataset_description = raw_desc.strip()

        entries: list[Any] = payload["samples"]
        sample_index = len(entries)
        entries.append(stored_sample)
        sample_count = len(entries)

        _atomic_write_json(target_path, payload)

    _clear_local_dataset_cache()

    dataset_option: dict[str, Any] = {
        "id": _safe_relative_id(target_path),
        "name": dataset_name,
        "source": "local",
        "description": dataset_description,
        "sample_count": sample_count,
        "writable": True,
    }
    return dataset_option, sample_index, stored_sample


def _sample_from_list(
    entries: list[Any], sample_index: int
) -> tuple[dict[str, Any], str | None]:
    """Return ``(sample_dict, task_id)`` for the clamped index within ``entries``.

    Non-dict entries are wrapped as ``{"value": entry}`` and keyed by index.
    Assumes ``entries`` is non-empty.
    """
    idx = min(max(sample_index, 0), len(entries) - 1)
    sample = entries[idx]
    if isinstance(sample, dict):
        return sample, str(sample.get("task_id") or sample.get("id") or idx)
    return {"value": sample}, str(idx)


def _extract_sample(data: Any, sample_index: int) -> tuple[dict[str, Any], str | None]:
    """Extract a single sample from parsed JSON dataset data.

    Supports top-level lists, or dicts with ``tasks``/``samples``/``items``
    keys containing lists.

    Args:
        data: Parsed JSON data (list or dict).
        sample_index: Zero-based index of the desired sample.

    Returns:
        A 2-tuple of ``(sample_dict, task_id_string)``.

    Raises:
        ValueError: If the data format is unsupported or empty.
    """
    if isinstance(data, list):
        if not data:
            raise ValueError("Dataset has no samples")
        return _sample_from_list(data, sample_index)

    if isinstance(data, dict):
        for key in ("tasks", "samples", "items"):
            entries = data.get(key)
            if isinstance(entries, list) and entries:
                return _sample_from_list(entries, sample_index)
        return data, str(data.get("task_id") or data.get("id") or "0")

    raise ValueError("Unsupported dataset format; expected JSON object or array")


def _extract_all_samples(data: Any) -> list[dict[str, Any]]:
    """Return the full list of samples from parsed local dataset JSON.

    Supports top-level lists, or dicts with ``tasks``/``samples``/``items``
    keys containing lists. Falls back to a single-item list when the
    payload is a standalone dict.

    Args:
        data: Parsed JSON payload (list or dict).

    Returns:
        List of sample-shaped dicts; non-dict items are wrapped as
        ``{"value": item}`` for schema consistency.

    Raises:
        ValueError: If the data format is unsupported.
    """
    if isinstance(data, list):
        return [item if isinstance(item, dict) else {"value": item} for item in data]

    if isinstance(data, dict):
        for key in ("tasks", "samples", "items"):
            entries = data.get(key)
            if isinstance(entries, list):
                return [
                    entry if isinstance(entry, dict) else {"value": entry}
                    for entry in entries
                ]
        return [data]

    raise ValueError("Unsupported dataset format; expected JSON object or array")


def _resolve_golden_output_text(
    sample: dict[str, Any],
    dataset_path: Path,
    tenant_id: str | None = None,
) -> tuple[dict[str, Any], str | None]:
    """Inline a sample's ``golden_output_path`` file as ``golden_output_text``.

    Local dataset samples may reference their expected/golden output as a file
    path relative to the dataset file (see
    ``datasets/default/golden_cases.json``).  The scoring pipeline
    (:func:`~agentic_v2.scoring.scoring_criteria._extract_expected_text`) only
    reads inline text keys, so the reference must be resolved at load time or
    correctness/similarity scoring silently runs against empty expected text.

    Golden files that capture a full run envelope are reduced to their
    ``final_output`` subtree and serialized with the same null-stripping used
    for generated outputs, so the two sides tokenize symmetrically.

    Args:
        sample: The raw dataset sample dict (never mutated).
        dataset_path: Absolute path of the dataset JSON file.
        tenant_id: Optional tenant scope for allowed-root checks.

    Returns:
        ``(sample_with_golden_output_text, error)``.  On any resolution
        failure the original sample is returned with a human-readable
        ``error`` for the caller to log and surface in dataset metadata.
    """
    golden_ref = sample.get("golden_output_path")
    if golden_ref is None:
        return sample, None
    if not isinstance(golden_ref, str) or not golden_ref.strip():
        return sample, f"golden_output_path is not a usable path: {golden_ref!r}"
    if isinstance(sample.get(GOLDEN_OUTPUT_TEXT_KEY), str):
        return sample, None
    if isinstance(sample.get("expected_output"), str):
        # Inline expected_output wins precedence in _extract_expected_text;
        # skip the file read so nobody mistakes the golden for the scored text.
        return sample, None

    try:
        golden_path = (dataset_path.parent / golden_ref).resolve()
        if not _is_under_allowed_root(golden_path, tenant_id):
            return sample, f"golden_output_path escapes dataset roots: {golden_ref}"
        if golden_path.stat().st_size > _GOLDEN_MAX_BYTES:
            return sample, (
                f"golden_output_path exceeds {_GOLDEN_MAX_BYTES} bytes: {golden_ref}"
            )
        raw = golden_path.read_text(encoding="utf-8")
    except (OSError, ValueError) as exc:
        # ValueError covers NUL-byte paths (Path.resolve) and UnicodeDecodeError
        # (a subclass) from non-UTF-8 goldens. Only the exception class is
        # recorded — the full message can leak absolute server paths into
        # metadata that is persisted and served to clients.
        return sample, (
            f"golden_output_path unreadable: {golden_ref} " f"({type(exc).__name__})"
        )

    try:
        parsed: Any = json.loads(raw)
    except ValueError:
        golden_text = raw
    else:
        if isinstance(parsed, dict) and "final_output" in parsed:
            parsed = parsed["final_output"]
        if not has_content_leaves(parsed):
            # A golden captured from a failed run (final_output null/{}, or
            # nested-hollow like {"review": {"body": null}}) must record an
            # error — serialized structural keys would otherwise tokenize and
            # silently score against garbage expected text.
            return sample, (
                f"golden_output_path resolved to empty golden content: {golden_ref}"
            )
        golden_text = serialize_output_text(parsed)

    if not has_scoring_tokens(golden_text):
        # Catches hollow envelopes that null-strip to "{}"/"[]" as well as
        # whitespace-only text: a golden with zero scoring tokens would let
        # correctness/similarity silently run against garbage while
        # expected_text_present claims otherwise.
        return sample, (
            f"golden_output_path resolved to empty golden content: {golden_ref}"
        )
    return {**sample, GOLDEN_OUTPUT_TEXT_KEY: golden_text}, None


def _attach_golden_output(
    sample: dict[str, Any],
    meta: dict[str, Any],
    *,
    dataset_path: Path,
    tenant_id: str | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Resolve a sample's golden reference and record failures in metadata.

    Returns new ``(sample, meta)`` dicts; a failed resolution adds a
    ``golden_output_error`` key to the metadata and logs a warning so the
    degraded scoring input is visible instead of silent.
    """
    resolved_sample, golden_error = _resolve_golden_output_text(
        sample, dataset_path, tenant_id
    )
    if golden_error is None:
        return resolved_sample, meta
    logger.warning(
        "Dataset %s sample %s: %s",
        meta.get("dataset_id"),
        meta.get("sample_index"),
        golden_error,
    )
    return resolved_sample, {**meta, "golden_output_error": golden_error}


def load_local_dataset_sample(
    dataset_ref: str, sample_index: int = 0, tenant_id: str | None = None
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Load a single sample from a local JSON dataset file.

    Args:
        dataset_ref: Dataset ID matching a known local dataset.
        sample_index: Zero-based sample index within the dataset.

    Returns:
        A 2-tuple of ``(sample_dict, metadata_dict)``.

    Raises:
        ValueError: If the dataset is not found or the format is unsupported.
    """
    path = _resolve_local_dataset(dataset_ref, tenant_id)
    if sample_index == 0:
        entry = _get_local_dataset_metadata(path)
        if entry.first_sample is None:
            raise ValueError(entry.first_sample_error or "Dataset has no samples")
        sample = copy.deepcopy(entry.first_sample)
        task_id = entry.first_task_id
        sample_count = entry.sample_count
    else:
        cache_key = _local_metadata_cache_key(path)
        payload = json.loads(path.read_text(encoding="utf-8"))
        sample, task_id = _extract_sample(payload, sample_index)
        sample_count = _sample_count_from_payload(payload)
        _store_local_metadata_entry(cache_key, _build_local_metadata_entry(payload))
    meta = {
        "source": "local",
        "dataset_id": dataset_ref,
        "dataset_path": _safe_relative_id(path),
        "sample_index": sample_index,
        "task_id": task_id,
        "sample_count": sample_count,
    }
    return _attach_golden_output(sample, meta, dataset_path=path, tenant_id=tenant_id)


def load_local_dataset_samples(
    dataset_ref: str,
    offset: int = 0,
    limit: int = 20,
    tenant_id: str | None = None,
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Load a paginated batch of samples from a local JSON dataset in one call.

    Reads the JSON file once and slices the in-memory list, avoiding the
    O(n^2) re-read pattern that per-index callers would otherwise incur.

    Args:
        dataset_ref: Dataset ID matching a known local dataset.
        offset: Zero-based start index of the page.
        limit: Maximum number of samples to return.

    Returns:
        List of ``(sample_dict, metadata_dict)`` tuples whose
        ``sample_index`` values are absolute (not page-local).

    Raises:
        ValueError: If the dataset is not found or the format is unsupported.
    """
    path = _resolve_local_dataset(dataset_ref, tenant_id)
    payload = json.loads(path.read_text(encoding="utf-8"))
    all_samples = _extract_all_samples(payload)
    sample_count = len(all_samples)

    start = max(offset, 0)
    end = min(start + max(limit, 0), sample_count)
    page = all_samples[start:end]

    results: list[tuple[dict[str, Any], dict[str, Any]]] = []
    relative_path = _safe_relative_id(path)
    for local_idx, sample in enumerate(page):
        absolute_index = start + local_idx
        task_id = str(sample.get("task_id") or sample.get("id") or absolute_index)
        meta = {
            "source": "local",
            "dataset_id": dataset_ref,
            "dataset_path": relative_path,
            "sample_index": absolute_index,
            "task_id": task_id,
            "sample_count": sample_count,
        }
        results.append(
            _attach_golden_output(sample, meta, dataset_path=path, tenant_id=tenant_id)
        )
    return results


def rehydrate_dataset_sample(
    dataset_meta: dict[str, Any] | None,
    tenant_id: str | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    """Re-load the dataset sample referenced by stored run-log metadata.

    Replay-style evaluation (``POST /api/runs/{filename}/evaluate`` and the
    eval comparison endpoint) starts from a persisted run log, which stores
    only dataset *metadata* -- not the sample itself.  Without the sample the
    scorer has no expected/golden text, so replayed scores silently lose the
    overlap term.  This restores the sample for local datasets (the only
    source guaranteed to be on disk); repository-backed benchmarks are
    skipped so a replay never triggers a network fetch.

    Wrong-sample protection: a ``sample_index`` that is present but
    unparseable is an error (never a silent index-0 guess), and when the
    stored metadata carries a ``task_id`` it must match the reloaded
    sample's -- a dataset file that shrank or was reordered since the run
    must not silently swap in a different task's golden.

    Args:
        dataset_meta: The ``dataset`` metadata dict persisted on the run log.
        tenant_id: Optional tenant scope for dataset root resolution.

    Returns:
        ``(sample, error)``.  ``sample`` is the re-loaded dict (with
        ``golden_output_text`` inlined when it references a golden file), or
        ``None`` when the metadata does not reference a local dataset or the
        reload failed.  ``error`` is a human-readable reason for callers to
        surface in the evaluation payload whenever rehydration degraded:
        reload failure, index/task mismatch, or a golden that no longer
        resolves.
    """
    if not isinstance(dataset_meta, dict) or dataset_meta.get("source") != "local":
        return None, None
    dataset_id = dataset_meta.get("dataset_id")
    if not isinstance(dataset_id, str) or not dataset_id:
        return None, None

    raw_index = dataset_meta.get("sample_index", 0)
    try:
        sample_index = int(raw_index if raw_index is not None else 0)
    except (TypeError, ValueError):
        error = f"stored sample_index is unusable: {raw_index!r}"
        logger.warning("Rehydration of %s failed: %s", dataset_id, error)
        return None, error

    try:
        sample, meta = load_local_dataset_sample(dataset_id, sample_index, tenant_id)
    except (OSError, ValueError) as exc:
        error = f"dataset could not be reloaded ({type(exc).__name__})"
        logger.warning(
            "Rehydration of %s[%s] failed: %s", dataset_id, sample_index, exc
        )
        return None, error

    stored_task_id = dataset_meta.get("task_id")
    reloaded_task_id = meta.get("task_id")
    # str() both sides: numeric task ids (e.g. GSM8K) are stored as ints and
    # must not silently bypass the verification.
    stored_task_str = "" if stored_task_id is None else str(stored_task_id).strip()
    if stored_task_str and str(reloaded_task_id) != stored_task_str:
        error = (
            f"task_id mismatch: run was scored against {stored_task_str!r} but "
            f"index {sample_index} now resolves to {reloaded_task_id!r}"
        )
        logger.warning("Rehydration of %s[%s]: %s", dataset_id, sample_index, error)
        return None, error

    return sample, meta.get("golden_output_error")


def load_repository_dataset_sample(
    dataset_id: str, sample_index: int = 0
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Load a single sample from a repository-backed benchmark dataset.

    Uses ``tools.agents.benchmarks.loader.load_benchmark`` to fetch data
    from HuggingFace or GitHub.

    Args:
        dataset_id: Benchmark registry dataset identifier.
        sample_index: Zero-based sample index.

    Returns:
        A 2-tuple of ``(sample_dict, metadata_dict)``.

    Raises:
        ValueError: If the dataset cannot be loaded or has no samples.
    """
    try:
        from tools.agents.benchmarks.loader import load_benchmark

        tasks = load_benchmark(benchmark_id=dataset_id, limit=max(sample_index + 1, 1))
        if not tasks:
            raise ValueError(
                f"No samples returned for repository dataset '{dataset_id}'"
            )
        index = min(max(sample_index, 0), len(tasks) - 1)
        task = tasks[index]
        sample = task.to_dict() if hasattr(task, "to_dict") else asdict(task)
        meta = {
            "source": "repository",
            "dataset_id": dataset_id,
            "sample_index": index,
            "task_id": sample.get("task_id"),
            "benchmark_id": sample.get("benchmark_id", dataset_id),
            "sample_count": _repository_sample_count(dataset_id, fallback=len(tasks)),
        }
        return sample, meta
    except (ImportError, ValueError, KeyError, OSError, TypeError) as exc:
        raise ValueError(
            f"Unable to load repository dataset '{dataset_id}'. "
            "Choose a local JSON dataset or ensure benchmark dependencies are available."
        ) from exc


def _repository_sample_count(dataset_id: str, fallback: int) -> int:
    """Return the canonical size of a repository dataset.

    Looks up ``BENCHMARK_DEFINITIONS[dataset_id].size`` as the authoritative
    count. Falls back to the caller-supplied value when the registry is
    unavailable (e.g. optional benchmark extras not installed) or the
    dataset id is unknown.

    Args:
        dataset_id: Benchmark registry identifier.
        fallback: Size to use when the registry lookup fails.

    Returns:
        Integer sample count. Never raises.
    """
    try:
        from tools.agents.benchmarks.datasets import BENCHMARK_DEFINITIONS

        definition = BENCHMARK_DEFINITIONS.get(dataset_id)
        if definition is not None:
            size = getattr(definition, "size", None)
            if isinstance(size, int) and size > 0:
                return size
    except (ImportError, AttributeError, TypeError) as exc:
        logger.debug("Benchmark registry unavailable for %s: %s", dataset_id, exc)
    return fallback


def load_repository_dataset_samples(
    dataset_id: str, offset: int = 0, limit: int = 20
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Load a paginated batch of samples from a repository dataset in one call.

    The underlying ``load_benchmark`` helper supports ``offset`` and
    ``limit`` natively, so one call fetches the whole page (no N+1 loop).

    Args:
        dataset_id: Benchmark registry identifier.
        offset: Zero-based start index of the page.
        limit: Maximum number of samples to return.

    Returns:
        List of ``(sample_dict, metadata_dict)`` tuples whose
        ``sample_index`` values are absolute (not page-local).

    Raises:
        ValueError: If the benchmark cannot be loaded, the dataset is
            unknown to the registry, or an in-range page came back empty
            (cache missing/expired and the network fetch failed).
    """
    page_start = max(offset, 0)
    try:
        from tools.agents.benchmarks.loader import load_benchmark

        tasks = load_benchmark(
            benchmark_id=dataset_id, offset=page_start, limit=max(limit, 0)
        )
        sample_count = _repository_sample_count(dataset_id, fallback=len(tasks))

        results: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for local_idx, task in enumerate(tasks):
            sample = task.to_dict() if hasattr(task, "to_dict") else asdict(task)
            absolute_index = page_start + local_idx
            meta = {
                "source": "repository",
                "dataset_id": dataset_id,
                "sample_index": absolute_index,
                "task_id": sample.get("task_id"),
                "benchmark_id": sample.get("benchmark_id", dataset_id),
                "sample_count": sample_count,
            }
            results.append((sample, meta))
    except (ImportError, ValueError, KeyError, OSError, TypeError) as exc:
        raise ValueError(
            f"Unable to load repository dataset '{dataset_id}'. "
            "Choose a local JSON dataset or ensure benchmark dependencies are available."
        ) from exc

    # Listing honesty: the registry advertises samples for this in-range page,
    # so an empty batch means the load failed (expired cache + failed network
    # fetch) — surface it instead of returning [] as if the dataset were
    # empty. Paging past the end stays a legitimate empty page, and an
    # unknown registry (fallback size 0) stays lenient.
    if not results and limit > 0 and page_start < sample_count:
        raise ValueError(
            f"repository dataset '{dataset_id}' returned no samples: local cache "
            "is missing/expired and the network fetch failed; retry with connectivity"
        )
    return results
