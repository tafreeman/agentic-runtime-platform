"""In-memory per-run approval queue for interactive dashboard approvals (ADR-067).

Implements :class:`~agentic_v2.governance.approval.ApprovalProvider` using
thread-safe :class:`concurrent.futures.Future` objects so waiting tool calls on
either the native asyncio loop or a LangGraph worker thread's private event
loop can safely pause until a decision arrives via the FastAPI HTTP routes.

Design invariants (ADR-067):
* Opt-in via ``AGENTIC_APPROVAL_QUEUE=1`` (disabled by default).
* Stream events (``approval_required`` / ``approval_decision``) NEVER carry raw
  tool arguments — clients fetch masked/bounded arguments from the
  authenticated HTTP route.
* Capacity is bounded by ``max_pending`` (default: half of Python's default
  ``ThreadPoolExecutor`` worker count) so waiting LangGraph steps cannot starve
  the shared thread pool.
* First valid decision wins; duplicate or expired decisions return a conflict
  status mapped to HTTP 409.
* On server shutdown, all open requests are denied cleanly.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import os
import threading
from collections import OrderedDict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from ..contracts.events import ApprovalDecisionEvent, ApprovalRequiredEvent
from ..governance.approval import ApprovalDecision, ApprovalRequest
from ..middleware.detectors.secrets import SecretDetector
from ..settings import get_settings
from . import websocket

logger = logging.getLogger(__name__)

# Maximum character length per string argument value surfaced by the HTTP
# approval-listing endpoint before trailing truncation.
MAX_APPROVAL_ARG_CHARS = 2_000
_MAX_RESOLVED_HISTORY = 1_000

_secret_detector = SecretDetector()


def default_max_pending() -> int:
    """Return half of Python's default ThreadPoolExecutor worker count."""
    pool_size = min(32, (os.cpu_count() or 1) + 4)
    return max(1, pool_size // 2)


def _mask_and_truncate_value(
    value: Any,
    *,
    key_path: str,
    max_chars: int,
    truncated_keys: list[str],
) -> Any:
    """Recursively mask recognized secrets and truncate overly long strings."""
    if isinstance(value, str):
        masked, _findings = _secret_detector.scan_and_mask_sync(value)
        if len(masked) > max_chars:
            truncated_keys.append(key_path)
            return (
                masked[:max_chars] + f"...[truncated {len(masked) - max_chars} chars]"
            )
        return masked
    if isinstance(value, dict):
        return {
            str(k): _mask_and_truncate_value(
                v,
                key_path=f"{key_path}.{k}" if key_path else str(k),
                max_chars=max_chars,
                truncated_keys=truncated_keys,
            )
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [
            _mask_and_truncate_value(
                item,
                key_path=f"{key_path}[{idx}]",
                max_chars=max_chars,
                truncated_keys=truncated_keys,
            )
            for idx, item in enumerate(value)
        ]
    return value


def mask_and_truncate_args(
    tool_args: dict[str, Any],
    *,
    max_chars: int = MAX_APPROVAL_ARG_CHARS,
) -> tuple[dict[str, Any], bool, list[str]]:
    """Mask secrets in *tool_args* and report any truncated argument keys.

    Returns ``(masked_args, truncated, truncated_keys)``.
    """
    truncated_keys: list[str] = []
    masked = _mask_and_truncate_value(
        tool_args,
        key_path="",
        max_chars=max_chars,
        truncated_keys=truncated_keys,
    )
    if not isinstance(masked, dict):
        masked = {}
    return masked, bool(truncated_keys), truncated_keys


@dataclass
class PendingApproval:
    """One in-flight approval request awaiting a human decision."""

    approval_id: str
    run_id: str
    tool_name: str
    call_id: str
    tool_args: dict[str, Any]
    step_name: str | None
    tenant_id: str | None
    created_at: str
    expires_at: str | None
    future: concurrent.futures.Future[ApprovalDecision]


@dataclass(frozen=True)
class DecideResult:
    """Outcome of submitting a decision to :class:`ApprovalQueue`."""

    status: Literal["resolved", "not_found", "conflict"]
    approval_id: str
    run_id: str
    tool_name: str | None = None
    step_name: str | None = None
    decision: str | None = None
    reason: str | None = None


@dataclass(frozen=True)
class _ResolvedEntry:
    run_id: str
    tool_name: str
    step_name: str | None
    status: str  # "approved", "denied", "timed_out", "shutdown"


class ApprovalQueue:
    """Thread-safe in-memory per-run approval queue (ADR-067).

    Implements :class:`~agentic_v2.governance.approval.ApprovalProvider`.
    """

    def __init__(
        self,
        *,
        loop: asyncio.AbstractEventLoop | None = None,
        max_pending: int | None = None,
        broadcast_fn: Any | None = None,
    ) -> None:
        self._loop = loop
        self._max_pending = (
            max_pending
            if max_pending is not None and max_pending > 0
            else default_max_pending()
        )
        self._broadcast_fn = broadcast_fn or websocket.manager.broadcast
        self._lock = threading.Lock()
        self._pending: dict[str, PendingApproval] = {}
        # Bounded history of recently resolved approval_ids so duplicate or
        # post-timeout decisions return a clear 409 instead of 404.
        self._resolved: OrderedDict[str, _ResolvedEntry] = OrderedDict()
        self._closed = False

    @property
    def max_pending(self) -> int:
        """Maximum concurrent pending requests allowed."""
        return self._max_pending

    @property
    def pending_count(self) -> int:
        """Current number of waiting approval requests."""
        with self._lock:
            return len(self._pending)

    def _record_resolved_locked(
        self,
        approval_id: str,
        *,
        run_id: str,
        tool_name: str,
        step_name: str | None,
        status: str,
    ) -> None:
        self._resolved[approval_id] = _ResolvedEntry(
            run_id=run_id,
            tool_name=tool_name,
            step_name=step_name,
            status=status,
        )
        self._resolved.move_to_end(approval_id)
        while len(self._resolved) > _MAX_RESOLVED_HISTORY:
            self._resolved.popitem(last=False)

    def _emit_event(self, run_id: str, payload: dict[str, Any]) -> None:
        """Schedule an execution-stream broadcast onto the server event loop."""
        target_loop = self._loop
        try:
            running_loop = asyncio.get_running_loop()
        except RuntimeError:
            running_loop = None

        if target_loop is None:
            target_loop = running_loop

        if target_loop is None or target_loop.is_closed():
            logger.debug(
                "ApprovalQueue skipping event broadcast (no open event loop): run_id=%s type=%s",
                run_id,
                payload.get("type"),
            )
            return

        if running_loop is target_loop:
            task = target_loop.create_task(self._broadcast_fn(run_id, payload))
            task.add_done_callback(_log_broadcast_error)
            return

        cf_future = asyncio.run_coroutine_threadsafe(
            self._broadcast_fn(run_id, payload),
            target_loop,
        )
        cf_future.add_done_callback(_log_threadsafe_broadcast_error)

    async def request_approval(self, request: ApprovalRequest) -> ApprovalDecision:
        """Enqueue *request* and wait until decided, timed out, or shut down."""
        run_id = request.run_id
        if not run_id:
            logger.warning(
                "ApprovalQueue denying tool %r (call_id=%s): no run_id in ApprovalContext",
                request.tool_name,
                request.call_id,
            )
            return ApprovalDecision.DENIED

        now = datetime.now(UTC)
        timeout_s = get_settings().agentic_approval_timeout_seconds
        expires_at = (
            (now + timedelta(seconds=timeout_s)).isoformat() if timeout_s > 0 else None
        )

        cf_future: concurrent.futures.Future[ApprovalDecision] = (
            concurrent.futures.Future()
        )
        entry = PendingApproval(
            approval_id=request.approval_id,
            run_id=run_id,
            tool_name=request.tool_name,
            call_id=request.call_id,
            tool_args=dict(request.tool_args),
            step_name=request.agent_or_step,
            tenant_id=request.tenant_id,
            created_at=now.isoformat(),
            expires_at=expires_at,
            future=cf_future,
        )

        with self._lock:
            if self._closed:
                logger.warning(
                    "ApprovalQueue is shutting down; denying tool %r for run_id=%s",
                    request.tool_name,
                    run_id,
                )
                self._record_resolved_locked(
                    request.approval_id,
                    run_id=run_id,
                    tool_name=request.tool_name,
                    step_name=request.agent_or_step,
                    status="shutdown",
                )
                return ApprovalDecision.DENIED

            if len(self._pending) >= self._max_pending:
                logger.warning(
                    "ApprovalQueue full (%d/%d pending); denying tool %r for run_id=%s",
                    len(self._pending),
                    self._max_pending,
                    request.tool_name,
                    run_id,
                )
                self._record_resolved_locked(
                    request.approval_id,
                    run_id=run_id,
                    tool_name=request.tool_name,
                    step_name=request.agent_or_step,
                    status="denied",
                )
                full_event = ApprovalDecisionEvent(
                    run_id=run_id,
                    tool_name=request.tool_name,
                    call_id=request.call_id,
                    decision=ApprovalDecision.DENIED.value,
                    provider="ApprovalQueue (queue full)",
                    agent_or_step=request.agent_or_step,
                    approval_id=request.approval_id,
                    timestamp=now.isoformat(),
                ).model_dump(mode="json")
                self._emit_event(run_id, full_event)
                return ApprovalDecision.DENIED

            self._pending[request.approval_id] = entry

        required_event = ApprovalRequiredEvent(
            run_id=run_id,
            tool_name=request.tool_name,
            call_id=request.call_id,
            agent_or_step=request.agent_or_step,
            approval_id=request.approval_id,
            expires_at=expires_at,
            timestamp=now.isoformat(),
        ).model_dump(mode="json")
        self._emit_event(run_id, required_event)

        async_future = asyncio.wrap_future(cf_future)
        try:
            decision = await async_future
            return decision
        except asyncio.CancelledError:
            # Triggered when asyncio.wait_for hits AGENTIC_APPROVAL_TIMEOUT_SECONDS
            # or when the task itself is cancelled. Remove from pending and mark
            # timed_out so late HTTP POSTs receive HTTP 409.
            removed: PendingApproval | None = None
            with self._lock:
                removed = self._pending.pop(request.approval_id, None)
                if removed is not None:
                    self._record_resolved_locked(
                        request.approval_id,
                        run_id=run_id,
                        tool_name=request.tool_name,
                        step_name=request.agent_or_step,
                        status="timed_out",
                    )
            if removed is not None:
                timeout_event = ApprovalDecisionEvent(
                    run_id=run_id,
                    tool_name=request.tool_name,
                    call_id=request.call_id,
                    decision="timed_out",
                    provider="ApprovalQueue",
                    agent_or_step=request.agent_or_step,
                    approval_id=request.approval_id,
                    timestamp=datetime.now(UTC).isoformat(),
                ).model_dump(mode="json")
                self._emit_event(run_id, timeout_event)
            raise

    def list_pending(self, run_id: str) -> list[dict[str, Any]]:
        """Return open approval requests for *run_id* with masked arguments."""
        with self._lock:
            items = [
                entry for entry in self._pending.values() if entry.run_id == run_id
            ]

        result: list[dict[str, Any]] = []
        for entry in items:
            masked_args, truncated, truncated_keys = mask_and_truncate_args(
                entry.tool_args
            )
            result.append(
                {
                    "approval_id": entry.approval_id,
                    "run_id": entry.run_id,
                    "tool_name": entry.tool_name,
                    "call_id": entry.call_id,
                    "step_name": entry.step_name,
                    "arguments": masked_args,
                    "arguments_truncated": truncated,
                    "truncated_keys": truncated_keys,
                    "created_at": entry.created_at,
                    "expires_at": entry.expires_at,
                }
            )
        return result

    def decide(
        self,
        run_id: str,
        approval_id: str,
        decision: ApprovalDecision,
    ) -> DecideResult:
        """Resolve a pending approval request atomically.

        Returns a :class:`DecideResult` whose ``status`` is:
        * ``"resolved"`` when this call won the decision;
        * ``"conflict"`` when the request was already decided, timed out, or
          closed during shutdown;
        * ``"not_found"`` when no matching request exists for *run_id*.
        """
        entry: PendingApproval | None = None
        with self._lock:
            candidate = self._pending.get(approval_id)
            if candidate is not None and candidate.run_id == run_id:
                entry = self._pending.pop(approval_id)
                self._record_resolved_locked(
                    approval_id,
                    run_id=run_id,
                    tool_name=entry.tool_name,
                    step_name=entry.step_name,
                    status=decision.value,
                )
            else:
                prior = self._resolved.get(approval_id)
                if prior is not None and prior.run_id == run_id:
                    return DecideResult(
                        status="conflict",
                        approval_id=approval_id,
                        run_id=run_id,
                        tool_name=prior.tool_name,
                        step_name=prior.step_name,
                        decision=prior.status,
                        reason=prior.status,
                    )
                return DecideResult(
                    status="not_found",
                    approval_id=approval_id,
                    run_id=run_id,
                )

        if not entry.future.done():
            entry.future.set_result(decision)

        decision_event = ApprovalDecisionEvent(
            run_id=run_id,
            tool_name=entry.tool_name,
            call_id=entry.call_id,
            decision=decision.value,
            provider="ApprovalQueue",
            agent_or_step=entry.step_name,
            approval_id=approval_id,
            timestamp=datetime.now(UTC).isoformat(),
        ).model_dump(mode="json")
        self._emit_event(run_id, decision_event)

        return DecideResult(
            status="resolved",
            approval_id=approval_id,
            run_id=run_id,
            tool_name=entry.tool_name,
            step_name=entry.step_name,
            decision=decision.value,
        )

    def deny_run(self, run_id: str) -> int:
        """Deny the open requests of a stopped run, and return how many."""
        with self._lock:
            entries = [e for e in self._pending.values() if e.run_id == run_id]
            self._close_locked(entries, status="denied")
        self._answer_denied(entries, provider="ApprovalQueue (run stopped)")
        return len(entries)

    def shutdown(self) -> int:
        """Deny all open approval requests cleanly on server shutdown.

        Returns the number of pending requests denied.
        """
        with self._lock:
            self._closed = True
            entries = list(self._pending.values())
            self._close_locked(entries, status="shutdown")
        self._answer_denied(entries, provider="ApprovalQueue (shutdown)")
        if entries:
            logger.info(
                "ApprovalQueue shutdown denied %d pending approval request(s)",
                len(entries),
            )
        return len(entries)

    def _close_locked(self, entries: list[PendingApproval], *, status: str) -> None:
        for entry in entries:
            del self._pending[entry.approval_id]
            self._record_resolved_locked(
                entry.approval_id,
                run_id=entry.run_id,
                tool_name=entry.tool_name,
                step_name=entry.step_name,
                status=status,
            )

    def _answer_denied(self, entries: list[PendingApproval], *, provider: str) -> None:
        now_iso = datetime.now(UTC).isoformat()
        for entry in entries:
            if not entry.future.done():
                entry.future.set_result(ApprovalDecision.DENIED)
            event = ApprovalDecisionEvent(
                run_id=entry.run_id,
                tool_name=entry.tool_name,
                call_id=entry.call_id,
                decision=ApprovalDecision.DENIED.value,
                provider=provider,
                agent_or_step=entry.step_name,
                approval_id=entry.approval_id,
                timestamp=now_iso,
            ).model_dump(mode="json")
            self._emit_event(entry.run_id, event)


def _log_broadcast_error(task: asyncio.Task[Any]) -> None:
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        logger.warning("ApprovalQueue event broadcast failed: %s", exc)


def _log_threadsafe_broadcast_error(fut: concurrent.futures.Future[Any]) -> None:
    if fut.cancelled():
        return
    exc = fut.exception()
    if exc is not None:
        logger.warning("ApprovalQueue cross-thread event broadcast failed: %s", exc)
