"""Agent factory — creates LangGraph ReAct agents from config.

Each "agent" in YAML (e.g. ``tier2_reviewer``) maps to a configured
``create_react_agent`` instance.  The factory resolves:

- Which ChatModel to use (based on tier)
- Which tools to bind (based on tier + step-level overrides)
- Which system prompt to load (from ``prompts/*.md``)
"""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from typing import Any

from langgraph.prebuilt import create_react_agent

from ..prompts import PROMPTS_DIR
from ..utils.path_safety import ensure_within_base
from .config import ModelParamsConfig
from .models import apply_model_params, get_model_for_tier
from .personas import resolve_persona_prompt
from .tools import get_tools_by_name, get_tools_for_tier

logger = logging.getLogger(__name__)

# Directory containing agent persona prompts (Markdown files)
_PROMPTS_DIR = PROMPTS_DIR

# Agent name pattern: tier{N}_{role}
_AGENT_PATTERN = re.compile(r"tier(\d+)_(.+)")


# ---------------------------------------------------------------------------
# Prompt loading
# ---------------------------------------------------------------------------


def _resolve_prompt_path(candidate: str, base_dir: Path) -> Path:
    """Resolve a relative prompt path strictly inside *base_dir*."""
    if not candidate.strip():
        raise ValueError("Prompt path must not be empty or whitespace-only.")
    if "\0" in candidate:
        raise ValueError("Prompt path must not contain null bytes.")
    candidate_path = Path(candidate)
    if candidate_path.is_absolute():
        raise ValueError(f"Prompt path must be relative: {candidate!r}")
    if ".." in candidate_path.parts:
        raise ValueError(
            f"Prompt path must not contain parent traversal: {candidate!r}"
        )
    resolved: Path = ensure_within_base(base_dir / candidate_path, base_dir)
    if resolved == Path(os.path.realpath(base_dir)):
        raise ValueError(
            f"Prompt path must reference a file inside prompts directory: {candidate!r}"
        )
    return resolved


def _load_system_prompt(
    agent_name: str,
    prompt_file_override: str | None = None,
    persona: str | None = None,
) -> str:
    """Load a Markdown persona prompt for an agent.

    Resolution order:
    1. Explicit ``persona`` id from the YAML step (persona registry).
    2. Explicit ``prompt_file_override`` from YAML step.
    3. ``prompts/{role}.md`` where role is extracted from agent name.
    4. A sensible default prompt.
    """
    # Persona registry wins when the step names one
    if persona:
        persona_prompt = resolve_persona_prompt(persona)
        if persona_prompt:
            return persona_prompt

    # Try override next
    if prompt_file_override is not None:
        p = _resolve_prompt_path(prompt_file_override, _PROMPTS_DIR)
        if p.is_file():
            return p.read_text(encoding="utf-8")

    # Extract role from agent name (e.g. tier2_reviewer → reviewer)
    match = _AGENT_PATTERN.match(agent_name)
    if match:
        role = match.group(2)
        if not role.strip():
            raise ValueError(f"Invalid agent role in {agent_name!r}.")
        p = _resolve_prompt_path(f"{role}.md", _PROMPTS_DIR)
        if p.is_file():
            return p.read_text(encoding="utf-8")

    # Fallback
    return (
        f"You are an AI assistant acting as '{agent_name}'.  "
        "Complete the task given to you accurately and concisely."
    )


# ---------------------------------------------------------------------------
# Agent factory
# ---------------------------------------------------------------------------


def parse_agent_tier(agent_name: str) -> int:
    """Extract the numeric tier from an agent name like ``tier2_reviewer``."""
    match = _AGENT_PATTERN.match(agent_name)
    return int(match.group(1)) if match else 2  # default to tier 2


def create_agent(
    agent_name: str,
    *,
    tool_names: list[str] | None = None,
    prompt_file: str | None = None,
    model_override: str | None = None,
    persona: str | None = None,
    model_params: ModelParamsConfig | None = None,
) -> Any:
    """Create a LangGraph ReAct agent for the given agent name.

    Parameters
    ----------
    agent_name:
        Agent identifier from YAML (e.g. ``tier2_reviewer``).
    tool_names:
        Optional list of tool names to restrict to.
        If ``None``, all tools for the agent's tier are used.
    prompt_file:
        Override the system prompt file.
    model_override:
        Override the model name for this agent.
    persona:
        Persona id from the persona registry; wins over ``prompt_file``.
    model_params:
        Per-step sampling overrides (temperature, top_p, max_tokens).

    Returns
    -------
    A compiled LangGraph ``CompiledGraph`` (react agent).
    """
    tier = parse_agent_tier(agent_name)

    # Tier 0 = deterministic, no LLM needed
    if tier == 0:
        return None  # Handled separately by the graph compiler

    # Resolve tools
    if tool_names is not None:
        tools = get_tools_by_name(tool_names)
    else:
        tools = get_tools_for_tier(tier)

    # Resolve model
    temperature = 0.0
    if model_params is not None and model_params.temperature is not None:
        temperature = model_params.temperature
    model = get_model_for_tier(tier, model_override, temperature=temperature)
    if model_params is not None:
        model = apply_model_params(
            model,
            {"top_p": model_params.top_p, "max_tokens": model_params.max_tokens},
        )

    # Resolve system prompt
    system_prompt = _load_system_prompt(agent_name, prompt_file, persona)

    # Build the ReAct agent
    agent = create_react_agent(
        model=model,
        tools=tools,
        prompt=system_prompt,
    )

    return agent
