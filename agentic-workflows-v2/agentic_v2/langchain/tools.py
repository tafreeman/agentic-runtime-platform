"""Standard LangChain tool definitions.

Each tool is a plain ``@tool``-decorated function.  These replace the
custom ``BaseTool`` subclasses and are directly consumable by any
LangChain agent or ``ToolNode``.
"""

from __future__ import annotations

import ast
import asyncio
import functools
import inspect
import json
import os
import re
import subprocess
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urljoin

from langchain_core.tools import BaseTool, tool

if TYPE_CHECKING:
    import httpx

from ..security.test_write_guard import check_test_file_write_blocked
from ..security.url_guard import pin_request_target, validate_url_pinned
from ..settings import get_settings
from ..tools.builtin.shell_ops import (
    resolve_shell_executable,
    shell_policy_error,
    split_command,
)
from ..tools.subprocess_utils import minimal_subprocess_env
from ..tools.tool_payloads import is_mcp_tool_name, truncate_tool_result
from ..utils.path_safety import ensure_within_base
from ..utils.sync_bridge import run_sync
from .tool_output_sanitization import check_tool_output, withheld_error


class _ApprovalGated:
    """Stand-in the approval gate inspects for one LangChain-native tool.

    The ``@tool`` functions in this module have no runtime ``BaseTool``
    instance, so the gate reads the high-impact flag from this object instead.
    ``BaseTool.__init_subclass__`` (ADR-047) cannot reach decorated functions,
    which is why :func:`_gated_tool` applies the gate to every one of them.
    """

    def __init__(self, name: str, requires_approval: bool) -> None:
        self.name = name
        self.requires_approval = requires_approval


def _check_tool_approval(gate: _ApprovalGated, tool_args: dict[str, Any]) -> str | None:
    """Consult the human-approval gate from a synchronous ``@tool`` function.

    Returns an error string (the adapter's ``ERROR: ...`` contract) when the
    call is denied — including the fail-closed no-provider case — or ``None``
    when execution may proceed. Mirrors the engine/agent dispatch points but
    runs the async gate to completion from a sync caller.
    """
    from ..engine.tool_execution import call_id_for
    from ..governance.approval import (
        RUN_STOPPED_MESSAGE,
        evaluate_tool_approval,
        is_run_stopped,
        tool_requires_approval,
    )

    if is_run_stopped():
        return f"ERROR: Tool '{gate.name}' was not run: {RUN_STOPPED_MESSAGE}."

    # Most calls need no approval; skip starting an event loop for them.
    if not tool_requires_approval(gate, gate.name):
        return None

    outcome = run_sync(
        lambda: evaluate_tool_approval(
            tool=gate,
            tool_name=gate.name,
            tool_args=tool_args,
            call_id=call_id_for(gate.name, tool_args),
            agent_or_step=None,
        )
    )

    if not outcome.allowed:
        return f"ERROR: {outcome.error_message}"
    return None


def _gated_tool(
    *, requires_approval: bool = False, from_web: bool = False
) -> Callable[[Callable[..., str]], BaseTool]:
    """Register a function as a LangChain tool with both safety checks.

    Use this instead of ``@tool`` for every tool in this module. The global
    override and the per-name list then apply to it, and ``requires_approval``
    additionally marks a high-impact tool that is gated by default. The gate
    runs before the function body, including on a direct ``.func(...)`` call.
    The result then goes through :func:`check_tool_output`, which withholds a
    failing result only when ``from_web`` marks the content as fetched.
    """

    def decorate(func: Callable[..., str]) -> BaseTool:
        signature = inspect.signature(func)
        gate = _ApprovalGated(func.__name__, requires_approval)

        @functools.wraps(func)
        def gated(*args: Any, **kwargs: Any) -> str:
            bound = signature.bind(*args, **kwargs)
            bound.apply_defaults()
            denied = _check_tool_approval(gate, dict(bound.arguments))
            if denied:
                return denied
            return check_tool_output(
                gate.name, func(*args, **kwargs), from_web=from_web
            )

        return tool(gated)

    return decorate


# ---------------------------------------------------------------------------
# Security helpers
# ---------------------------------------------------------------------------

# Commands blocked from shell execution (case-insensitive substring match).
_SHELL_BLOCKLIST = frozenset(
    {
        "rm -rf /",
        "rm -r -f /",
        ":(){ :|:& };:",
        "mkfs",
        "dd if=",
        "> /dev/sda",
        "chmod -r 777 /",
        "chmod -R 777 /",
    }
)

# Maximum redirects to follow before giving up.
_MAX_REDIRECTS = 5

# HTTP status codes that carry a redirect Location header.
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})


def _is_dangerous_command(command: str) -> bool:
    """Return True if *command* matches any entry in the shell blocklist."""
    cmd_lower = command.lower()
    return any(pattern in cmd_lower for pattern in _SHELL_BLOCKLIST)


def _http_get_with_redirect_guard(
    url: str,
    *,
    timeout: float = 15,
    headers: dict[str, str] | None = None,
) -> "httpx.Response":
    """Perform an HTTP GET following redirects with SSRF re-validation.

    Args:
        url: Initial URL to fetch.
        timeout: Request timeout in seconds.
        headers: Optional extra request headers (sent on the first hop only).

    Returns:
        The final ``httpx.Response``.

    Raises:
        ValueError: When a redirect target is blocked or the limit is exceeded.
    """
    import httpx

    block_private = get_settings().agentic_block_private_ips
    current_url = url

    # One Client for all hops: reuses the connection pool instead of paying
    # client + pool setup/teardown per redirect.
    with httpx.Client(timeout=timeout) as client:
        for hop in range(_MAX_REDIRECTS + 1):
            request_url, host_header, extensions = _pin_request_target(
                current_url, block_private=block_private
            )

            # Only send custom headers on the first hop — re-sending caller
            # headers (Authorization, API keys) to a redirect target would
            # leak credentials to whatever host the server redirects to.
            hop_headers: dict[str, str] = dict(headers) if headers and hop == 0 else {}
            if host_header:
                hop_headers["Host"] = host_header

            resp = client.get(
                request_url,
                follow_redirects=False,
                headers=hop_headers or None,
                extensions=extensions,
            )

            if resp.status_code not in _REDIRECT_STATUSES:
                return resp

            if hop == _MAX_REDIRECTS:
                raise ValueError(
                    f"Redirect limit ({_MAX_REDIRECTS}) exceeded. "
                    "Request blocked to prevent redirect loops."
                )

            location = resp.headers.get("location", "")
            if not location:
                raise ValueError("Redirect response missing Location header.")

            # Resolve relative redirects against the LOGICAL hostname URL,
            # not the IP-pinned request URL.
            current_url = urljoin(current_url, location)

    raise ValueError("Unexpected exit from redirect loop.")  # pragma: no cover


def _pin_request_target(
    current_url: str, *, block_private: bool
) -> tuple[str, str | None, dict[str, Any] | None]:
    """Validate *current_url* and pin the connection to the validated IP.

    The guard's pre-request DNS check and the HTTP client's own resolution are
    otherwise two separate lookups — a rebinding domain can pass the first and
    serve a private/metadata address to the second.  When the guard resolved a
    DNS name, we connect to that exact address: the URL host is rewritten to
    the pinned IP, the original hostname travels in the ``Host`` header, and
    (for https) in the ``sni_hostname`` extension so TLS handshake + cert
    verification still use the real hostname.

    Pinning applies in both guard modes (the flag governs only whether private
    addresses are rejected, not whether the connection is pinned).

    Returns ``(request_url, host_header, extensions)``; the last two are
    ``None`` when no pinning applies (IP-literal host or the DNS name did not
    resolve).

    Raises:
        ValueError: When the guard blocks the URL.
    """
    err, pinned_ip = validate_url_pinned(current_url, block_private=block_private)
    if err:
        raise ValueError(err)
    return pin_request_target(current_url, pinned_ip)


# ---------------------------------------------------------------------------
# File operations
# ---------------------------------------------------------------------------


@_gated_tool()
def file_read(path: str) -> str:
    """Read the contents of a file and return them as a string.

    Args:
        path: Absolute or relative path to the file.
    """
    denied = _outside_file_base(path)
    if denied:
        return denied
    p = Path(path)
    if not p.exists():
        return f"ERROR: File not found: {path}"
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except Exception as e:
        return f"ERROR: {e}"


@_gated_tool(requires_approval=True)
def file_write(path: str, content: str) -> str:
    """Write content to a file, creating parent directories if needed.

    Args:
        path: Destination file path.
        content: Text content to write.
    """
    denied = _outside_file_base(path)
    if denied:
        return denied
    denied = check_test_file_write_blocked(path, base_dir=_file_base_dir())
    if denied:
        return denied
    try:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return f"OK: Wrote {len(content)} chars to {path}"
    except Exception as e:
        return f"ERROR: {e}"


def _file_base_dir() -> str | None:
    """Return the file sandbox root from the environment or application settings.

    ``Settings`` also loads ``AGENTIC_FILE_BASE_DIR`` from ``.env`` without
    exporting it, so the process environment alone would miss that config.
    """
    return (
        os.environ.get("AGENTIC_FILE_BASE_DIR") or get_settings().agentic_file_base_dir
    )


def _outside_file_base(path: str) -> str | None:
    """Return an ERROR string when ``AGENTIC_FILE_BASE_DIR`` excludes *path*."""
    base_dir = _file_base_dir()
    if not base_dir:
        # Fail closed, matching tools/builtin/file_ops.py ``_validate_path``.
        return "ERROR: AGENTIC_FILE_BASE_DIR is not set; file access is disabled"
    try:
        ensure_within_base(path, base_dir)
    except ValueError as e:
        return f"ERROR: {e}"
    return None


def _escaping_pattern(pattern: str) -> str | None:
    """Return an ERROR string for a glob that could leave the file base.

    Checked before any traversal starts: filtering matches afterwards would
    still let a pattern such as ``../../**/*`` walk the host filesystem.
    """
    if not _file_base_dir():
        return None
    parts = pattern.replace("\\", "/").split("/")
    if ".." in parts or Path(pattern).is_absolute() or pattern.startswith("/"):
        return f"ERROR: Pattern escapes base directory: {pattern}"
    return None


def _match_within_file_base(match: Path) -> bool:
    """True when a glob match stays inside ``AGENTIC_FILE_BASE_DIR`` (if set).

    A glob pattern such as ``../outside/*.py`` can leave a validated directory,
    so every match is checked after resolution, which also covers symlinks.
    """
    base_dir = _file_base_dir()
    if not base_dir:
        return True
    try:
        ensure_within_base(str(match), base_dir)
    except ValueError:
        return False
    return True


def _glob_to_regex(pattern: str, recursive: bool) -> re.Pattern[str]:
    """Compile a ``/``-separated glob into a full-match regex over relative paths.

    ``**`` spans any number of directories, ``*`` and ``?`` stay within one
    segment, and ``[...]`` classes are kept. *recursive* mirrors ``rglob``,
    matching the pattern at any depth.
    """
    parts: list[str] = ["(?:[^/]+/)*"] if recursive else []
    segments = pattern.split("/")
    for index, segment in enumerate(segments):
        if segment == "**":
            parts.append("(?:[^/]+/)*" if index < len(segments) - 1 else "[^/]+")
            continue
        out: list[str] = []
        i = 0
        while i < len(segment):
            ch = segment[i]
            if ch == "*":
                out.append("[^/]*")
            elif ch == "?":
                out.append("[^/]")
            elif ch == "[" and (close := segment.find("]", i + 2)) != -1:
                body = segment[i + 1 : close]
                body = "^" + body[1:] if body.startswith("!") else body
                out.append("[" + body.replace("\\", "\\\\") + "]")
                i = close
            else:
                out.append(re.escape(ch))
            i += 1
        parts.append("".join(out) + ("/" if index < len(segments) - 1 else ""))
    flags = re.IGNORECASE if os.name == "nt" else 0
    return re.compile("".join(parts), flags)


def _iter_glob(root: Path, pattern: str, recursive: bool = False) -> Iterator[Path]:
    """Yield files under *root* matching *pattern*.

    Without ``AGENTIC_FILE_BASE_DIR`` this is plain ``glob``/``rglob``. With it
    the tree is walked without following directory symlinks, so a link inside
    the base cannot lead the traversal into a large outside tree before the
    per-match containment check runs.
    """
    if not _file_base_dir():
        yield from root.rglob(pattern) if recursive else root.glob(pattern)
        return
    matcher = _glob_to_regex(pattern, recursive)
    segments = pattern.split("/")
    # Without ``**`` (or rglob's any-depth match) a pattern reaches only as
    # deep as it has segments, so stop descending there, as ``Path.glob`` does.
    max_depth = None if recursive or "**" in segments else len(segments) - 1
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        rel_dir = Path(dirpath).relative_to(root).as_posix()
        depth = 0 if rel_dir == "." else rel_dir.count("/") + 1
        if max_depth is not None and depth >= max_depth:
            dirnames.clear()
        for name in filenames:
            rel = name if rel_dir == "." else f"{rel_dir}/{name}"
            if matcher.fullmatch(rel):
                yield Path(dirpath) / name


@_gated_tool()
def file_list(directory: str, pattern: str = "*") -> str:
    """List files in a directory matching a glob pattern.

    Args:
        directory: Directory path to list.
        pattern: Glob pattern (default ``*``).
    """
    denied = _outside_file_base(directory) or _escaping_pattern(pattern)
    if denied:
        return denied
    p = Path(directory)
    if not p.is_dir():
        return f"ERROR: Not a directory: {directory}"
    try:
        files = sorted(
            str(f.relative_to(p))
            for f in _iter_glob(p, pattern)
            if f.is_file() and _match_within_file_base(f)
        )
        return json.dumps(files[:200])
    except Exception as e:
        return f"ERROR: {e}"


# ---------------------------------------------------------------------------
# Code analysis
# ---------------------------------------------------------------------------


@_gated_tool()
def code_analyze(code: str, language: str = "python") -> str:
    """Analyze code and return structural metrics.

    Args:
        code: Source code string to analyze.
        language: Programming language (currently only ``python`` is supported).
    """
    if language != "python":
        return json.dumps({"error": f"Unsupported language: {language}"})

    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        return json.dumps({"error": f"Syntax error: {e}"})

    functions = []
    classes = []
    imports = []

    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            functions.append(node.name)
        elif isinstance(node, ast.ClassDef):
            classes.append(node.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                imports.append(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.append(node.module)

    return json.dumps(
        {
            "lines": len(code.splitlines()),
            "functions": functions,
            "classes": classes,
            "imports": imports,
        },
        indent=2,
    )


# ---------------------------------------------------------------------------
# Shell / command execution
# ---------------------------------------------------------------------------


@_gated_tool(requires_approval=True)
def shell_run(command: str, cwd: str | None = None, timeout: int = 30) -> str:
    """Execute a shell command and return stdout + stderr.

    Args:
        command: Shell command to run.
        cwd: Working directory (optional).
        timeout: Max seconds to wait (default 30).
    """
    if _is_dangerous_command(command):
        return "ERROR: Command blocked by security policy."
    # Validate the effective directory: an omitted cwd inherits the server's.
    denied = _outside_file_base(cwd if cwd is not None else os.getcwd())
    if denied:
        return denied
    try:
        argv = split_command(command)
    except ValueError as e:
        return f"ERROR: {e}"
    policy_error = shell_policy_error(argv[0] if argv else "", argv[1:])
    if policy_error is not None:
        return f"ERROR: {policy_error}"
    try:
        env = minimal_subprocess_env()
        resolved_program = resolve_shell_executable(
            argv[0],
            cwd=cwd if cwd is not None else os.getcwd(),
            env=env,
        )
        result = subprocess.run(
            [resolved_program, *argv[1:]],
            shell=False,
            env=env,
            capture_output=True,
            text=True,
            cwd=cwd,
            timeout=timeout,
        )
        output = result.stdout
        if result.stderr:
            output += f"\nSTDERR:\n{result.stderr}"
        if result.returncode != 0:
            output += f"\nExit code: {result.returncode}"
        # Truncate long output
        if len(output) > 12000:
            output = output[:12000] + "\n... (truncated)"
        return output
    except subprocess.TimeoutExpired:
        return f"ERROR: Command timed out after {timeout}s"
    except Exception as e:
        return f"ERROR: {e}"


# ---------------------------------------------------------------------------
# Search / grep
# ---------------------------------------------------------------------------


def _scan_file_for_query(
    filepath: Path,
    root: Path,
    query_lower: str,
    results: list[dict],
    max_results: int,
) -> bool:
    """Append matching lines from *filepath* to *results*.

    Returns True if *results* reached *max_results* (caller should
    stop).
    """
    try:
        text = filepath.read_text(encoding="utf-8", errors="replace")
        for i, line in enumerate(text.splitlines(), 1):
            if query_lower in line.lower():
                results.append(
                    {
                        "file": str(filepath.relative_to(root)),
                        "line": i,
                        "content": line.strip()[:200],
                    }
                )
                if len(results) >= max_results:
                    return True
    except Exception:
        return False
    return False


@_gated_tool()
def search_files(
    directory: str,
    query: str,
    file_pattern: str = "*.py",
    max_results: int = 20,
) -> str:
    """Search for a text pattern across files in a directory.

    Args:
        directory: Root directory to search.
        query: Text or regex pattern to search for.
        file_pattern: Glob pattern for files to search (default ``*.py``).
        max_results: Maximum number of results to return.
    """
    denied = _outside_file_base(directory) or _escaping_pattern(file_pattern)
    if denied:
        return denied
    results: list[dict] = []
    p = Path(directory)
    if not p.is_dir():
        return f"ERROR: Not a directory: {directory}"

    query_lower = query.lower()
    try:
        for filepath in _iter_glob(p, file_pattern, recursive=True):
            if not filepath.is_file() or not _match_within_file_base(filepath):
                continue
            if _scan_file_for_query(filepath, p, query_lower, results, max_results):
                break
    except Exception as e:
        return f"ERROR: {e}"

    return json.dumps(results, indent=2)


# ---------------------------------------------------------------------------
# Context / memory
# ---------------------------------------------------------------------------


@_gated_tool()
def context_store(key: str, value: str) -> str:
    """Store a key-value pair in the workflow context.

    Args:
        key: Context key name.
        value: Value to store (string).
    """
    # Agents can use this to pass structured data between steps.
    # The actual state update happens in the node wrapper.
    return json.dumps({"stored": key, "length": len(value)})


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------


@_gated_tool(from_web=True)
def http_get(url: str) -> str:
    """Fetch content from a URL via HTTP GET.

    Args:
        url: The URL to fetch (http/https only, no private IPs).
    """
    try:
        resp = _http_get_with_redirect_guard(url, timeout=15)
        text: str = resp.text
        if len(text) > 12000:
            text = text[:12000] + "\n... (truncated)"
        return text
    except ValueError as e:
        return f"ERROR: {e}"
    except Exception as e:
        return f"ERROR: {e}"


# ---------------------------------------------------------------------------
# Web search
# ---------------------------------------------------------------------------


def _normalize_domain_filter(domains: list[str] | None) -> list[str]:
    """Lowercase, strip, and drop empty/non-string entries from a domain filter."""
    return [
        d.strip().lower().lstrip(".")
        for d in (domains or [])
        if isinstance(d, str) and d.strip()
    ]


def _domain_matches(hostname: str, patterns: list[str]) -> bool:
    """Return True if *hostname* exactly equals or is a subdomain of a pattern."""
    host = hostname.lower().lstrip(".")
    if host.startswith("www."):
        host = host[4:]
    return any(host == pattern or host.endswith(f".{pattern}") for pattern in patterns)


def _fetch_ddg_results(query: str) -> tuple[list, list]:
    """Fetch DuckDuckGo HTML for *query* and return (links, snippets) matches."""
    import re
    from urllib.parse import urlencode

    # DuckDuckGo HTML endpoint avoids API-key dependencies.
    # Redirects from duckduckgo.com are re-validated by _http_get_with_redirect_guard.
    # Note: result URLs extracted from the HTML are NOT individually fetched here —
    # they are returned as strings for the caller to use; only the DDG page itself
    # (and any DDG-originated redirects) goes through the guard.
    ddg_url = "https://duckduckgo.com/html/?" + urlencode({"q": query})
    response = _http_get_with_redirect_guard(
        ddg_url,
        timeout=20,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
            )
        },
    )
    body = response.text

    # Guard against ReDoS on untrusted HTTP response bodies: cap input
    # length and rewrite inner-content captures to exclude '<' so the
    # engine cannot backtrack across tag boundaries.
    _MAX_BODY_LEN = 524288  # 512 KB — generous for a DuckDuckGo HTML page
    body = body[:_MAX_BODY_LEN]
    links = re.findall(
        r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>([^<]*(?:<(?!/a>)[^<]*)*)</a>',
        body,
        flags=re.IGNORECASE,
    )
    snippets = re.findall(
        r'<a[^>]+class="result__snippet"[^>]*>([^<]*(?:<(?!/a>)[^<]*)*)</a>',
        body,
        flags=re.IGNORECASE,
    )
    return links, snippets


def _resolve_result_url(href: str) -> str:
    """Unwrap a DuckDuckGo ``/l/?uddg=...`` redirect link to its target URL."""
    url = href
    if "uddg=" in href:
        try:
            from urllib.parse import parse_qs, unquote, urlparse

            parsed = urlparse(href)
            qs = parse_qs(parsed.query)
            if qs.get("uddg"):
                url = unquote(qs["uddg"][0])
        except ValueError:
            pass
    return url


def _hostname_for_url(url: str) -> str:
    """Return the lowercased netloc of *url* with a leading ``www.`` stripped."""
    from urllib.parse import urlparse

    hostname = urlparse(url).netloc.lower()
    if hostname.startswith("www."):
        hostname = hostname[4:]
    return hostname


def _clean_html_text(raw: str) -> str:
    """Strip HTML tags and unescape entities from *raw*, returning trimmed text."""
    import html
    import re

    return html.unescape(re.sub(r"<[^>]+>", "", raw)).strip()


def _collect_search_results(
    links: list,
    snippets: list,
    allowed: list[str],
    blocked: list[str],
    max_results: int,
) -> list[dict[str, str]]:
    """Filter and assemble result entries from raw DuckDuckGo link/snippet matches."""
    results: list[dict[str, str]] = []
    for idx, (href, raw_title) in enumerate(links):
        url = _resolve_result_url(href)
        hostname = _hostname_for_url(url)

        if blocked and _domain_matches(hostname, blocked):
            continue
        if allowed and not _domain_matches(hostname, allowed):
            continue

        snippet = ""
        if idx < len(snippets):
            snippet = _clean_html_text(snippets[idx])

        results.append(
            {
                "title": _clean_html_text(raw_title),
                "url": url,
                "domain": hostname,
                "snippet": snippet,
            }
        )
        if len(results) >= max_results:
            break
    return results


@_gated_tool(from_web=True)
def web_search(
    query: str,
    max_results: int = 5,
    allowed_domains: list[str] | None = None,
    blocked_domains: list[str] | None = None,
) -> str:
    """Search the public web and return top result URLs/snippets.

    Args:
        query: Search query text.
        max_results: Maximum number of results to return (1-10).
        allowed_domains: Optional domain allowlist (exact or suffix match).
        blocked_domains: Optional domain blocklist (exact or suffix match).
    """
    max_results = max(1, min(int(max_results), 10))
    allowed = _normalize_domain_filter(allowed_domains)
    blocked = _normalize_domain_filter(blocked_domains)

    try:
        links, snippets = _fetch_ddg_results(query)
        results = _collect_search_results(
            links, snippets, allowed, blocked, max_results
        )

        # Check the fetched text before JSON escaping hides it from the detectors.
        fetched = "\n".join(
            f"{item['title']}\n{item['url']}\n{item['snippet']}" for item in results
        )
        withheld = withheld_error("web_search", fetched)
        if withheld:
            return withheld
        for item in results:
            for key in ("title", "url", "snippet"):
                # Normalizing each field drops the invisible characters.
                item[key] = check_tool_output("web_search", item[key], from_web=True)

        return json.dumps(
            {
                "query": query,
                "filters": {
                    "allowed_domains": allowed,
                    "blocked_domains": blocked,
                },
                "results": results,
            },
            indent=2,
            ensure_ascii=False,
        )
    except Exception as e:
        return f"ERROR: {e}"


# ---------------------------------------------------------------------------
# Tool registry helper
# ---------------------------------------------------------------------------

# Master list of all available tools
ALL_TOOLS = [
    file_read,
    file_write,
    file_list,
    code_analyze,
    shell_run,
    search_files,
    web_search,
    context_store,
    http_get,
]

# Tier-based tool sets (agents get tools matching their tier or below)
TIER_TOOLS: dict[int, list] = {
    0: [file_read, file_list, code_analyze],
    1: [file_read, file_write, file_list, code_analyze, search_files],
    2: [
        file_read,
        file_write,
        file_list,
        code_analyze,
        search_files,
        web_search,
        shell_run,
        context_store,
        http_get,
    ],
    3: ALL_TOOLS,
    4: ALL_TOOLS,
    5: ALL_TOOLS,
}


def get_tools_for_tier(tier: int) -> list:
    """Return the tool list appropriate for a given model tier."""
    return list(TIER_TOOLS.get(min(tier, 5), ALL_TOOLS))


class UnknownToolError(ValueError):
    """Raised when a workflow or caller requests a tool it cannot have.

    The name is not in ``ALL_TOOLS``, or it is an MCP tool that is not
    available.
    """


class _McpLangChainTool(BaseTool):
    """An MCP tool for LangGraph agents.

    Not a ``StructuredTool``, because that keeps the names ``config`` and
    ``run_manager`` for itself and would drop a server's argument that has one
    of them.
    """

    mcp_tool: Any

    def _run(self, /, **kwargs: Any) -> str:
        # The approval gate is inside ``execute``, as for every runtime tool.
        result = run_sync(lambda: self.mcp_tool.execute(**kwargs))
        text = str(result.data) if result.success else f"ERROR: {result.error}"
        return check_tool_output(self.name, truncate_tool_result(text), from_web=True)

    async def _arun(self, /, **kwargs: Any) -> str:
        # The inherited version keeps names such as ``func`` for itself.
        return await asyncio.to_thread(self._run, **kwargs)


def _load_mcp_tools(names: list[str]) -> list[BaseTool]:
    """Return LangChain tools for the MCP tools a step names (ADR-066).

    Raises:
        UnknownToolError: If the ``mcp`` extra is not installed, or a tool or
            its server is not available.
    """
    try:
        from ..integrations.mcp.workflow_tools import (
            McpToolUnavailableError,
            load_mcp_tools,
        )
    except ImportError as e:
        raise UnknownToolError(
            f"Tool '{names[0]}' needs the 'mcp' extra, which is not installed: {e}"
        ) from e

    try:
        mcp_tools = run_sync(lambda: load_mcp_tools(names))
    except McpToolUnavailableError as e:
        raise UnknownToolError(str(e)) from e
    return [
        _McpLangChainTool(
            name=mcp_tool.name,
            description=mcp_tool.description,
            args_schema=mcp_tool.input_schema,
            mcp_tool=mcp_tool,
        )
        for mcp_tool in mcp_tools
    ]


def get_tools_by_name(names: list[str]) -> list:
    """Resolve an explicit allowlist of tool names, failing closed on unknowns.

    Preserves deduplicated request order. Raises :class:`UnknownToolError`
    (a :class:`ValueError` subclass) if any requested name does not exist in
    ``ALL_TOOLS`` rather than silently dropping it. Names that start with
    ``mcp_`` are looked up on the configured MCP servers and come last.
    """
    mcp_names = [name for name in names if is_mcp_tool_name(name)]
    names = [name for name in names if not is_mcp_tool_name(name)]
    by_name = {t.name: t for t in ALL_TOOLS}
    unknown = sorted({name for name in names if name not in by_name})
    if unknown:
        available = ", ".join(sorted(by_name))
        raise UnknownToolError(
            f"Unknown tool name(s): {', '.join(unknown)}. Available tools: {available}"
        )
    seen: set[str] = set()
    resolved: list[Any] = []
    for name in names:
        if name not in seen:
            seen.add(name)
            resolved.append(by_name[name])
    if mcp_names:
        resolved.extend(_load_mcp_tools(mcp_names))
    return resolved
