"""LLM output parsing — JSON extraction, normalization, and sentinel artifact parsing.

Provides robust fallback strategies for turning raw LLM text into structured
dicts:

1. :func:`extract_json_candidates` — generate increasingly permissive JSON
   candidate strings from raw model output.
2. :func:`normalize_expected_structure` — coerce variant reviewer shapes into
   canonical ``{"review_report": {"overall_status": "<STATUS>"}}`` form.
3. :func:`parse_llm_json_output` — full JSON parse with fallback to raw-text
   salvage for review-report gating.
4. :func:`extract_files_from_artifact` — extract ``{path: content}`` maps from
   FILE/ENDFILE blocks inside sentinel artifact content.
5. :func:`parse_sentinel_output` — parse the full ``<<<ARTIFACT key>>>`` sentinel
   format produced by coder/reviewer persona prompts.
"""

from __future__ import annotations

import itertools
import json
import re
from typing import TYPE_CHECKING, Any, NamedTuple, cast

if TYPE_CHECKING:
    from collections.abc import Iterator

# ---------------------------------------------------------------------------
# Sentinel regex constants (shared with tool_execution.py callers)
# ---------------------------------------------------------------------------

ARTIFACT_RE = re.compile(
    r"<<<ARTIFACT\s+(\w+)>>>(.*?)<<<ENDARTIFACT>>>",
    re.DOTALL,
)
FILE_BLOCK_RE = re.compile(
    r"^FILE:\s*(.+?)\n(.*?)^ENDFILE\s*$",
    re.DOTALL | re.MULTILINE,
)

# Maximum input length before applying DOTALL regexes on untrusted LLM output.
# Missing closing sentinels cause backtracking; capping input bounds the runtime.
_MAX_SENTINEL_INPUT_LEN = 262144  # 256 KB

# json's decoder recurses per nesting level, so a deeply nested reply raises
# RecursionError rather than JSONDecodeError. Either way it is not JSON we use.
_JSON_PARSE_ERRORS = (json.JSONDecodeError, RecursionError)

_FENCE = "```"
_JSON_FENCE_TAG = "json"

# Backward-compatibility aliases
_ARTIFACT_RE = ARTIFACT_RE
_FILE_BLOCK_RE = FILE_BLOCK_RE


# ---------------------------------------------------------------------------
# JSON candidate generation
# ---------------------------------------------------------------------------


def _strip_outer_fence(raw: str) -> str | None:
    """Strip the outer markdown fence lines (first and last ```), if present.

    Does NOT remove embedded backtick lines inside JSON string values. Returns
    the fence-stripped text, or ``None`` when *raw* is not fenced/empty.
    """
    if not raw.startswith("```"):
        return None
    lines = raw.splitlines()
    start = 1  # skip opening ```json / ``` line
    end = len(lines)
    # Only strip trailing fence if the last non-empty line is a fence marker
    for i in range(len(lines) - 1, -1, -1):
        if lines[i].strip():
            if lines[i].strip().startswith("```"):
                end = i
            break
    fenced = "\n".join(lines[start:end]).strip()
    return fenced or None


def _bracket_span(raw: str, open_ch: str, close_ch: str) -> str | None:
    """Return the substring spanning the first open to last close bracket."""
    first = raw.find(open_ch)
    last = raw.rfind(close_ch)
    if first != -1 and last > first:
        snippet = raw[first : last + 1].strip()
        if snippet:
            return snippet
    return None


def _fenced_objects(text: str) -> list[str]:
    """Return each ```-fenced body that is a ``{…}`` object, wherever it sits.

    Covers fenced payloads with prose (and stray braces) around them.
    Every gap between two consecutive fences is checked once, so the
    scan stays linear however many fences an untrusted reply opens
    without closing; a lazy DOTALL regex rescans the rest of the text
    from each opening fence.
    """
    bounds: list[int] = []
    index = text.find(_FENCE)
    while index != -1:
        bounds.append(index)
        index = text.find(_FENCE, index + len(_FENCE))

    objects: list[str] = []
    for open_at, close_at in itertools.pairwise(bounds):
        body = text[open_at + len(_FENCE) : close_at].strip()
        if body[: len(_JSON_FENCE_TAG)].lower() == _JSON_FENCE_TAG:
            body = body[len(_JSON_FENCE_TAG) :].lstrip()
        if body.startswith("{") and body.endswith("}"):
            objects.append(body)
    return objects


def extract_json_candidates(text: str) -> list[str]:
    """Return increasingly permissive JSON candidates from model output.

    Tries, in order: raw text, markdown-fence-stripped text (outer fence
    only), bracket-span extraction for objects (``{…}``), bracket-span for
    arrays (``[…]``), and each ```json fenced object found mid-text.
    Duplicates are removed while preserving priority order.
    """
    candidates: list[str] = []
    raw = text.strip()
    if raw:
        candidates.append(raw)

    fenced = _strip_outer_fence(raw)
    if fenced:
        candidates.append(fenced)

    # Extract first likely JSON object/array by bracket span
    obj_snippet = _bracket_span(raw, "{", "}")
    if obj_snippet:
        candidates.append(obj_snippet)

    arr_snippet = _bracket_span(raw, "[", "]")
    if arr_snippet:
        candidates.append(arr_snippet)

    candidates.extend(_fenced_objects(raw[:_MAX_SENTINEL_INPUT_LEN]))

    # Deduplicate while preserving order
    seen: set[str] = set()
    ordered: list[str] = []
    for candidate in candidates:
        if candidate not in seen:
            seen.add(candidate)
            ordered.append(candidate)
    return ordered


# Backward-compatibility alias
_extract_json_candidates = extract_json_candidates


# ---------------------------------------------------------------------------
# Structure normalization
# ---------------------------------------------------------------------------


# Lines that can follow a string a mask left open. Valid JSON never continues
# an open string onto a line that starts a member (``"key":``) or holds a whole
# array element (``"value",``), so these two always mark the string's end.
_MEMBER_LINE_RE = re.compile(r'[ \t]*"(?:[^"\\\n]|\\.)*"[ \t]*:')
_ELEMENT_LINE_RE = re.compile(r'[ \t]*"(?:[^"\\\n]|\\.)*"[ \t]*,?[ \t]*(?=\r?\n|\Z)')
# A line of closing brackets, or an array element that opens a container. A
# multi-line code string can contain either, so they are tried only as a second
# repair (``at_brackets``), used when it keeps more of the text.
_CLOSE_LINE_RE = re.compile(r"[ \t]*([}\]])[}\],\t ]*(?=\r?\n|\Z)")
_OPEN_LINE_RE = re.compile(r"[ \t]*[{\[]")
# After a string's closing quote valid JSON allows only these. A quote followed
# by anything else, then the rest of a key (``name":``) or an element
# (``value",``), opens the next value of a string a mask left open on the same
# line, as in compact JSON.
_AFTER_STRING = frozenset(" \t\r\n,:}]")
_REST_OF_KEY_RE = re.compile(r'(?:[^"\\\n]|\\.)*"[ \t]*:')
_REST_OF_ELEMENT_RE = re.compile(r'(?:[^"\\\n]|\\.)*"[ \t]*[,\]]')
_CLOSER_FOR = {"{": "}", "[": "]"}
_REVIEW_REPORT_VALUE_RE = re.compile(r'"review_report"\s*:\s*(?=\{)')


class _Frame(NamedTuple):
    """One open container.

    Frames share their parents, so a snapshot is O(1).
    """

    closer: str
    parent: _Frame | None


def _closers(frame: _Frame | None) -> str:
    """Return the brackets that close every container open at *frame*."""
    parts: list[str] = []
    while frame is not None:
        parts.append(frame.closer)
        frame = frame.parent
    return "".join(parts)


class _Repair(NamedTuple):
    """A repaired JSON object and how much of the input it accounts for."""

    text: str
    consumed: int  # index just past the last input character the repair kept


def _quote_opens_next_value(text: str, index: int, closer: str) -> bool:
    """Return whether the quote at ``text[index]`` opens a value, not ends one.

    Only text that is invalid JSON qualifies: the quote must be followed by
    a character no closing quote can be followed by.
    """
    following = text[index + 1 : index + 2]
    if not following or following in _AFTER_STRING:
        return False
    rest = _REST_OF_KEY_RE if closer == "}" else _REST_OF_ELEMENT_RE
    return rest.match(text, index + 1) is not None


def _string_end_at_newline(
    text: str, index: int, closer: str, *, at_brackets: bool
) -> str | None:
    """Return the text that ends a string left open at the newline ``text[index]``.

    *closer* is the bracket that closes the innermost open container.
    Returns ``None`` when the next line gives no reason to end the string.
    """
    after = index + 1
    if closer == "}" and _MEMBER_LINE_RE.match(text, after):
        return '",'
    if closer == "]" and _ELEMENT_LINE_RE.match(text, after):
        return '",'
    if not at_brackets:
        return None
    close_line = _CLOSE_LINE_RE.match(text, after)
    if close_line is not None and close_line.group(1) == closer:
        return '"'
    if closer == "]" and _OPEN_LINE_RE.match(text, after):
        return '",'
    return None


def _repair_json_object(
    text: str, start: int, *, at_brackets: bool = False
) -> _Repair | None:
    """Repair the JSON object that opens at ``text[start]``.

    Mends two kinds of damage seen in reviewer reports:

    * A string left open at the end of a line. The response sanitizer masks
      ``password=<non-space run>``, so a masked ``"…Password=x\\"",`` loses
      the string's closing quote and the member's comma. The string is closed
      when the next line starts a member or holds a whole array element, and,
      with *at_brackets*, when it is the open container's closing bracket.
    * Truncation (an output-token cap, or a prefix copied from a run log): the
      text is cut back to the last complete value and the containers still
      open there are closed.

    Returns ``None`` for a mismatched closing bracket or nothing to keep.
    """
    out: list[str] = []
    stack: _Frame | None = None
    cut: tuple[int, _Frame | None, int] | None = None
    in_string = escaped = False
    end = min(len(text), start + _MAX_SENTINEL_INPUT_LEN)
    for index in range(start, end):
        ch = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                if stack is not None and _quote_opens_next_value(
                    text, index, stack.closer
                ):
                    # End the open string; this quote opens the next value.
                    out.append('"')
                    cut = (len(out), stack, index)
                    out.append(",")
                else:
                    in_string = False
            elif ch == "\n" and stack is not None:
                ending = _string_end_at_newline(
                    text, index, stack.closer, at_brackets=at_brackets
                )
                if ending is not None:
                    out.append('"')
                    cut = (len(out), stack, index)
                    out.append(ending[1:])
                    in_string = False
            out.append(ch)
            continue
        if ch == ",":
            cut = (len(out), stack, index)
        out.append(ch)
        if ch == '"':
            in_string = True
        elif ch in _CLOSER_FOR:
            stack = _Frame(_CLOSER_FOR[ch], stack)
            cut = (len(out), stack, index + 1)
        elif ch in "}]":
            if stack is None or stack.closer != ch:
                return None
            stack = stack.parent
            if stack is None:
                return _Repair("".join(out), index + 1)
            cut = (len(out), stack, index + 1)
    if cut is None:
        return None
    if not in_string:
        closed = _close_after_final_value("".join(out), _closers(stack))
        if closed is not None:
            return _Repair(closed, end)
    kept, still_open, consumed = cut
    return _Repair("".join(out[:kept]) + _closers(still_open), consumed)


def _best_repair(text: str, start: int) -> dict[str, Any] | None:
    """Parse the repair of the object at *start* that keeps the most input.

    The bracket-line repair can end a multi-line code string early, which
    stops it short of the object's real end, so it loses to the plain
    repair. When a mask left an object's last member open, the plain repair
    folds the following ``},`` and ``{`` lines into that string. Both then
    reach the same end, and the one that kept more JSON values wins.
    """
    best: dict[str, Any] | None = None
    best_rank = (-1, -1)
    for at_brackets in (False, True):
        repair = _repair_json_object(text, start, at_brackets=at_brackets)
        parsed = _loads_dict(repair.text) if repair is not None else None
        if parsed is not None and repair is not None:
            rank = (repair.consumed, _count_values(parsed))
            if rank > best_rank:
                best, best_rank = parsed, rank
    return best


def _count_values(value: Any) -> int:
    """Count the JSON values in *value*, itself included (no recursion)."""
    count = 0
    pending = [value]
    while pending:
        item = pending.pop()
        count += 1
        if isinstance(item, dict):
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
    return count


def _close_after_final_value(text: str, closers: str) -> str | None:
    """Close *text* as is when it was cut right after a complete value.

    Keeps a final string, literal or closed container that has no comma
    after it yet. A final number is not kept: ``7`` may be all of
    ``7.8``'s digits that arrived, and a wrong score is worse than none.
    """
    tail = text.rstrip()
    if not tail or tail[-1].isdigit():
        return None
    closed = tail + closers
    return closed if _loads_dict(closed) is not None else None


def _loads_dict(candidate: str | None) -> dict[str, Any] | None:
    """Parse *candidate* as a JSON object, or return ``None``."""
    if not candidate:
        return None
    try:
        parsed = json.loads(candidate, strict=False)
    except _JSON_PARSE_ERRORS:
        return None
    return cast("dict[str, Any]", parsed) if isinstance(parsed, dict) else None


def _report_from_mapping(mapping: dict[str, Any] | None) -> dict[str, Any] | None:
    """Return the review report carried by *mapping*, or ``None``.

    Accepts the wrapped shapes (``review_report`` or ``review``) and a bare
    report with a top-level ``overall_status``, which is what the reviewer
    prompt's ``<<<ARTIFACT review_report>>>`` block contains.
    """
    if mapping is None:
        return None
    for key in ("review_report", "review"):
        value = mapping.get(key)
        if isinstance(value, dict):
            return cast("dict[str, Any]", value)
    if isinstance(mapping.get("overall_status"), str):
        return {
            k: v
            for k, v in mapping.items()
            if k not in {"raw_response", "review_report"}
        }
    return None


# How strongly a parsed object is the step's review report. A reply may state
# a preliminary status, even an annotated one, before its real report.
_NO_REPORT, _STATUS_ONLY, _FULL_REPORT, _WRAPPED_REPORT = 0, 1, 2, 3
# Fields of the reviewer prompt's report schema, beyond overall_status.
_REPORT_FIELDS = frozenset(
    {"quality_score", "summary", "findings", "positive_observations"}
)


def _report_rank(mapping: dict[str, Any] | None) -> int:
    """Rank how clearly *mapping* is, or wraps, a review report.

    A report counts as full only when it carries one of the schema's report
    fields; any other key, such as a ``note`` on a preliminary status, does
    not. A full report under ``review_report`` (or ``review``) ranks above a
    bare one. A report without those fields, wrapped or not, ranks as a
    status.
    """
    if mapping is None:
        return _NO_REPORT
    for key in ("review_report", "review"):
        value = mapping.get(key)
        if isinstance(value, dict):
            return _wrapped_rank(value)
    if not isinstance(mapping.get("overall_status"), str):
        return _NO_REPORT
    return _FULL_REPORT if _has_report_fields(mapping) else _STATUS_ONLY


def _wrapped_rank(report: dict[str, Any]) -> int:
    """Rank a report found under a ``review_report`` key."""
    return _WRAPPED_REPORT if _has_report_fields(report) else _STATUS_ONLY


def _has_report_fields(report: dict[str, Any]) -> bool:
    """Return whether *report* carries any of the schema's report fields."""
    return not _REPORT_FIELDS.isdisjoint(report)


def _recover_ranked_report(text: str) -> tuple[int, dict[str, Any]] | None:
    """Recover the best-ranked review report in *text*, repairing damage.

    Returns the first report of the highest :func:`_report_rank` from
    :func:`_ranked_reports`, stopping early at a wrapped one, or ``None``
    when there is no report at all.
    """
    best: tuple[int, dict[str, Any]] | None = None
    for rank, report in _ranked_reports(text):
        if best is None or rank > best[0]:
            best = (rank, report)
            if rank == _WRAPPED_REPORT:
                break
    return best


def _recover_review_report(text: str) -> dict[str, Any] | None:
    """Recover the review report from model text, repairing damaged JSON.

    Returns ``None`` when no report is found, so the caller can fall back to
    salvaging the status alone.
    """
    ranked = _recover_ranked_report(text)
    return ranked[1] if ranked is not None else None


def _ranked_reports(text: str) -> Iterator[tuple[int, dict[str, Any]]]:
    """Yield ``(rank, report)`` for each report in *text*.

    Parsed candidates come first, then repaired objects. Repairs start at
    :func:`_report_starts`, then after the first ``"review_report":`` key.
    Only the first key is tried: each repair can scan to the end of the
    text, so trying every key would be quadratic on a reply that repeats it.
    """
    for candidate in extract_json_candidates(text):
        yield from _ranked(_loads_dict(candidate))

    capped = text[:_MAX_SENTINEL_INPUT_LEN]
    for start in _report_starts(capped):
        yield from _ranked(_best_repair(capped, start))
    for value_start in _report_key_starts(capped):
        report = _best_repair(capped, value_start)
        if report is not None:
            yield _wrapped_rank(report), report


def _report_key_starts(text: str) -> list[int]:
    """Return where the first and the last ``"review_report":`` values open.

    The first key may hold a preliminary status and the last the real
    report. Trying only these two keeps the repairs linear on a reply
    that repeats the key.
    """
    starts: list[int] = []
    first = _REVIEW_REPORT_VALUE_RE.search(text)
    if first is not None:
        starts.append(first.end())
    last = _REVIEW_REPORT_VALUE_RE.match(text, max(text.rfind('"review_report"'), 0))
    if last is not None and last.end() not in starts:
        starts.append(last.end())
    return starts


def _ranked(mapping: dict[str, Any] | None) -> Iterator[tuple[int, dict[str, Any]]]:
    """Yield *mapping*'s report with its rank, if it carries one."""
    rank = _report_rank(mapping)
    report = _report_from_mapping(mapping)
    if rank != _NO_REPORT and report is not None:
        yield rank, report


def _report_starts(text: str) -> list[int]:
    """Return where a report object may open, at most one per kind of marker.

    The first ``{`` in the text, the first after the first fence, the first
    after the last fence (a truncated report is usually the final block,
    its closing fence cut off), the last ``{`` that opens a line (where an
    unfenced top-level object usually starts) and the first after a
    ``review_report`` artifact marker. So neither a brace in prose nor a
    preliminary or explanatory object before the payload hides it. A fixed
    number of starts keeps the repairs linear.
    """
    last_line_brace = text.rfind("\n{")
    markers = [
        0,
        text.find(_FENCE),
        text.rfind(_FENCE),
        last_line_brace + 1 if last_line_brace != -1 else -1,
        text.find("<<<ARTIFACT review_report>>>"),
    ]
    starts: list[int] = []
    for at in markers:
        brace = text.find("{", at) if at != -1 else -1
        if brace != -1 and brace not in starts:
            starts.append(brace)
    return starts


def _text_as_report(text: str) -> dict[str, Any]:
    """Keep a prose review as the report's ``summary``.

    The step that acts on the review can then read its findings. Blank
    text gives a placeholder, which output contracts reject.
    """
    summary = text.strip()
    return {"summary": summary} if summary else {"placeholder": True}


def _review_report_from_raw_text(raw_text: str) -> dict[str, Any]:
    """Build a review_report from free-form text.

    ``overall_status`` is set only when the text states one; the caller
    supplies the default.
    """
    from .contracts import ReviewStatus

    status_match = re.search(
        r'"?overall_status"?\s*[:=]\s*"?([A-Z_\-]+)"?',
        raw_text,
        flags=re.IGNORECASE,
    )
    approved_match = re.search(
        r'"?approved"?\s*[:=]\s*(true|false)',
        raw_text,
        flags=re.IGNORECASE,
    )

    if status_match:
        raw_status = status_match.group(1).strip()
    elif approved_match:
        raw_status = (
            "APPROVED" if approved_match.group(1).lower() == "true" else "NEEDS_FIXES"
        )
    else:
        raw_status = None

    report = _text_as_report(raw_text)
    if raw_status is not None:
        report["overall_status"] = ReviewStatus.normalize(raw_status).value
    return report


def _finalize_review_report_status(parsed: dict[str, Any], rr: dict[str, Any]) -> None:
    """Ensure rr has a normalized overall_status, promoting top-level if needed."""
    from .contracts import ReviewStatus

    top_level_status = parsed.get("overall_status")
    if isinstance(top_level_status, str) and "overall_status" not in rr:
        rr["overall_status"] = top_level_status

    if "overall_status" not in rr:
        approved = rr.get("approved")
        raw_status = "APPROVED" if approved is True else None
        rr["overall_status"] = ReviewStatus.normalize(raw_status).value
    else:
        # Normalize whatever value is already present
        rr["overall_status"] = ReviewStatus.normalize(rr["overall_status"]).value


def _normalize_review_report_key(parsed: dict[str, Any]) -> None:
    """Coerce variant reviewer shapes into a canonical review_report dict."""
    rr = parsed.get("review_report")
    if not isinstance(rr, dict) and isinstance(parsed.get("review"), dict):
        rr = parsed.get("review")
        parsed["review_report"] = rr

    # A review_report artifact whose JSON did not parse arrives as a string.
    # Recover the report from that string instead of discarding it.
    if isinstance(rr, str):
        rr = _recover_review_report(rr) or _review_report_from_raw_text(rr)

    # Recover nested reviewer payload so when-conditions can resolve.
    if not isinstance(rr, dict) and isinstance(parsed.get("raw_response"), str):
        rr = _recover_review_report(str(parsed.get("raw_response")))

    # The parsed object itself may be a bare report.
    if not isinstance(rr, dict):
        rr = _report_from_mapping(parsed)

    if not isinstance(rr, dict):
        rr = _review_report_from_raw_text(str(parsed.get("raw_response", "")))
        parsed["review_report"] = rr

    if isinstance(rr, dict):
        _finalize_review_report_status(parsed, rr)
        parsed["review_report"] = rr


def _compute_missing_keys(
    parsed: dict[str, Any], expected_output_keys: list[str]
) -> list[str]:
    """Return expected keys absent from *parsed* (ignoring ``raw_response``).

    Preserves the order of *expected_output_keys* so promotion is
    deterministic.
    """
    return [k for k in expected_output_keys if k not in parsed and k != "raw_response"]


def _promote_keys_from_candidate(
    parsed: dict[str, Any],
    nested_parsed: dict[str, Any],
    missing_keys: list[str],
) -> bool:
    """Copy any *missing_keys* found in *nested_parsed* up into *parsed*.

    Only promotes keys the caller expects and never stomps existing keys.
    Returns ``True`` if at least one key was promoted.
    """
    promoted = False
    for key in missing_keys:
        if key in nested_parsed and key not in parsed:
            parsed[key] = nested_parsed[key]
            promoted = True
    return promoted


def _promote_missing_keys_from_raw(
    parsed: dict[str, Any], expected_output_keys: list[str]
) -> None:
    """Promote expected keys nested inside raw_response to the top level.

    When the parsed dict only has ``raw_response`` (the outer parse succeeded
    but all content is inside a nested JSON blob), try to extract the expected
    keys from that nested JSON.
    """
    missing_keys = _compute_missing_keys(parsed, expected_output_keys)
    if not (missing_keys and isinstance(parsed.get("raw_response"), str)):
        return

    nested_raw = str(parsed["raw_response"])
    for candidate in extract_json_candidates(nested_raw):
        try:
            nested_parsed = json.loads(candidate, strict=False)
        except _JSON_PARSE_ERRORS:
            continue
        if not isinstance(nested_parsed, dict):
            continue
        if _promote_keys_from_candidate(parsed, nested_parsed, missing_keys):
            break


def normalize_expected_structure(
    parsed: dict[str, Any],
    expected_output_keys: list[str] | None,
) -> dict[str, Any]:
    """Normalize parsed LLM output to match expected workflow output keys.

    Primary focus is ``review_report`` normalization: LLM reviewer outputs
    arrive in many variant shapes (``review``, ``raw_response``, nested JSON,
    ``approved`` boolean, etc.).  This function coerces all variants into a
    canonical ``{"review_report": {"overall_status": "<STATUS>"}}`` structure
    using :meth:`ReviewStatus.normalize` so that downstream ``when``-conditions
    can reliably gate on approval status.
    """
    if not expected_output_keys:
        return parsed

    # Normalize legacy/variant reviewer output into review_report.
    if "review_report" in expected_output_keys:
        _normalize_review_report_key(parsed)

    # General recovery: promote expected keys nested inside raw_response.
    _promote_missing_keys_from_raw(parsed, expected_output_keys)

    return parsed


# Backward-compatibility alias
_normalize_expected_structure = normalize_expected_structure


def _salvage_expected_keys_from_jsonish(
    response: str,
    expected_output_keys: list[str] | None,
) -> dict[str, Any]:
    """Best-effort extraction of expected top-level keys from malformed JSON.

    When the model output is nearly JSON but truncated/malformed, full
    ``json.loads`` can fail and downstream steps receive only ``raw_response``.
    This helper scans for ``"<key>":`` anchors and uses ``raw_decode`` to
    parse each individual value independently.

    Returns only keys that were successfully decoded.
    """
    if not expected_output_keys:
        return {}

    decoder = json.JSONDecoder(strict=False)
    salvaged: dict[str, Any] = {}

    for key in expected_output_keys:
        key_pattern = re.compile(rf'"{re.escape(key)}"\s*:\s*')
        for match in key_pattern.finditer(response):
            value_start = match.end()
            while value_start < len(response) and response[value_start].isspace():
                value_start += 1
            try:
                value, _ = decoder.raw_decode(response, idx=value_start)
                salvaged[key] = value
                break
            except _JSON_PARSE_ERRORS:
                continue

    return salvaged


# ---------------------------------------------------------------------------
# JSON output parsing
# ---------------------------------------------------------------------------


def _carries_declared_output(
    parsed: dict[str, Any], expected_output_keys: list[str]
) -> bool:
    """Return whether *parsed* holds a declared output (or a review report)."""
    if any(key in parsed for key in expected_output_keys):
        return True
    return "review_report" in expected_output_keys and (
        _report_from_mapping(parsed) is not None
    )


# A candidate that carries some declared output but no full report ranks as
# a status-only report does: below a full or wrapped report.
_DECLARED_OUTPUT = _STATUS_ONLY


def _candidate_rank(parsed: dict[str, Any], expected_output_keys: list[str]) -> int:
    """Rank *parsed* against the step's declared outputs.

    When a ``review_report`` is expected, a wrapped or full report (see
    :func:`_report_rank`) beats any other declared output. ``overall_status``
    is itself a declared output in some workflows, so a preliminary status
    block, annotated or not, would otherwise outrank the report after it.
    """
    if "review_report" in expected_output_keys:
        rank = _report_rank(parsed)
        if rank >= _FULL_REPORT:
            return rank
    if _carries_declared_output(parsed, expected_output_keys):
        return _DECLARED_OUTPUT
    return _NO_REPORT


def select_json_dict(
    text: str, expected_output_keys: list[str] | None = None
) -> dict[str, Any] | None:
    """Return the JSON object in *text* that carries the step's outputs.

    Walks :func:`extract_json_candidates` in order and returns the first
    object of the best :func:`_candidate_rank`, so an explanatory block or a
    preliminary status before the real result is skipped. With no declared
    keys the first object is returned. Parsing uses ``strict=False``, so
    literal control characters (bare newlines) inside string values are
    tolerated.
    """
    best: dict[str, Any] | None = None
    best_rank = -1
    top_rank = (
        _WRAPPED_REPORT
        if expected_output_keys and "review_report" in expected_output_keys
        else _DECLARED_OUTPUT
    )
    for candidate in extract_json_candidates(text):
        parsed = _loads_dict(candidate)
        if parsed is None:
            continue
        rank = (
            _candidate_rank(parsed, expected_output_keys)
            if expected_output_keys
            else _DECLARED_OUTPUT
        )
        if rank > best_rank:
            best, best_rank = parsed, rank
            if rank >= top_rank:
                break
    return best


def parse_json_step_output(
    text: str, expected_output_keys: list[str] | None
) -> dict[str, Any] | None:
    """Select and normalize the JSON object in *text*; ``None`` if none parses.

    When a ``review_report`` is expected but the selected object holds no
    full report (an explanatory block, or a preliminary status), the report
    is recovered from the rest of the text. It may sit in a later block that
    is too damaged to parse as it stands.
    """
    parsed = select_json_dict(text, expected_output_keys)
    if parsed is None:
        return None
    if (
        expected_output_keys
        and "review_report" in expected_output_keys
        and _candidate_rank(parsed, expected_output_keys) < _FULL_REPORT
    ):
        ranked = _recover_ranked_report(text)
        if ranked is not None and (
            ranked[0] >= _FULL_REPORT
            or not _carries_declared_output(parsed, expected_output_keys)
        ):
            parsed = {**parsed, "review_report": ranked[1]}
    return normalize_expected_structure(parsed, expected_output_keys)


def parse_llm_json_output(
    response: str,
    expected_output_keys: list[str] | None,
) -> dict[str, Any]:
    """Parse model text output into a JSON dict with robust fallbacks.

    Selects a candidate with :func:`select_json_dict`. If none parses,
    returns ``{"raw_response": response}`` with a best-effort
    ``review_report`` salvaged from raw text (if expected).
    """
    parsed = parse_json_step_output(response, expected_output_keys)
    if parsed is not None:
        return parsed

    fallback: dict[str, Any] = {"raw_response": response}

    # Try to salvage expected non-review keys (e.g., api_spec/db_schema)
    # from JSON-like responses that are malformed/truncated.
    fallback.update(_salvage_expected_keys_from_jsonish(response, expected_output_keys))

    if not (expected_output_keys and "review_report" in expected_output_keys):
        return fallback

    # This step expects review_report but the model returned malformed JSON.
    # Keep whatever report can be recovered.
    rank, report = _fallback_report(fallback.get("review_report"), response)
    fallback["review_report"] = {
        **report,
        **_fallback_status(rank, report, response),
    }
    return fallback


def _fallback_report(salvaged: Any, response: str) -> tuple[int, dict[str, Any]]:
    """Pick the report for a reply that did not parse, with its rank.

    *salvaged* is the value of the first ``"review_report":`` key. It is used
    when it is a full wrapped report, or when nothing in the text ranks
    above it. That first key may hold only a preliminary status.
    """
    salvaged_rank = (
        _wrapped_rank(salvaged) if isinstance(salvaged, dict) else _NO_REPORT
    )
    if salvaged_rank == _WRAPPED_REPORT:
        return salvaged_rank, salvaged
    recovered = _recover_ranked_report(response)
    if recovered is not None and recovered[0] > salvaged_rank:
        return recovered
    if isinstance(salvaged, dict):
        return salvaged_rank, salvaged
    return recovered or (_NO_REPORT, {})


def _fallback_status(
    rank: int, report: dict[str, Any], response: str
) -> dict[str, Any]:
    """Return a wrapped or full report's own status, else one from raw text.

    The raw-text salvage takes the first ``overall_status`` in the reply,
    which may be a preliminary one stated before the report. A reply with no
    full report keeps its text beside that status.
    """
    status = report.get("overall_status")
    if rank >= _FULL_REPORT and isinstance(status, str) and status.strip():
        return {"overall_status": status.strip().upper().replace(" ", "_")}
    salvaged = _salvage_review_report_from_text(response)
    if rank >= _FULL_REPORT:
        return salvaged
    return {**_text_as_report(response), **salvaged}


def _salvage_review_report_from_text(response: str) -> dict[str, Any]:
    """Salvage a review_report dict from malformed/truncated model text.

    Conservative default: if approval cannot be proven, force the rework path.
    """
    status_match = re.search(
        r'"?overall_status"?\s*[:=]\s*"?([A-Z_\-]+)"?',
        response,
        flags=re.IGNORECASE,
    )
    approved_match = re.search(
        r'"?approved"?\s*[:=]\s*(true|false)',
        response,
        flags=re.IGNORECASE,
    )

    if status_match:
        raw_status = status_match.group(1).strip()
        normalized = raw_status.upper().replace(" ", "_")
        return {"overall_status": normalized}
    if approved_match:
        is_approved = approved_match.group(1).lower() == "true"
        return {"overall_status": "APPROVED" if is_approved else "NEEDS_FIXES"}
    return {"overall_status": "NEEDS_FIXES"}


# Backward-compatibility alias
_parse_llm_json_output = parse_llm_json_output


# ---------------------------------------------------------------------------
# Sentinel artifact parsing
# ---------------------------------------------------------------------------


def extract_files_from_artifact(content: str) -> dict[str, str]:
    """Return ``{path: content}`` for every FILE/ENDFILE block in *content*.

    Supports the R4 one-file-per-path model: callers can iterate over
    individual files rather than treating the artifact as a single blob.
    Returns an empty dict when no FILE blocks are present.
    """
    # Guard against ReDoS: cap input length before applying DOTALL regexes
    # on untrusted LLM content (missing ENDFILE sentinel triggers backtracking).
    if len(content) > _MAX_SENTINEL_INPUT_LEN:
        content = content[:_MAX_SENTINEL_INPUT_LEN]
    return {
        match.group(1).strip(): match.group(2)
        for match in FILE_BLOCK_RE.finditer(content)
    }


# Backward-compatibility alias
_extract_files_from_artifact = extract_files_from_artifact


def parse_sentinel_output(
    text: str,
    expected_output_keys: list[str] | None,
) -> dict[str, Any] | None:
    """Parse the sentinel artifact format produced by coder.md prompts.

    Looks for blocks of the form::

        <<<ARTIFACT key>>>
        FILE: path/to/file.py
        content
        ENDFILE
        <<<ENDARTIFACT>>>

    JSON-shaped artifact content (starting with ``{`` or ``[``) is parsed as
    JSON; all other content is kept as a raw string.

    For code artifacts that contain FILE/ENDFILE blocks, an additional
    ``<key>_files`` entry is added to the result dict mapping each file path to
    its content — this lets downstream steps iterate individual files (R4
    pattern) without changing the primary ``<key>`` value.

    Returns ``None`` when no sentinel blocks are found so callers can fall back
    to JSON parsing.
    """
    # Guard against ReDoS: cap input length before applying DOTALL regexes
    # on untrusted LLM text (missing <<<ENDARTIFACT>>> triggers backtracking).
    if len(text) > _MAX_SENTINEL_INPUT_LEN:
        text = text[:_MAX_SENTINEL_INPUT_LEN]
    matches = ARTIFACT_RE.findall(text)
    if not matches:
        return None

    result: dict[str, Any] = {}
    for key, raw_content in matches:
        content = raw_content.strip()
        stripped = content.lstrip()
        if stripped.startswith(("{", "[")):
            try:
                result[key] = json.loads(content, strict=False)
                continue
            except _JSON_PARSE_ERRORS:
                pass
        # Keep raw string for backward compatibility
        result[key] = content
        # Also expose per-file dict for R4 consumers
        files = extract_files_from_artifact(content)
        if files:
            result[f"{key}_files"] = files

    if expected_output_keys and "review_report" in expected_output_keys:
        result = normalize_expected_structure(result, expected_output_keys)
    return result


# Backward-compatibility alias
_parse_sentinel_output = parse_sentinel_output
