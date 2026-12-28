"""Run a coroutine to completion from synchronous code."""

from __future__ import annotations

import asyncio
import contextvars
from collections.abc import Callable, Coroutine
from concurrent.futures import ThreadPoolExecutor
from typing import Any, TypeVar

_T = TypeVar("_T")


def run_sync(make_coroutine: Callable[[], Coroutine[Any, Any, _T]]) -> _T:
    """Return the result of the coroutine *make_coroutine* builds.

    Takes a factory rather than a coroutine so that nothing is left
    unawaited if starting the loop fails. When the caller is already
    inside an event loop (for example an async LangGraph node), the
    coroutine runs in its own loop on a worker thread with a copy of the
    caller's contextvars and the caller blocks until it finishes.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(make_coroutine())

    ctx = contextvars.copy_context()
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(ctx.run, asyncio.run, make_coroutine()).result()
