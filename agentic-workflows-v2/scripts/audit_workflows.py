"""Audit every workflow: which steps can act, and which output keys may be missed.

Prints a Markdown report. For each LLM step it lists:

- the output keys the step declares (aliases for one context variable are
  joined with ``/``);
- the artifact keys the agent's persona prompt shows in its examples, and
  any declared group that none of them match. The engine tells the model the
  required keys take precedence, but a mismatch is where a model is most
  likely to name a block after the example and leave the output empty;
- the approval-gated tools (file writes, shell, HTTP, ...) the step can be
  offered, and whether it can use them in this process.

A gated tool runs only when an ``ApprovalProvider`` is registered. With none,
the engine leaves gated tools out of a step's implicit tool list and denies any
call to one, so no workflow takes a real action.

Usage::

    cd agentic-workflows-v2
    python scripts/audit_workflows.py [--include-experimental]
"""

from __future__ import annotations

import argparse
import logging
import re
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

_ARTIFACT = re.compile(r"<<<ARTIFACT\s+([A-Za-z0-9_]+)\s*>>>")


@dataclass
class StepAudit:
    name: str
    tier: str
    agent: str
    declared: list[str] = field(default_factory=list)
    persona_keys: list[str] = field(default_factory=list)
    mismatched: list[str] = field(default_factory=list)
    gated_tools: list[str] = field(default_factory=list)
    explicit_tools: bool = False


@dataclass
class WorkflowAudit:
    name: str
    steps: list[StepAudit] = field(default_factory=list)
    error: str | None = None

    @property
    def gated_tools(self) -> list[str]:
        return sorted({t for s in self.steps for t in s.gated_tools})

    @property
    def mismatches(self) -> int:
        return sum(1 for s in self.steps if s.mismatched)


def _gated_tools_for(step: Any) -> tuple[list[str], bool]:
    """Return the gated tools ``step`` can be offered, and if its list is explicit.

    Computed from the registry rather than from ``build_tool_contracts``, which
    already hides gated tools when no approver is registered.
    """
    from agentic_v2.governance.approval import tool_requires_approval
    from agentic_v2.tools import get_registry

    tools = {tool.name: tool for tool in get_registry().list_tools()}
    requested = step.metadata.get("tools")
    tier = step.tier.value
    if requested is None:
        candidates = [t for t in tools.values() if t.tier <= tier]
    else:
        candidates = [
            tools[n] for n in requested if n in tools and tools[n].tier <= tier
        ]
    gated = sorted(t.name for t in candidates if tool_requires_approval(t, t.name))
    return gated, requested is not None


def audit_step(name: str, step: Any) -> StepAudit:
    """Audit one step of a loaded workflow."""
    from agentic_v2.engine.prompt_assembly import load_agent_system_prompt
    from agentic_v2.models.router import ModelTier

    agent = str(step.metadata.get("agent") or name)
    audit = StepAudit(name=name, tier=step.tier.name, agent=agent)
    if step.tier == ModelTier.TIER_0:
        return audit
    groups: dict[str, list[str]] = defaultdict(list)
    for key, variable in step.output_mapping.items():
        groups[variable].append(key)
    audit.declared = ["/".join(keys) for keys in groups.values()]
    persona = load_agent_system_prompt(agent, step.metadata.get("prompt_file")) or ""
    persona_keys = set(_ARTIFACT.findall(persona))
    audit.persona_keys = sorted(persona_keys)
    if persona_keys:
        audit.mismatched = [
            "/".join(keys) for keys in groups.values() if not persona_keys & set(keys)
        ]
    audit.gated_tools, audit.explicit_tools = _gated_tools_for(step)
    return audit


def audit_all(include_experimental: bool) -> list[WorkflowAudit]:
    """Audit every workflow the loader can find."""
    from agentic_v2.workflows.loader import WorkflowLoader

    loader = WorkflowLoader()
    audits: list[WorkflowAudit] = []
    for name in loader.list_workflows(include_experimental=include_experimental):
        audit = WorkflowAudit(name=name)
        try:
            definition = loader.load(name)
        except Exception as err:  # report a broken workflow, keep auditing
            audit.error = str(err)
        else:
            audit.steps = [audit_step(n, s) for n, s in definition.dag.steps.items()]
        audits.append(audit)
    return audits


def render(audits: list[WorkflowAudit], approver: bool) -> str:
    """Render ``audits`` as a Markdown report."""
    acts = "yes" if approver else "no (no ApprovalProvider registered)"
    lines = [
        "# Workflow audit",
        "",
        f"Gated tools usable in this process: {acts}.",
        "",
        "| Workflow | LLM steps | Can be offered gated tools | Key mismatches |",
        "| --- | ---: | --- | ---: |",
    ]
    for audit in audits:
        if audit.error:
            lines.append(f"| `{audit.name}` | - | load error | - |")
            continue
        llm = sum(1 for s in audit.steps if s.tier != "TIER_0")
        gated = ", ".join(audit.gated_tools) or "none"
        lines.append(f"| `{audit.name}` | {llm} | {gated} | {audit.mismatches} |")
    for audit in audits:
        lines += ["", f"## {audit.name}", ""]
        if audit.error:
            lines.append(f"Load error: {audit.error}")
            continue
        for step in audit.steps:
            if step.tier == "TIER_0":
                lines.append(f"- `{step.name}`: deterministic (tier 0)")
                continue
            parts = [f"- `{step.name}` ({step.tier}, `{step.agent}`)"]
            parts.append("declares " + ", ".join(f"`{d}`" for d in step.declared))
            if step.mismatched:
                parts.append(
                    "persona shows "
                    + ", ".join(f"`{k}`" for k in step.persona_keys)
                    + "; no match for "
                    + ", ".join(f"`{m}`" for m in step.mismatched)
                )
            if step.gated_tools:
                how = "explicit list" if step.explicit_tools else "implicit list"
                parts.append(f"gated tools ({how}): {', '.join(step.gated_tools)}")
            lines.append("; ".join(parts))
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--include-experimental",
        action="store_true",
        help="also audit workflows marked experimental",
    )
    args = parser.parse_args(argv)
    logging.disable(logging.WARNING)
    from agentic_v2.governance.approval import get_approval_provider

    audits = audit_all(args.include_experimental)
    sys.stdout.write(render(audits, get_approval_provider() is not None))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
