"""Typed content contracts for artifacts passed between workflow steps.

Artifact contracts are opt-in, and every shipped workflow declares them for
each value one step hands to another. A step without ``input_contracts`` or
``output_contracts`` keeps the key-only behavior.
"""

from __future__ import annotations

import json
import re
import warnings
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from .llm_output_parsing import FILE_BLOCK_RE
from .settings import is_agentic_no_llm_enabled

CODE_ARTIFACT = "code_artifact"
NON_EMPTY = "non_empty"
PRESENT = "present"
LABEL = "label"
_SUPPORTED_KINDS = frozenset({CODE_ARTIFACT, LABEL, NON_EMPTY, PRESENT})
_PLACEHOLDER_KEYS = frozenset(
    {"description", "error", "message", "note", "placeholder", "status"}
)
# Lower-case ``placeholder`` used as a name (the input attribute, a property, a
# CSS selector) is code; "a placeholder" and the capitalised word are prose.
_PLACEHOLDER_TEXT_RE = re.compile(
    r"\b(?:"
    r"not (?:available|generated|included|provided)|"
    r"no (?:backend |source )?code|"
    r"an? placeholder|"
    r"(?-i:Placeholder|PLACEHOLDER|"
    r"(?<![.:{-])placeholder(?!\s*[=:?,}\])]))|"
    r"see [\w.-]+ for (?:implementation|details)|"
    r"refer to [\w.-]+|"
    r"cannot (?:generate|provide)|"
    r"unable to (?:generate|provide)"
    r")\b",
    flags=re.IGNORECASE,
)
_MAX_ARTIFACT_LENGTH = 262144
# Only scan file sources this short for refusal/placeholder prose. Real
# generated source files legitimately contain phrases like "see README.md
# for details" in comments; an LLM refusal standing in for a file is a
# sentence or two, not hundreds of characters of code.
_PLACEHOLDER_SCAN_MAX_CHARS = 400
_WINDOWS_DEVICE_RE = re.compile(
    r"^(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?$", re.I
)


@dataclass(frozen=True, slots=True)
class ArtifactContract:
    """Immutable declaration for one canonical artifact value.

    ``values`` lists the words a ``label`` may be; empty allows any one word.
    """

    kind: str
    required: bool = True
    aliases: tuple[str, ...] = ()
    values: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ContractDiagnostic:
    """Machine-readable reason an artifact failed its declared contract."""

    field: str
    kind: str
    code: str
    message: str

    def as_dict(self) -> dict[str, str]:
        """Return a JSON-serializable diagnostic."""
        return {
            "field": self.field,
            "kind": self.kind,
            "code": self.code,
            "message": self.message,
        }


class ArtifactContractError(ValueError):
    """Raised when required step inputs or outputs violate their contracts."""

    def __init__(self, diagnostics: list[ContractDiagnostic]) -> None:
        self.diagnostics = tuple(diagnostics)
        summary = "; ".join(
            f"{item.field}: {item.message}" for item in self.diagnostics
        )
        super().__init__(f"Artifact contract validation failed: {summary}")


def describe_rejection(diagnostics: Iterable[Mapping[str, str]]) -> str:
    """Join contract diagnostics into one line (field and reason, no content)."""
    return "; ".join(f"{item['field']} {item['message']}" for item in diagnostics)


def reask_note(reason: str) -> str:
    """Tell a model why its previous answer was rejected, on either engine."""
    return (
        f"Your previous answer to this task was rejected: {reason}. Return the "
        "complete answer again with that corrected. Leave an optional block out "
        "completely when you have no content for it."
    )


class ArtifactContractConfigError(ValueError):
    """Raised when a workflow declares an invalid artifact contract."""


def parse_artifact_contracts(
    raw: Any,
    *,
    location: str,
) -> dict[str, ArtifactContract]:
    """Parse an optional YAML contract mapping.

    The supported shape is::

        backend_code:
          kind: code_artifact
          required: true
          aliases: [api_code]
        verdict:
          kind: label
          values: [APPROVED, REJECTED]
    """
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise ArtifactContractConfigError(f"{location} must be a mapping")

    contracts: dict[str, ArtifactContract] = {}
    owners: dict[str, str] = {}
    for field_name, declaration in raw.items():
        if not isinstance(field_name, str) or not field_name.strip():
            raise ArtifactContractConfigError(
                f"{location} field names must be non-empty strings"
            )
        if isinstance(declaration, str):
            declaration = {"kind": declaration}
        if not isinstance(declaration, Mapping):
            raise ArtifactContractConfigError(
                f"{location}.{field_name} must be a mapping or contract kind"
            )

        unknown = set(declaration) - {"kind", "required", "aliases", "values"}
        if unknown:
            raise ArtifactContractConfigError(
                f"{location}.{field_name} has unknown fields: {sorted(unknown)}"
            )
        kind = declaration.get("kind")
        # Check the type first: a list or mapping (e.g. ``kind: [code_artifact]``
        # in YAML) is unhashable, so the set lookup would raise TypeError.
        if not isinstance(kind, str) or kind not in _SUPPORTED_KINDS:
            raise ArtifactContractConfigError(
                f"{location}.{field_name}.kind must be one of "
                f"{sorted(_SUPPORTED_KINDS)}"
            )
        required = declaration.get("required", True)
        if not isinstance(required, bool):
            raise ArtifactContractConfigError(
                f"{location}.{field_name}.required must be a boolean"
            )
        raw_aliases = declaration.get("aliases", [])
        if not isinstance(raw_aliases, list) or not all(
            isinstance(alias, str) and alias.strip() for alias in raw_aliases
        ):
            raise ArtifactContractConfigError(
                f"{location}.{field_name}.aliases must be a list of strings"
            )
        aliases = tuple(dict.fromkeys(raw_aliases))
        values = declaration.get("values", [])
        if not isinstance(values, list) or not all(
            isinstance(value, str) and value.strip() for value in values
        ):
            raise ArtifactContractConfigError(
                f"{location}.{field_name}.values must be a list of strings"
            )
        if values and kind != LABEL:
            raise ArtifactContractConfigError(
                f"{location}.{field_name}.values applies only to kind {LABEL!r}"
            )
        if field_name in aliases:
            raise ArtifactContractConfigError(
                f"{location}.{field_name} cannot alias itself"
            )
        for contract_name in (field_name, *aliases):
            owner = owners.get(contract_name)
            if owner is not None:
                raise ArtifactContractConfigError(
                    f"{location}.{field_name} name {contract_name!r} collides "
                    f"with contract {owner!r}"
                )
            owners[contract_name] = field_name
        contracts[field_name] = ArtifactContract(
            kind=kind,
            required=required,
            aliases=aliases,
            values=tuple(values),
        )
    return contracts


def validate_contract_bindings(
    contracts: Mapping[str, ArtifactContract],
    declared_keys: Mapping[str, Any],
    *,
    location: str,
) -> None:
    """Reject canonical contracts that do not bind to a declared step field."""
    unbound = sorted(set(contracts) - set(declared_keys))
    if unbound:
        raise ArtifactContractConfigError(
            f"{location} keys must exist in the corresponding mapping: {unbound}"
        )


def _diagnostic(
    field_name: str,
    code: str,
    message: str,
    kind: str = CODE_ARTIFACT,
) -> ContractDiagnostic:
    return ContractDiagnostic(
        field=field_name,
        kind=kind,
        code=code,
        message=message,
    )


def _safe_relative_path(path_value: str) -> bool:
    """Return whether a model-supplied artifact path stays relative."""
    if not path_value or path_value != path_value.strip():
        return False
    if any(ord(char) < 32 or ord(char) == 127 for char in path_value):
        return False
    normalized = path_value.replace("\\", "/")
    if normalized.startswith("/") or ":" in normalized:
        return False
    raw_parts = normalized.split("/")
    if any(
        part in {"", ".", ".."}
        or part.endswith((".", " "))
        or _WINDOWS_DEVICE_RE.fullmatch(part) is not None
        for part in raw_parts
    ):
        return False
    return not PurePosixPath(normalized).is_absolute()


def _is_package_marker(path_value: str) -> bool:
    """Return True for a Python ``__init__.py``, which is often empty."""
    return PurePosixPath(path_value.replace("\\", "/")).name == "__init__.py"


def check_source_syntax(path: str, source: str) -> str | None:
    """Return why ``source`` does not parse, or ``None`` when it does.

    Python is compiled (never run) and JSON parsed. Other suffixes need
    a toolchain this check does not have, so they pass unchecked.
    """
    if path.endswith(".py"):
        try:
            with warnings.catch_warnings():
                # An invalid escape in generated code is not our warning.
                warnings.simplefilter("ignore")
                compile(source, path, "exec", dont_inherit=True)
        except (SyntaxError, ValueError, RecursionError, MemoryError) as err:
            line = getattr(err, "lineno", None)
            where = f"{path}:{line}" if line else path
            return f"{where}: {getattr(err, 'msg', None) or err}"
    elif path.endswith(".json"):
        try:
            json.loads(source)
        except json.JSONDecodeError as err:
            return f"{path}:{err.lineno}: {err.msg}"
        except RecursionError:
            return f"{path}: nested too deeply"
    return None


def _mapping_diagnostics(
    field_name: str,
    value: Mapping[Any, Any],
) -> list[ContractDiagnostic]:
    if not value:
        return [_diagnostic(field_name, "empty", "must contain at least one file")]

    diagnostics: list[ContractDiagnostic] = []
    total_size = 0
    for path_value, source in value.items():
        if not isinstance(path_value, str) or not _safe_relative_path(path_value):
            diagnostics.append(
                _diagnostic(
                    field_name,
                    "unsafe_path",
                    f"contains unsafe or non-relative file path {path_value!r}",
                )
            )
            continue
        if path_value.casefold() in _PLACEHOLDER_KEYS:
            diagnostics.append(
                _diagnostic(
                    field_name,
                    "placeholder_object",
                    f"contains metadata key {path_value!r} instead of a file path",
                )
            )
        if not isinstance(source, str) or (
            not source.strip() and not _is_package_marker(path_value)
        ):
            diagnostics.append(
                _diagnostic(
                    field_name,
                    "empty_source",
                    f"file {path_value!r} must contain non-blank source text",
                )
            )
        elif len(source) <= _PLACEHOLDER_SCAN_MAX_CHARS and _PLACEHOLDER_TEXT_RE.search(
            source
        ):
            diagnostics.append(
                _diagnostic(
                    field_name,
                    "placeholder",
                    f"file {path_value!r} contains placeholder or refusal prose",
                )
            )
        else:
            syntax_error = check_source_syntax(path_value, source)
            if syntax_error is not None:
                diagnostics.append(
                    _diagnostic(
                        field_name,
                        "invalid_syntax",
                        f"file does not parse: {syntax_error}",
                    )
                )
        if isinstance(path_value, str):
            total_size += len(path_value)
        if isinstance(source, str):
            total_size += len(source)
    if total_size > _MAX_ARTIFACT_LENGTH:
        diagnostics.append(
            _diagnostic(
                field_name,
                "too_large",
                f"total file-map content exceeds {_MAX_ARTIFACT_LENGTH} characters",
            )
        )
    return diagnostics


def _parse_complete_file_payload(text: str) -> dict[str, str] | None:
    """Parse FILE blocks only when they consume the complete payload.

    Uses the canonical FILE/ENDFILE grammar owned by
    ``agentic_v2.llm_output_parsing`` so contract validation can never
    disagree with downstream extraction (single-parser rule).
    """
    matches = list(FILE_BLOCK_RE.finditer(text))
    if not matches:
        return None
    cursor = 0
    files: dict[str, str] = {}
    for match in matches:
        if text[cursor : match.start()].strip():
            return None
        files[match.group(1).strip()] = match.group(2)
        cursor = match.end()
    if text[cursor:].strip():
        return None
    return files


def validate_code_artifact(
    field_name: str,
    value: Any,
) -> list[ContractDiagnostic]:
    """Validate a relative-path file map or complete FILE/ENDFILE payload."""
    if value is None:
        return [_diagnostic(field_name, "missing", "is required but missing")]

    if isinstance(value, Mapping):
        return _mapping_diagnostics(field_name, value)

    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return [_diagnostic(field_name, "empty", "must not be blank")]
        if len(stripped) > _MAX_ARTIFACT_LENGTH:
            return [
                _diagnostic(
                    field_name,
                    "too_large",
                    f"exceeds {_MAX_ARTIFACT_LENGTH} characters",
                )
            ]
        files = _parse_complete_file_payload(stripped)
        if files:
            return _mapping_diagnostics(field_name, files)
        if _PLACEHOLDER_TEXT_RE.search(stripped):
            return [
                _diagnostic(
                    field_name,
                    "placeholder",
                    "contains placeholder, refusal, or reference-only prose",
                )
            ]
        return [
            _diagnostic(
                field_name,
                "invalid_format",
                "must be a file map or complete FILE/ENDFILE payload",
            )
        ]

    return [
        _diagnostic(
            field_name,
            "invalid_type",
            f"must be a file map or FILE/ENDFILE string, got {type(value).__name__}",
        )
    ]


def validate_non_empty(field_name: str, value: Any) -> list[ContractDiagnostic]:
    """Validate that a value of any shape is present and carries content.

    For handoffs that are not code: a design, a review verdict, a package
    manifest. Only structure is checked. ``0`` and ``False`` are real values.
    """
    diagnostics = validate_present(field_name, value, NON_EMPTY)
    if diagnostics or not isinstance(value, (Mapping, list, tuple)):
        return diagnostics
    # A list of nothing but nulls is as empty as no list at all.
    items = value.values() if isinstance(value, Mapping) else value
    if all(item is None for item in items):
        return [_diagnostic(field_name, "empty", "must not be empty", NON_EMPTY)]
    return diagnostics


def validate_present(
    field_name: str, value: Any, kind: str = PRESENT
) -> list[ContractDiagnostic]:
    """Validate that a value was returned, where an empty list is an answer.

    For results that can truthfully have no entries, such as the style
    issues of a clean file. Leaving the value out is still a failure: it
    cannot be told apart from a check that never ran.
    """
    if value is None:
        return [_diagnostic(field_name, "missing", "is required but missing", kind)]
    if isinstance(value, str) and not value.strip():
        return [_diagnostic(field_name, "empty", "must not be blank", kind)]
    if isinstance(value, Mapping) and value.get("placeholder") is True:
        return [
            _diagnostic(
                field_name, "placeholder_object", "is a placeholder, not a result", kind
            )
        ]
    return []


def _label_key(text: str) -> str:
    """Fold case, spaces and hyphens, which models vary in a status word."""
    return re.sub(r"[\s_-]+", "_", text.strip()).casefold()


def _plain_label(field_name: str, value: Any, contract: ArtifactContract) -> Any:
    """Return a label as its plain word, spelled as declared.

    Models wrap the word in a map, such as ``{"status": "APPROVED"}``. Compared
    with ``APPROVED`` that is never equal, so an approved review was escalated.
    A value that holds no single word is returned unchanged, to be rejected.
    """
    if isinstance(value, Mapping):
        names = (field_name, *contract.aliases)
        inner = next((value[name] for name in names if name in value), None)
        if inner is None and len(value) == 1:
            inner = next(iter(value.values()))
        if not isinstance(inner, str):
            return value
        value = inner
    if not isinstance(value, str):
        return value
    word = value.strip().strip("\"'`*").strip()
    spelled = {_label_key(allowed): allowed for allowed in contract.values}
    return spelled.get(_label_key(word), word)


def validate_label(
    field_name: str, value: Any, allowed: tuple[str, ...] = ()
) -> list[ContractDiagnostic]:
    """Validate one plain word or id, from ``allowed`` when that is given.

    For values a ``when``, a loop or a vote compares, where any other shape
    silently counts as "not equal".
    """
    diagnostics = validate_present(field_name, value, LABEL)
    if diagnostics:
        return diagnostics
    if allowed:
        valid = value in allowed if isinstance(value, str) else False
        wanted = f"must be exactly one of {', '.join(allowed)}"
    else:
        valid = isinstance(value, str) and len(value.split()) == 1
        wanted = "must be one plain word or id"
    if valid:
        return []
    return [_diagnostic(field_name, "invalid_label", wanted, LABEL)]


def enforced_contracts(
    contracts: Mapping[str, ArtifactContract],
) -> Mapping[str, ArtifactContract]:
    """Return the contracts to check in the current run.

    ``AGENTIC_NO_LLM=1`` asks for a test of the workflow's wiring, where every
    model step returns the same placeholder text. A report or verdict cannot
    exist there, so only code contracts apply: placeholder text must never pass
    for source code.
    """
    if not is_agentic_no_llm_enabled():
        return contracts
    return {
        name: contract
        for name, contract in contracts.items()
        if contract.kind == CODE_ARTIFACT
    }


def _validate_value(
    field_name: str,
    value: Any,
    contract: ArtifactContract,
) -> list[ContractDiagnostic]:
    if contract.kind == CODE_ARTIFACT:
        return validate_code_artifact(field_name, value)
    if contract.kind == NON_EMPTY:
        return validate_non_empty(field_name, value)
    if contract.kind == PRESENT:
        return validate_present(field_name, value)
    if contract.kind == LABEL:
        return validate_label(field_name, value, contract.values)
    raise AssertionError(f"Unsupported artifact contract kind: {contract.kind}")


def validate_and_normalize_artifacts(
    values: Mapping[str, Any],
    contracts: Mapping[str, ArtifactContract],
) -> dict[str, Any]:
    """Validate artifact values and promote independently valid aliases.

    A valid canonical value always wins.  An alias is considered only
    when the canonical value is missing or invalid, and is never
    promoted unless it independently satisfies the canonical field's
    contract.
    """
    normalized = dict(values)
    all_diagnostics: list[ContractDiagnostic] = []

    for field_name, contract in contracts.items():
        present_candidates = [
            candidate
            for candidate in (field_name, *contract.aliases)
            if candidate in values
        ]
        candidate_diagnostics: list[ContractDiagnostic] = []
        accepted = False
        for candidate in present_candidates:
            value = values[candidate]
            if contract.kind == LABEL:
                value = _plain_label(field_name, value, contract)
            diagnostics = _validate_value(candidate, value, contract)
            if not diagnostics:
                accepted = True
                normalized[field_name] = value
                break
            candidate_diagnostics.extend(diagnostics)

        if accepted:
            continue
        # An empty optional value means the same as an absent one. Optional code
        # is stricter: whatever is there would ship, so it must still be code.
        validate_optional = present_candidates and contract.kind == CODE_ARTIFACT
        if contract.required or validate_optional:
            if candidate_diagnostics:
                all_diagnostics.extend(candidate_diagnostics)
            else:
                all_diagnostics.append(
                    _diagnostic(
                        field_name,
                        "missing",
                        "is required but missing",
                        contract.kind,
                    )
                )

    if all_diagnostics:
        raise ArtifactContractError(all_diagnostics)
    for contract in contracts.values():
        for alias in contract.aliases:
            normalized.pop(alias, None)
    return normalized


def output_key_instructions(
    output_keys: Iterable[str],
    contracts: Mapping[str, ArtifactContract],
) -> str:
    """Tell the model which artifact blocks to write and which it may leave out.

    Demanding a block for an output whose contract is ``required: false``
    makes the model fill it with a note such as "no changes", which the
    contract then rejects together with the rest of the answer.
    """
    keys = list(output_keys)
    optional = [key for key in keys if key in contracts and not contracts[key].required]
    required = [key for key in keys if key not in optional]
    lines: list[str] = []
    if required:
        lines.append(
            "Your response MUST include <<<ARTIFACT key>>> blocks for: "
            + ", ".join(required)
            + "."
        )
    if optional:
        lines.append(
            "Optional blocks: "
            + ", ".join(optional)
            + ". Write one only when it has real content. Otherwise leave the "
            "block out completely: no empty block, and no note such as "
            "'unchanged' or 'no changes'."
        )
    lines.extend(_may_be_empty_note(keys, contracts))
    lines.extend(_label_notes(keys, contracts))
    return "\n".join(lines)


def json_key_instructions(
    output_keys: Iterable[str],
    contracts: Mapping[str, ArtifactContract],
) -> str:
    """Tell the model which JSON keys its answer needs and which may be left out."""
    keys = list(output_keys)
    optional = [key for key in keys if key in contracts and not contracts[key].required]
    lines = [
        f"Return your result as JSON with these keys: {keys}",
        "Use exactly these key names, even where the examples above use others.",
    ]
    if optional:
        lines.append(
            "Leave out a key only when you have nothing for it, and only for: "
            + ", ".join(optional)
            + "."
        )
    lines.extend(_may_be_empty_note(keys, contracts))
    lines.extend(_label_notes(keys, contracts))
    return "\n".join(lines)


def _label_notes(
    keys: Iterable[str], contracts: Mapping[str, ArtifactContract]
) -> list[str]:
    """Name the words each label may be, so it is not wrapped or explained."""
    notes: list[str] = []
    for key in keys:
        contract = contracts.get(key)
        if contract is None or contract.kind != LABEL:
            continue
        words = (
            f"exactly one of these words: {', '.join(contract.values)}"
            if contract.values
            else "one plain word or id"
        )
        notes.append(f"{key} is {words}. No object around it and no explanation.")
    return notes


def _may_be_empty_note(
    keys: Iterable[str], contracts: Mapping[str, ArtifactContract]
) -> list[str]:
    """Say which outputs may be an empty list, so "none found" is not left out."""
    may_be_empty = [
        key
        for key in keys
        if key in contracts
        and contracts[key].kind == PRESENT
        and contracts[key].required
    ]
    if not may_be_empty:
        return []
    return [
        "When you find nothing to report, still return an empty list [] for: "
        + ", ".join(may_be_empty)
        + "."
    ]


def expected_output_keys(
    output_keys: Mapping[str, Any],
    contracts: Mapping[str, ArtifactContract],
) -> list[str]:
    """Return canonical prompt outputs plus parse-only migration aliases."""
    keys = list(output_keys)
    for canonical, contract in contracts.items():
        if canonical not in keys:
            keys.append(canonical)
        for alias in contract.aliases:
            if alias not in keys:
                keys.append(alias)
    return keys
