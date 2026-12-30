"""Curated starter workflow templates for guided UI workflow creation.

Each template defines a valid workflow document matching
``docs/WORKFLOW_AUTHORING.md`` and passes :func:`validate_workflow_document`.
"""

from __future__ import annotations

import copy
from typing import Any, Literal

from ..langchain.config import render_workflow_document

TemplateCategory = Literal["No-LLM", "Code", "Review", "Blank"]

_RAW_TEMPLATES: tuple[dict[str, Any], ...] = (
    {
        "id": "deterministic-starter",
        "name": "Deterministic Starter",
        "category": "No-LLM",
        "description": "Process text and count characters with zero LLM calls.",
        "requires_llm": False,
        "document": {
            "name": "deterministic_starter",
            "description": "Process text and count characters with zero LLM calls.",
            "version": "1.0",
            "inputs": {
                "input_text": {
                    "type": "string",
                    "description": "Text to process deterministically",
                    "required": True,
                }
            },
            "steps": [
                {
                    "name": "step1",
                    "agent": "tier0_process",
                    "description": "Process input text without an LLM",
                    "inputs": {"text": "${inputs.input_text}"},
                    "outputs": {"result": "processed_text"},
                },
                {
                    "name": "step2",
                    "agent": "tier0_counter",
                    "description": "Count characters in the processed text",
                    "depends_on": ["step1"],
                    "inputs": {"text": "${steps.step1.outputs.result}"},
                    "outputs": {"count": "count_value"},
                },
            ],
            "outputs": {
                "processed_text": {"from": "${steps.step1.outputs.result}"},
                "character_count": {"from": "${steps.step2.outputs.count}"},
            },
        },
    },
    {
        "id": "tiered-code-review",
        "name": "Tiered Code Review",
        "category": "Review",
        "description": "Parse code, review findings, and score against a rubric.",
        "requires_llm": True,
        "document": {
            "name": "tiered_code_review",
            "description": "Parse code, review findings, and score against a rubric.",
            "version": "1.0",
            "inputs": {
                "code_file": {
                    "type": "string",
                    "description": "Path to the code file to review",
                    "required": True,
                },
                "review_depth": {
                    "type": "string",
                    "enum": ["quick", "standard", "deep"],
                    "default": "standard",
                },
            },
            "steps": [
                {
                    "name": "parse_code",
                    "agent": "tier0_parser",
                    "description": "Parse source file structure and metrics",
                    "inputs": {"file_path": "${inputs.code_file}"},
                    "outputs": {
                        "parsed_ast": "parsed_ast",
                        "source": "source_code",
                    },
                },
                {
                    "name": "style_check",
                    "agent": "tier1_linter",
                    "description": "Check code style and formatting conventions",
                    "depends_on": ["parse_code"],
                    "tools": [],
                    "inputs": {
                        "ast": "${steps.parse_code.outputs.parsed_ast}",
                        "code": "${steps.parse_code.outputs.source}",
                    },
                    "outputs": {"issues": "style_issues"},
                },
                {
                    "name": "review_findings",
                    "agent": "tier2_reviewer",
                    "description": "Review correctness, maintainability, and edge cases",
                    "depends_on": ["parse_code", "style_check"],
                    "tools": [],
                    "inputs": {
                        "code": "${steps.parse_code.outputs.source}",
                        "style_issues": "${steps.style_check.outputs.issues}",
                        "depth": "${inputs.review_depth}",
                    },
                    "outputs": {"review": "review_report"},
                },
                {
                    "name": "summarize_review",
                    "agent": "tier1_summarizer",
                    "description": "Produce an actionable summary and rubric score",
                    "depends_on": ["review_findings"],
                    "tools": [],
                    "inputs": {
                        "review": "${steps.review_findings.outputs.review}",
                    },
                    "outputs": {"summary": "review_summary"},
                },
            ],
            "outputs": {
                "review": {"from": "${steps.review_findings.outputs.review}"},
                "summary": {"from": "${steps.summarize_review.outputs.summary}"},
            },
        },
    },
    {
        "id": "bug-resolution",
        "name": "Bug Resolution",
        "category": "Code",
        "description": "Reproduce, diagnose, patch, and verify bug fixes.",
        "requires_llm": True,
        "document": {
            "name": "bug_resolution_starter",
            "description": "Reproduce, diagnose, patch, and verify bug fixes.",
            "version": "1.0",
            "inputs": {
                "bug_report": {
                    "type": "string",
                    "description": "Bug description, error message, or repro steps",
                    "required": True,
                },
                "code_file": {
                    "type": "string",
                    "description": "Path to the affected source file",
                    "required": True,
                },
            },
            "steps": [
                {
                    "name": "triage",
                    "agent": "tier0_parser",
                    "description": "Parse affected source file structure",
                    "inputs": {"file_path": "${inputs.code_file}"},
                    "outputs": {
                        "parsed_ast": "affected_components",
                        "source": "source_code",
                    },
                },
                {
                    "name": "reproduce",
                    "agent": "tier1_analyzer",
                    "description": "Outline minimal reproduction steps from the report",
                    "depends_on": ["triage"],
                    "tools": [],
                    "inputs": {
                        "bug_report": "${inputs.bug_report}",
                        "code": "${steps.triage.outputs.source}",
                    },
                    "outputs": {"repro_steps": "repro_steps"},
                },
                {
                    "name": "diagnose",
                    "agent": "tier2_reviewer",
                    "description": "Identify root cause from symptoms and code",
                    "depends_on": ["reproduce"],
                    "tools": [],
                    "inputs": {
                        "repro_steps": "${steps.reproduce.outputs.repro_steps}",
                        "code": "${steps.triage.outputs.source}",
                    },
                    "outputs": {"root_cause": "root_cause_report"},
                },
                {
                    "name": "patch_fix",
                    "agent": "tier2_coder",
                    "description": "Generate a focused patch addressing the root cause",
                    "depends_on": ["diagnose"],
                    "tools": [],
                    "inputs": {
                        "root_cause": "${steps.diagnose.outputs.root_cause}",
                        "code": "${steps.triage.outputs.source}",
                    },
                    "outputs": {"fix": "patch_diff"},
                },
                {
                    "name": "verify_fix",
                    "agent": "tier1_tester",
                    "description": "Draft verification checks and regression tests",
                    "depends_on": ["patch_fix"],
                    "tools": [],
                    "inputs": {
                        "root_cause": "${steps.diagnose.outputs.root_cause}",
                        "fix": "${steps.patch_fix.outputs.fix}",
                    },
                    "outputs": {"verification": "verification_report"},
                },
            ],
            "outputs": {
                "root_cause": {"from": "${steps.diagnose.outputs.root_cause}"},
                "fix": {"from": "${steps.patch_fix.outputs.fix}"},
                "verification": {"from": "${steps.verify_fix.outputs.verification}"},
            },
        },
    },
    {
        "id": "blank-skeleton",
        "name": "Blank Skeleton",
        "category": "Blank",
        "description": "Minimal single-step YAML starter ready to customize.",
        "requires_llm": False,
        "document": {
            "name": "blank_workflow",
            "description": "Minimal single-step YAML starter ready to customize.",
            "version": "1.0",
            "inputs": {
                "input_text": {
                    "type": "string",
                    "description": "Input text for the workflow",
                    "required": True,
                }
            },
            "steps": [
                {
                    "name": "step1",
                    "agent": "tier0_process",
                    "description": "Initial step ready to customize",
                    "inputs": {"text": "${inputs.input_text}"},
                    "outputs": {"result": "step_output"},
                }
            ],
            "outputs": {
                "result": {"from": "${steps.step1.outputs.result}"},
            },
        },
    },
)


def list_workflow_templates() -> list[dict[str, Any]]:
    """Return deep copies of the curated starter workflow templates."""
    templates: list[dict[str, Any]] = []
    for raw in _RAW_TEMPLATES:
        document = copy.deepcopy(raw["document"])
        steps = document.get("steps", [])
        templates.append(
            {
                "id": raw["id"],
                "name": raw["name"],
                "category": raw["category"],
                "description": raw["description"],
                "step_count": len(steps),
                "requires_llm": bool(raw["requires_llm"]),
                "document": document,
                "yaml_text": render_workflow_document(document),
            }
        )
    return templates
