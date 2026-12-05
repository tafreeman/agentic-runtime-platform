"""Install commands shown when an optional extra is missing.

The package lives in ``agentic-workflows-v2/`` inside the repository, so a
bare ``pip install -e '.[langchain]'`` only works from that folder. From the
repository root, where the README tells people to start, it installs the
wrong project. These hints name the path that works from the root and say
how to run it from inside the package folder too.
"""

from __future__ import annotations

_PACKAGE_DIR = "agentic-workflows-v2"


def _extra_hint(extra: str) -> str:
    return (
        f"pip install -e './{_PACKAGE_DIR}[{extra}]' from the repository root "
        f"(or pip install -e '.[{extra}]' inside {_PACKAGE_DIR}/)"
    )


LANGCHAIN_INSTALL_HINT = _extra_hint("langchain")
"""Install command for the LangChain/LangGraph engine extra."""

SERVER_INSTALL_HINT = _extra_hint("server")
"""Install command for the dashboard/API server extra (FastAPI, uvicorn, ...)."""

LANGCHAIN_MISSING_MESSAGE = (
    f"LangChain extras not installed. Install with: {LANGCHAIN_INSTALL_HINT}"
)
"""Full one-line message used wherever the LangChain extra is missing."""
