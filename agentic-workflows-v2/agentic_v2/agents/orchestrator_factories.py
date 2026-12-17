"""Task-input factories for :mod:`.orchestrator`.

The orchestrator turns a free-form subtask description into the concrete
``TaskInput`` subclass each managed agent expects. These factories provide the
built-in mappings (reviewer -> :class:`CodeReviewInput`, coder ->
:class:`CodeGenerationInput`) and the one-time registration that wires them
onto :class:`OrchestratorAgent`.

All cross-module imports are deferred to call time, mirroring the original
in-method imports, so this module stays free of import-time coupling to the
contracts layer and the concrete agents (and so importing it never re-enters
:mod:`.orchestrator`).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any


def _reviewer_input_factory(description: str) -> Any:
    """Create CodeReviewInput for subtasks."""
    from ..contracts import CodeReviewInput

    return CodeReviewInput(
        code=f"# Task: {description}\n# (code to be reviewed)",
        language="python",
        context={"subtask_description": description},
    )


def _coder_input_factory(description: str) -> Any:
    """Create CodeGenerationInput for subtasks."""
    from ..contracts import CodeGenerationInput

    return CodeGenerationInput(
        description=description,
        language="python",
    )


def _register_default_factories(
    register: Callable[[type, Callable[[str], Any]], None],
) -> None:
    """Register default task input factories for built-in agent types.

    *register* is ``OrchestratorAgent.register_task_input_factory``; taking it
    as an argument keeps this module from importing :mod:`.orchestrator`.
    """
    from .coder import CoderAgent
    from .reviewer import ReviewerAgent

    register(ReviewerAgent, _reviewer_input_factory)
    register(CoderAgent, _coder_input_factory)
