"""Dedicated bounded thread pool for server disk I/O.

Async route handlers and live workflow streaming helpers must never block the
FastAPI event loop with synchronous directory scans, JSON reads, YAML reads,
artifact writes, or atomic run-log writes.  At the same time, ADR-067 requires
that server routes and approval checks never depend on the default
``asyncio.to_thread`` executor because waiting LangGraph steps can saturate it.

This module provides a lazily initialized, bounded :class:`ThreadPoolExecutor`
dedicated exclusively to server disk I/O:

- Lazy initialization ensures ``TestClient(app)`` usage without entering the
  FastAPI lifespan context manager works transparently.
- Clean shutdown via :func:`shutdown_io_executor` drains in-flight I/O tasks
  and joins worker threads when the server stops.
- Worker count is bounded and configurable via ``AGENTIC_IO_POOL_MAX_WORKERS``.
"""

from __future__ import annotations

import asyncio
import atexit
import contextvars
import functools
import logging
import os
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import ParamSpec, TypeVar

logger = logging.getLogger(__name__)

P = ParamSpec("P")
R = TypeVar("R")

_IO_POOL_ENV_VAR = "AGENTIC_IO_POOL_MAX_WORKERS"
_MIN_WORKERS = 1
_DEFAULT_MIN_WORKERS = 4
_DEFAULT_MAX_WORKERS = 8
_HARD_MAX_WORKERS = 32
_THREAD_NAME_PREFIX = "agentic-io"

_executor_lock = threading.Lock()
_io_executor: ThreadPoolExecutor | None = None


def resolve_io_pool_max_workers() -> int:
    """Resolve the bounded worker count for the dedicated server I/O pool.

    Reads ``AGENTIC_IO_POOL_MAX_WORKERS`` when set; otherwise defaults to
    ``min(8, max(4, os.cpu_count() or 4))``.  Configured values are clamped to
    ``[1, 32]`` and invalid values fall back to the default with a warning.
    """
    default_workers = min(
        _DEFAULT_MAX_WORKERS,
        max(_DEFAULT_MIN_WORKERS, os.cpu_count() or _DEFAULT_MIN_WORKERS),
    )
    raw = os.environ.get(_IO_POOL_ENV_VAR)
    if raw is None or not raw.strip():
        return default_workers
    try:
        parsed = int(raw.strip())
    except ValueError:
        logger.warning(
            "%s=%r is not a valid integer; using default (%d).",
            _IO_POOL_ENV_VAR,
            raw,
            default_workers,
        )
        return default_workers
    if parsed < _MIN_WORKERS:
        logger.warning(
            "%s=%d must be >= %d; using default (%d).",
            _IO_POOL_ENV_VAR,
            parsed,
            _MIN_WORKERS,
            default_workers,
        )
        return default_workers
    if parsed > _HARD_MAX_WORKERS:
        logger.warning(
            "%s=%d exceeds maximum (%d); clamping to %d.",
            _IO_POOL_ENV_VAR,
            parsed,
            _HARD_MAX_WORKERS,
            _HARD_MAX_WORKERS,
        )
        return _HARD_MAX_WORKERS
    return parsed


def get_io_executor() -> ThreadPoolExecutor:
    """Return the dedicated server I/O executor, creating it lazily on first use."""
    global _io_executor
    executor = _io_executor
    if executor is not None:
        return executor
    with _executor_lock:
        if _io_executor is None:
            max_workers = resolve_io_pool_max_workers()
            _io_executor = ThreadPoolExecutor(
                max_workers=max_workers,
                thread_name_prefix=_THREAD_NAME_PREFIX,
            )
            logger.debug(
                "Initialized dedicated server I/O thread pool (max_workers=%d)",
                max_workers,
            )
        return _io_executor


def is_io_executor_running() -> bool:
    """Return True if the dedicated server I/O executor is currently initialized."""
    with _executor_lock:
        return _io_executor is not None


async def run_blocking_io(
    func: Callable[P, R], /, *args: P.args, **kwargs: P.kwargs
) -> R:
    """Execute a synchronous I/O callable on the dedicated server I/O pool.

    Preserves the caller's :mod:`contextvars` context and never schedules work
    on the default ``asyncio.to_thread`` executor (ADR-067).
    """
    loop = asyncio.get_running_loop()
    ctx = contextvars.copy_context()
    call = functools.partial(ctx.run, func, *args, **kwargs)
    return await loop.run_in_executor(get_io_executor(), call)


def shutdown_io_executor(*, wait: bool = True) -> None:
    """Shut down and detach the dedicated server I/O executor if initialized.

    When *wait* is True (the default), blocks until all queued and in-flight
    disk I/O tasks finish and worker threads exit cleanly.  Subsequent calls to
    :func:`get_io_executor` will lazily initialize a fresh pool.
    """
    global _io_executor
    with _executor_lock:
        executor = _io_executor
        _io_executor = None
    if executor is not None:
        executor.shutdown(wait=wait)
        logger.debug("Shut down dedicated server I/O thread pool (wait=%s)", wait)


atexit.register(shutdown_io_executor, wait=False)
