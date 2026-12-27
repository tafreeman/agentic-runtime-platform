"""The OpenTelemetry GenAI attribute names that our spans use.

They follow semantic-conventions-genai v0.1.0:
https://github.com/open-telemetry/semantic-conventions-genai/tree/v0.1.0

Those conventions have Development status, so a later version can rename an
attribute. Spell the names only here, and update the version with them.

The conventions also define attributes for prompts, messages and tool
arguments. We do not set them, because spans leave the process.
"""

from __future__ import annotations

OPERATION_NAME = "gen_ai.operation.name"
AGENT_NAME = "gen_ai.agent.name"
WORKFLOW_NAME = "gen_ai.workflow.name"
ERROR_TYPE = "error.type"


def agent_attributes(agent_name: str) -> dict[str, str]:
    """Describe a span that covers one agent run."""
    return {OPERATION_NAME: "invoke_agent", AGENT_NAME: agent_name}


def workflow_attributes(workflow_name: str) -> dict[str, str]:
    """Describe a span that covers one workflow run."""
    return {OPERATION_NAME: "invoke_workflow", WORKFLOW_NAME: workflow_name}
