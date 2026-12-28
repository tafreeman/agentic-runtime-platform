"""Stream state merging helpers for LangGraph node updates.

Incrementally merges node update payloads (context, outputs, steps, errors)
into a mutable aggregate state dict produced by :func:`_stream_and_run`.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

_FAILED_TASK_NOTE = re.compile(r"During task with name '([^']+)'")


def _merge_stream_state(
    aggregated: dict[str, Any], node_update: Mapping[str, Any]
) -> None:
    """Merge a streamed LangGraph node update into the aggregate run state.

    Incrementally updates ``context``, ``outputs``, ``steps``, and
    ``errors`` in the ``aggregated`` dict.  Step data is merged
    key-by-key so partial updates do not overwrite earlier fields.

    Args:
        aggregated: Mutable aggregate state dict (modified in place).
        node_update: Single LangGraph stream update mapping.
    """
    for payload in node_update.values():
        if isinstance(payload, Mapping):
            _merge_stream_payload(aggregated, payload)


def _merge_stream_payload(
    aggregated: dict[str, Any], payload: Mapping[str, Any]
) -> None:
    """Merge one stream payload's context/outputs/steps/errors into aggregate state."""
    context = payload.get("context")
    if isinstance(context, Mapping):
        aggregated.setdefault("context", {}).update(context)

    outputs = payload.get("outputs")
    if isinstance(outputs, Mapping):
        aggregated.setdefault("outputs", {}).update(outputs)

    steps = payload.get("steps")
    if isinstance(steps, Mapping):
        _merge_step_updates(aggregated.setdefault("steps", {}), steps)

    errors = payload.get("errors")
    if isinstance(errors, list):
        aggregated_errors = aggregated.setdefault("errors", [])
        for err in errors:
            if err:
                aggregated_errors.append(str(err))


def _merge_step_updates(
    aggregated_steps: dict[str, Any], steps: Mapping[str, Any]
) -> None:
    """Merge a step-update mapping into ``aggregated_steps`` key-by-key.

    Existing step dicts are copied and updated so partial updates do not
    overwrite previously-streamed fields.
    """
    for step_name, step_data in steps.items():
        if not isinstance(step_data, Mapping):
            continue
        existing = aggregated_steps.get(step_name)
        if isinstance(existing, dict):
            merged = dict(existing)
            merged.update(step_data)
            aggregated_steps[step_name] = merged
        else:
            aggregated_steps[step_name] = dict(step_data)


def _unfinished_steps_update(
    planned: Iterable[str],
    recorded: Mapping[str, Any],
    error: Exception,
) -> dict[str, Any]:
    """Build a node update for the planned steps a broken stream left unfinished.

    Args:
        planned: Step names from the workflow definition, in plan order.
        recorded: Step data already received from the stream.
        error: Exception that ended the stream.  LangGraph names the node
            that raised in an exception note.

    Returns:
        A node update marking the step that raised ``failed`` and every other
        step without a result ``skipped``.
    """
    raised = {
        name
        for note in getattr(error, "__notes__", [])
        for name in _FAILED_TASK_NOTE.findall(note)
    }
    steps: dict[str, Any] = {}
    for name in planned:
        if name in raised:
            steps[name] = {
                "status": "failed",
                "error": str(error) or type(error).__name__,
                "error_type": type(error).__name__,
            }
        elif name not in recorded:
            steps[name] = {
                "status": "skipped",
                "metadata": {
                    "skip_reason": "run failed before this step reported a result"
                },
            }
    return {"unfinished": {"steps": steps}}


def _cancelled_steps_update(
    planned: Iterable[str],
    recorded: Mapping[str, Any],
    last_status_by_step: Mapping[str, str],
) -> dict[str, Any]:
    """Build a node update for a cooperatively cancelled stream.

    Any step currently active (``running``, ``pending``, or ``retrying``) is
    marked ``cancelled``. Any planned step that never started is marked
    ``skipped``. Already completed steps (``success``, ``failed``, ``skipped``)
    are preserved untouched.
    """
    active_statuses = {"running", "pending", "retrying"}
    steps: dict[str, Any] = {}
    seen: set[str] = set()

    for name, step_data in recorded.items():
        seen.add(name)
        status = (
            str(step_data.get("status", "")).strip().lower()
            if isinstance(step_data, Mapping)
            else ""
        )
        if status in active_statuses or last_status_by_step.get(name) == "running":
            steps[name] = {
                "status": "cancelled",
                "error": "Workflow cancelled by user",
                "error_type": "CancelledError",
            }

    for name, status in last_status_by_step.items():
        if name in steps or name in seen:
            continue
        if status in active_statuses:
            seen.add(name)
            steps[name] = {
                "status": "cancelled",
                "error": "Workflow cancelled by user",
                "error_type": "CancelledError",
            }

    for name in planned:
        if name in seen or name in steps:
            continue
        steps[name] = {
            "status": "skipped",
            "metadata": {"skip_reason": "workflow cancelled"},
        }

    return {"cancelled": {"steps": steps}}
