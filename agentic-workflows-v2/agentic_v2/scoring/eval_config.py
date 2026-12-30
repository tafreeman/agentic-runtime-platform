"""Loader for the evaluation YAML configuration.

This is scoring-domain configuration (rubric versions, dataset weights, pass
thresholds) consumed by the scoring logic in this package. It was extracted from
``agentic_v2.server.datasets`` so that the scoring package has no dependency on
the server transport layer; ``server`` now imports this loader from ``scoring``
(server -> scoring), not the reverse. See ADR-0007.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import yaml

from ..models.model_registry import _resolve_project_root

logger = logging.getLogger(__name__)


def _resolve_eval_config_path(project_root: Path) -> Path:
    """Resolve the path to ``evaluation.yaml`` under the project root.

    Args:
        project_root: Resolved project root directory.

    Returns:
        Path to the evaluation config file (may not exist on disk).
    """
    candidates = [
        project_root / "agentic_v2" / "config" / "defaults" / "evaluation.yaml",
        project_root / "src" / "agentic_v2" / "config" / "defaults" / "evaluation.yaml",
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return candidates[0]


_PROJECT_ROOT = _resolve_project_root()
_EVAL_CONFIG_PATH = _resolve_eval_config_path(_PROJECT_ROOT)


def _load_eval_config() -> dict[str, Any]:
    """Load and parse the evaluation YAML configuration file.

    Returns:
        Parsed config dict, or empty dict if the file is missing or invalid.
    """
    if not _EVAL_CONFIG_PATH.exists():
        return {}
    try:
        with _EVAL_CONFIG_PATH.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
            return data if isinstance(data, dict) else {}
    except (OSError, yaml.YAMLError, ValueError) as exc:
        logger.warning("Failed to load evaluation config: %s", exc)
        return {}


def scoring_section(config: dict[str, Any]) -> dict[str, Any]:
    """Return ``config["evaluation"]["scoring"]``, or ``{}`` when absent/falsy.

    Takes the loaded config rather than loading it, so callers keep their own
    ``_load_eval_config`` reference (tests patch it per module).
    """
    return (config.get("evaluation") or {}).get("scoring") or {}
