"""In-process registry for active workflow execution tasks.

Replaces fire-and-forget FastAPI ``BackgroundTasks`` so active runs can be
looked up by ``run_id``, cooperatively cancelled by their owning tenant,
and cleanly drained during FastAPI server shutdown.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Coroutine
from dataclasses import dataclass
from typing import Any, Literal

logger = logging.getLogger(__name__)

CancelResult = Literal["accepted", "already_cancelled", "not_found"]

# Maximum time server shutdown waits for cancelled run tasks to finish cleanup.
_SHUTDOWN_CANCEL_GRACE_SECONDS = 5.0


@dataclass
class ActiveRunEntry:
    """Metadata for a single in-flight workflow run task."""

    run_id: str
    tenant_id: str
    task: asyncio.Task[Any]
    cancel_requested: bool = False


class RunRegistry:
    """In-process registry of active workflow ``asyncio.Task`` instances."""

    def __init__(self) -> None:
        self._active: dict[str, ActiveRunEntry] = {}

    def submit(
        self,
        run_id: str,
        tenant_id: str,
        coro: Coroutine[Any, Any, Any],
    ) -> asyncio.Task[Any]:
        """Schedule *coro* as a tracked ``asyncio.Task`` and auto-clean on exit.

        Raises:
            ValueError: If *run_id* already has an active entry in this registry.
        """
        if run_id in self._active:
            coro.close()
            raise ValueError(f"Run id already active: {run_id}")

        task: asyncio.Task[Any] = asyncio.create_task(
            coro, name=f"workflow-run:{run_id}"
        )
        entry = ActiveRunEntry(run_id=run_id, tenant_id=tenant_id, task=task)
        self._active[run_id] = entry

        def _cleanup(finished_task: asyncio.Task[Any]) -> None:
            current = self._active.get(run_id)
            if current is not None and current.task is finished_task:
                self._active.pop(run_id, None)
            if finished_task.cancelled():
                return
            exc = finished_task.exception()
            if exc is not None:
                logger.error(
                    "Unhandled exception in tracked workflow run %s: %s",
                    run_id,
                    exc,
                    exc_info=exc,
                )

        task.add_done_callback(_cleanup)
        return task

    def get(self, run_id: str) -> ActiveRunEntry | None:
        """Return the active entry for *run_id*, or ``None`` if not active."""
        return self._active.get(run_id)

    def active_run_ids(self) -> list[str]:
        """Return a snapshot of currently active run IDs."""
        return list(self._active.keys())

    def cancel(self, run_id: str, tenant_id: str) -> CancelResult:
        """Request cooperative cancellation for *run_id* owned by *tenant_id*.

        Cross-tenant lookups fail closed as ``"not_found"``.
        """
        entry = self._active.get(run_id)
        if entry is None or entry.tenant_id != tenant_id:
            return "not_found"
        if entry.cancel_requested:
            return "already_cancelled"
        entry.cancel_requested = True
        if not entry.task.done():
            entry.task.cancel()
        return "accepted"

    async def cancel_all(
        self, timeout: float = _SHUTDOWN_CANCEL_GRACE_SECONDS
    ) -> list[str]:
        """Cancel all active run tasks and drain them within *timeout* seconds.

        Mirrors the bounded task-draining pattern from ADR-019 so server
        shutdown never hangs indefinitely on an uncooperative task.

        Returns:
            Sorted list of run IDs whose tasks did not finish within *timeout*.
        """
        entries = list(self._active.values())
        if not entries:
            return []

        tasks: list[asyncio.Task[Any]] = []
        for entry in entries:
            entry.cancel_requested = True
            if not entry.task.done():
                entry.task.cancel()
            tasks.append(entry.task)

        cleanup = asyncio.gather(*tasks, return_exceptions=True)
        try:
            await asyncio.wait_for(asyncio.shield(cleanup), timeout=timeout)
        except TimeoutError:
            pass

        abandoned = sorted(
            entry.run_id for entry in entries if not entry.task.done()
        )
        if abandoned:
            logger.warning(
                "RunRegistry shutdown abandoned %d task(s) after %.1fs: %s",
                len(abandoned),
                timeout,
                abandoned,
            )
        for entry in entries:
            current = self._active.get(entry.run_id)
            if current is entry:
                self._active.pop(entry.run_id, None)
        return abandoned

    def clear(self) -> None:
        """Remove all tracked entries (intended for test isolation)."""
        self._active.clear()


run_registry = RunRegistry()
