"""Tier 0 Code execution tool: best-effort denylist, approval-gated.

Provides a structured tool for running Python code in a child process with:
- Configurable timeout
- stdout/stderr capture
- Return-value extraction
- A best-effort denylist (AST/pattern checks for risky imports, attributes and
  builtins) applied before the code runs
- Resource limits (memory, process count) applied via ``setrlimit`` on POSIX
  only; they are skipped on Windows

This is **not a security boundary**. The denylist can be bypassed and the child
runs with the server's own file and network access; there is no container or
Docker backend. The real control is ``requires_approval`` (human approval gate),
so run it only for code you would run yourself. See
``docs/KNOWN_LIMITATIONS.md`` section 4.12.
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import textwrap
import warnings
from pathlib import Path
from typing import Any

from ..base import BaseTool, ToolResult

# Upper bound on waiting for a killed child to be reaped.
_REAP_TIMEOUT_S = 5.0
# Per-stream cap on captured output (1 MiB). Applied inside the child (to the
# captured stdout/stderr text) and by the parent when draining the child's pipes.
MAX_OUTPUT_BYTES = 1024 * 1024
# The child's single JSON line holds four fields (stdout, stderr, result,
# error). json.dumps escapes a non-ASCII character to as many as 12 bytes, so
# each field is clipped to MAX_OUTPUT_BYTES characters AND to this multiple of
# it once escaped. (ensure_ascii stays on: the child's stdout may be cp1252.)
_ESCAPED_FIELD_FACTOR = 3
# The parent's pipe cap for that line: four bounded fields, plus headroom for
# the keys and truncation notices.
_ENVELOPE_CAP_FACTOR = 4 * _ESCAPED_FIELD_FACTOR + 4
_DRAIN_CHUNK_BYTES = 64 * 1024
_TRUNCATION_NOTICE = "\n...[output truncated]"


class CodeExecutionTool(BaseTool):
    """Execute Python code in a controlled environment."""

    def __init__(
        self,
        *,
        allow_imports: bool = True,
        denylist: bool | None = None,
        sandbox: bool | None = None,
    ) -> None:
        super().__init__()
        if sandbox is not None:
            # Deprecated alias: the flag only ever toggled the denylist, it
            # never isolated the child process.
            if denylist is not None:
                # Refuse rather than pick a winner: a half-migrated call such
                # as denylist=True, sandbox=False must not silently disable it.
                raise TypeError("pass denylist= only; sandbox= is its deprecated alias")
            warnings.warn(
                "CodeExecutionTool(sandbox=...) is deprecated; use denylist=...",
                DeprecationWarning,
                stacklevel=2,
            )
            denylist = sandbox
        self._allow_imports = allow_imports
        self._denylist = True if denylist is None else denylist

    @property
    def name(self) -> str:
        return "execute_python"

    @property
    def requires_approval(self) -> bool:
        # High-impact: arbitrary Python code execution. Gated by default.
        return True

    @property
    def description(self) -> str:
        return (
            "Execute Python code and capture stdout, stderr, and return value. "
            "Code runs in a child process behind a best-effort denylist (not a "
            "security boundary) and requires approval."
        )

    @property
    def parameters(self) -> dict[str, Any]:
        return {
            "code": {
                "type": "string",
                "description": "Python source code to execute",
                "required": True,
            },
            "timeout": {
                "type": "number",
                "description": "Max execution time in seconds",
                "required": False,
                "default": 30,
            },
        }

    @property
    def tier(self) -> int:
        return 0

    @property
    def examples(self) -> list[str]:
        return [
            'execute_python(code="print(2+2)") → stdout: "4\\n"',
            'execute_python(code="result = [i**2 for i in range(5)]") → return: [0,1,4,9,16]',
        ]

    # ------------------------------------------------------------------
    # Blocklists
    # ------------------------------------------------------------------

    _DANGEROUS_IMPORTS = frozenset(
        {
            "subprocess",
            "shutil",
            "ctypes",
            "multiprocessing",
            "signal",
            "socket",
            "http",
            "urllib",
            "requests",
            "ftplib",
            "smtplib",
            "telnetlib",
            "xmlrpc",
            "webbrowser",
            "antigravity",
            # Filesystem/process escapes reachable without the "os.system"
            # substring (e.g. ``from os import system``).
            "os",
            "posix",
            "nt",
            "sys",
            "io",
            "builtins",
            "pathlib",
            # Private/low-level aliases and process-capable stdlib modules.
            "_io",
            "_os",
            "_posixsubprocess",
            "_winapi",
            "_thread",
            "asyncio",
            "runpy",
            "types",
            "gc",
            "inspect",
            "marshal",
            "pickle",
            "pty",
            "fcntl",
            "msvcrt",
            "code",
        }
    )

    # Attribute names that re-expose os/sys or the globals/class hierarchy
    # (e.g. ``random._os.spawnv``, ``f.__globals__``).
    _DANGEROUS_ATTRS = frozenset(
        {"_os", "_sys", "_io", "__globals__", "__base__", "__builtins__", "__dict__"}
    )

    _DANGEROUS_PATTERNS = [
        "os.system",
        "os.popen",
        "os.exec",
        "os.remove",
        "os.unlink",
        "os.rmdir",
        "os.rename",
        "os.makedirs",
        "open(",  # file I/O
        "pathlib.Path(",  # file I/O via pathlib
        "__import__",
        "importlib",
        "sys.modules",
        "__loader__",
        "__subclasses__",  # class-hierarchy escape to Popen/os
        "__bases__",  # class-hierarchy traversal
        "__mro__",  # class-hierarchy traversal
        "__init_subclass__",  # class-hierarchy escape hook
    ]

    _SAFE_ENV_KEYS = frozenset(
        {
            "PATH",
            "PATHEXT",
            "SYSTEMROOT",
            "WINDIR",
            "TEMP",
            "TMP",
            "TMPDIR",
            "HOME",
            "USERPROFILE",
        }
    )

    def _check_code_safety(self, code: str) -> str | None:
        """Return an error message if code is unsafe, else None."""
        if not self._denylist:
            return None

        code_lower = code.lower()

        # Check dangerous patterns
        for pattern in self._DANGEROUS_PATTERNS:
            if pattern.lower() in code_lower:
                return f"Blocked: code contains restricted pattern '{pattern}'"

        # Check imports
        import ast

        try:
            tree = ast.parse(code)
        except SyntaxError:
            return None  # Let execution catch syntax errors

        return self._check_imports(tree)

    def _check_imports(self, tree: Any) -> str | None:
        """Return an error message if any import targets a blocked module."""
        import ast

        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr in self._DANGEROUS_ATTRS:
                return f"Blocked: access to restricted attribute '{node.attr}'"
            if isinstance(node, ast.Import):
                blocked = self._first_blocked_import(alias.name for alias in node.names)
                if blocked:
                    return f"Blocked: import of restricted module '{blocked}'"
            elif (
                isinstance(node, ast.ImportFrom)
                and node.module
                and (top := node.module.split(".")[0]) in self._DANGEROUS_IMPORTS
            ):
                return f"Blocked: import from restricted module '{top}'"

        return None

    def _first_blocked_import(self, module_names: Any) -> str | None:
        """Return the first top-level module name that is on the blocklist."""
        for module_name in module_names:
            top: str = module_name.split(".")[0]
            if top in self._DANGEROUS_IMPORTS:
                return top
        return None

    @classmethod
    def _subprocess_env(cls) -> dict[str, str]:
        """Build a minimal environment for the child process."""
        env = {
            key: value
            for key, value in os.environ.items()
            if key.upper() in cls._SAFE_ENV_KEYS
        }
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        return env

    # ------------------------------------------------------------------
    # Execution
    # ------------------------------------------------------------------

    @staticmethod
    def _child_preexec() -> None:
        """Set resource limits in the child process (POSIX only)."""
        import resource

        # 512 MB virtual address space limit
        _512MB = 512 * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (_512MB, _512MB))
        # Max 32 child processes (blocks fork bombs)
        resource.setrlimit(resource.RLIMIT_NPROC, (32, 32))

    @staticmethod
    async def _terminate_process(proc: asyncio.subprocess.Process | None) -> None:
        """Kill a still-running child and reap it; never raises or hangs."""
        if proc is None:
            return
        try:
            if proc.returncode is None:
                proc.kill()
            await asyncio.wait_for(proc.wait(), timeout=_REAP_TIMEOUT_S)
        except (ProcessLookupError, TimeoutError, OSError):
            # Already gone or unreapable in time; teardown must not mask the
            # original outcome.
            return

    @staticmethod
    async def _drain_capped(
        stream: asyncio.StreamReader | None, cap: int
    ) -> tuple[bytes, bool]:
        """Read *stream* to EOF, keeping at most *cap* bytes.

        Keeps draining after the cap so the child never blocks on a full pipe.
        Returns ``(kept_bytes, was_truncated)``.
        """
        if stream is None:
            return b"", False
        kept = bytearray()
        truncated = False
        while chunk := await stream.read(_DRAIN_CHUNK_BYTES):
            room = cap - len(kept)
            if room > 0:
                kept.extend(chunk[:room])
            if len(chunk) > room:
                truncated = True
        return bytes(kept), truncated

    @classmethod
    async def _collect_output(
        cls, proc: asyncio.subprocess.Process
    ) -> tuple[tuple[bytes, bool], tuple[bytes, bool]]:
        """Collect capped stdout/stderr and wait for the child to exit."""
        stdout, stderr = await asyncio.gather(
            cls._drain_capped(proc.stdout, MAX_OUTPUT_BYTES * _ENVELOPE_CAP_FACTOR),
            cls._drain_capped(proc.stderr, MAX_OUTPUT_BYTES),
        )
        await proc.wait()
        return stdout, stderr

    async def execute(
        self, code: str, timeout: float = 30.0, **kwargs: Any
    ) -> ToolResult:
        """Execute Python code in a child process (denylist-checked, not isolated)."""
        # Safety check
        safety_error = self._check_code_safety(code)
        if safety_error:
            return ToolResult(success=False, error=safety_error, tool_name=self.name)

        # Write code to a temp file and run it in a separate Python process
        wrapper = textwrap.dedent(f"""\
            import sys, json, io, traceback

            _stdout = io.StringIO()
            _stderr = io.StringIO()
            _old_stdout, _old_stderr = sys.stdout, sys.stderr
            sys.stdout, sys.stderr = _stdout, _stderr

            _result = None
            _error = None
            try:
                # Restrict __builtins__ — remove dangerous functions.
                # __import__ is removed to defend against loader-traversal and
                # bytecode-based escapes that bypass the AST-based pre-flight check.
                import builtins as _builtins_mod
                _safe_builtins = {{
                    k: v for k, v in vars(_builtins_mod).items()
                    if k not in {{
                        "exec", "eval", "compile",
                        "breakpoint", "exit", "quit", "open",
                        "globals", "locals", "getattr", "setattr",
                        "delattr", "__import__",
                    }}
                }}
                # Add a constrained __import__ that enforces the same dangerous-module
                # blocklist used by the AST pre-flight check. This allows `import math`
                # while blocking `__import__("os")` and loader-traversal escapes.
                _dangerous_mods = {self._DANGEROUS_IMPORTS!r}
                _real_import = _builtins_mod.__import__

                def _constrained_import(name, _g=None, _l=None, fromlist=(), level=0):
                    if name.split(".")[0] in _dangerous_mods:
                        raise ImportError(
                            f"Import of '{{name}}' is blocked by the "
                            "execute_python denylist"
                        )
                    return _real_import(name, _g, _l, fromlist, level)

                _safe_builtins["__import__"] = _constrained_import
                _globals = {{"__builtins__": _safe_builtins}}
                _code = {code!r}
                exec(_code, _globals)
                # Try to capture a variable named 'result'
                _result = _globals.get("result")
            except Exception:
                _error = traceback.format_exc()
            finally:
                sys.stdout, sys.stderr = _old_stdout, _old_stderr

            _cap = {MAX_OUTPUT_BYTES}
            _escaped_cap = _cap * {_ESCAPED_FIELD_FACTOR}
            _notice = {_TRUNCATION_NOTICE!r}
            _truncated = False

            def _clip(text):
                global _truncated
                if text is None:
                    return None
                clipped = text[:_cap]
                # Non-ASCII text grows when escaped; shrink until it fits.
                while clipped and len(json.dumps(clipped)) > _escaped_cap:
                    clipped = clipped[: len(clipped) * 3 // 4]
                if len(clipped) < len(text):
                    _truncated = True
                    return clipped + _notice
                return text

            output = {{
                "stdout": _clip(_stdout.getvalue()),
                "stderr": _clip(_stderr.getvalue()),
                "result": _clip(repr(_result)) if _result is not None else None,
                "error": _clip(_error),
                "truncated": _truncated,
            }}
            print(json.dumps(output))
        """)

        def _write_temp_file(content: str) -> str:
            with tempfile.NamedTemporaryFile(
                mode="w", suffix=".py", delete=False, encoding="utf-8"
            ) as f:
                f.write(content)
                return f.name

        try:
            tmp_path = await asyncio.to_thread(_write_temp_file, wrapper)

            proc: asyncio.subprocess.Process | None = None
            spawn_kwargs: dict[str, Any] = (
                {"preexec_fn": self._child_preexec} if os.name != "nt" else {}
            )
            try:
                proc = await asyncio.create_subprocess_exec(
                    sys.executable,
                    tmp_path,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    env=self._subprocess_env(),
                    **spawn_kwargs,
                )
                (stdout_bytes, stdout_cut), (stderr_bytes, _) = await asyncio.wait_for(
                    self._collect_output(proc), timeout=timeout
                )
            except BaseException:
                # Timeout, cancellation or any other failure after spawn:
                # tear the child down deterministically instead of leaking it.
                await self._terminate_process(proc)
                raise
            finally:
                Path(tmp_path).unlink(missing_ok=True)

            stdout_str = stdout_bytes.decode("utf-8", errors="replace").strip()

            # Parse the JSON output
            import json

            try:
                output = json.loads(stdout_str)
            except (json.JSONDecodeError, ValueError):
                # Subprocess crashed, produced non-JSON, or its output was cut
                # off by the capture cap.
                detail = stderr_bytes.decode("utf-8", errors="replace")
                if stdout_cut:
                    detail = (
                        f"output exceeded the capture limit and was truncated; {detail}"
                    )
                return ToolResult(
                    success=False,
                    error=f"Subprocess error: {detail}",
                    tool_name=self.name,
                )

            if output.get("error"):
                return ToolResult(
                    success=False,
                    data={
                        "stdout": output["stdout"],
                        "stderr": output["stderr"],
                        "truncated": bool(output.get("truncated")),
                    },
                    error=output["error"],
                    tool_name=self.name,
                )

            return ToolResult(
                success=True,
                data={
                    "stdout": output["stdout"],
                    "stderr": output["stderr"],
                    "result": output.get("result"),
                    "truncated": bool(output.get("truncated")),
                },
                tool_name=self.name,
            )

        except TimeoutError:
            return ToolResult(
                success=False,
                error=f"Code execution timed out after {timeout}s",
                tool_name=self.name,
            )
        except Exception as e:
            return ToolResult(
                success=False,
                error=f"Execution failed: {e}",
                tool_name=self.name,
            )
