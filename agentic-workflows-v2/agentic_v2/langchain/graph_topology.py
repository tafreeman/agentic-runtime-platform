"""Edge/loop topology helpers for the LangChain graph.

Split out of ``graph_wiring`` (re-exported there); behaviour unchanged.
"""

from __future__ import annotations

import logging
from typing import Any

try:
    from langgraph.graph import END, START, StateGraph
except ImportError as _lg_err:  # pragma: no cover
    raise ImportError(
        "langchain-core and langgraph are required for the LangChain adapter. "
        "Install them with: pip install langchain-core langgraph"
    ) from _lg_err

from .config import StepConfig, WorkflowConfig
from .expressions import evaluate_condition
from .graph_io import resolve_loop_max
from .state import WorkflowState

# Logger name kept identical to the pre-split module so existing log
# filters and ``caplog`` targets keep matching.
logger = logging.getLogger("agentic_v2.langchain.graph_wiring")


def add_start_edges(graph: StateGraph, root_steps: list[str]) -> None:
    """Wire START to all root steps."""
    for root in root_steps:
        graph.add_edge(START, root)


def validate_dependencies(config: WorkflowConfig, step_names: set[str]) -> None:
    """Validate all depends_on references exist in workflow steps."""
    for step in config.steps:
        for dep in step.depends_on:
            if dep not in step_names:
                raise ValueError(f"Step '{step.name}' depends on unknown step '{dep}'")


LOOP_EXIT_NODE_PREFIX = "__loop_exit__"
"""Reserved name prefix of the synthetic node a loop step routes to on exit."""


def loop_exit_node_name(step_name: str) -> str:
    """Return the synthetic loop-exit node name for loop step *step_name*."""
    return f"{LOOP_EXIT_NODE_PREFIX}{step_name}"


def is_loop_exit_node(node_name: str) -> bool:
    """Whether *node_name* is a synthetic loop-exit node, not a workflow step."""
    return node_name.startswith(LOOP_EXIT_NODE_PREFIX)


def build_loop_exit_map(config: WorkflowConfig) -> dict[str, str]:
    """Map each loop step that has dependents to its synthetic exit node.

    A loop step runs once per iteration, and every run fires its outgoing
    edges, so its dependents cannot wait on it directly. They wait on the
    exit node instead, which the loop router reaches once, when the loop
    finishes (see ``add_loop_edge``).
    """
    has_dependents = {dep for step in config.steps for dep in step.depends_on}
    return {
        step.name: loop_exit_node_name(step.name)
        for step in config.steps
        if step.loop_until and step.name in has_dependents
    }


def _loop_exit_node(_state: WorkflowState) -> dict[str, Any]:
    """Pass-through: completes once per loop so dependents can wait on it."""
    return {}


def add_loop_exit_nodes(graph: StateGraph, loop_exits: dict[str, str]) -> None:
    """Add one pass-through node per entry of ``build_loop_exit_map``."""
    for exit_node in loop_exits.values():
        graph.add_node(exit_node, _loop_exit_node)


def wire_dependency_edges(
    graph: StateGraph,
    config: WorkflowConfig,
    loop_exits: dict[str, str],
) -> None:
    """Make every step wait for all of its dependencies, then run once.

    A step with several dependencies gets one waiting edge
    (``add_edge([dep, ...], step)``): LangGraph runs it once, in the
    superstep after its last dependency finishes. One single-source edge
    per dependency would instead run it once per superstep in which any
    dependency finished — twice or more when dependencies finish at
    different depths — which the native executor's in-degree counting
    never does. Conditional dependencies still fire their edges because
    they self-skip (``wrap_with_skip_check``) rather than not running.
    """
    for step in config.steps:
        sources = list(dict.fromkeys(loop_exits.get(d, d) for d in step.depends_on))
        if len(sources) == 1:
            graph.add_edge(sources[0], step.name)
        elif sources:
            graph.add_edge(sources, step.name)


def add_terminal_edges(graph: StateGraph, config: WorkflowConfig) -> None:
    """Add END edges for terminal (non-loop) steps."""
    has_dependents: set[str] = set()
    for step in config.steps:
        has_dependents.update(step.depends_on)

    step_by_name = {step.name: step for step in config.steps}
    terminal_steps = [
        step.name for step in config.steps if step.name not in has_dependents
    ]
    for step_name in terminal_steps:
        step_cfg = step_by_name[step_name]
        if not step_cfg.loop_until:
            graph.add_edge(step_name, END)


def add_loop_edge(
    graph: StateGraph, step: StepConfig, exit_node: str | None = None
) -> None:
    """Add a self-loop: step re-runs until loop_until is True or loop_max.

    On exit the router goes to *exit_node* (the step's synthetic loop-exit
    node, when it has dependents) or to END.
    """
    loop_expr = step.loop_until
    exit_target = exit_node or END

    def _loop_route(state: WorkflowState) -> str:
        step_data = state.get("steps", {}).get(step.name, {})

        # If the step was self-skipped, don't loop — exit
        if step_data.get("status") == "skipped":
            return exit_target

        # Check iteration count
        iteration = step_data.get("loop_iteration", 0)
        max_iters = resolve_loop_max(step, state)

        if iteration >= max_iters:
            return exit_target

        if evaluate_condition(loop_expr, dict(state)):
            return exit_target  # Condition met, stop looping

        return step.name  # Loop back

    graph.add_conditional_edges(
        step.name,
        _loop_route,
        {step.name: step.name, exit_target: exit_target},
    )


def add_loop_edges(
    graph: StateGraph,
    config: WorkflowConfig,
    loop_exits: dict[str, str] | None = None,
) -> None:
    """Add self-loop wiring for loop-enabled steps."""
    exits = loop_exits or {}
    for step in config.steps:
        if step.loop_until:
            add_loop_edge(graph, step, exits.get(step.name))


def wire_graph_edges(graph: StateGraph, config: WorkflowConfig) -> None:
    """Add every edge, plus any loop-exit nodes, for *config* to *graph*.

    Expects one node per step to be present already (``add_step_nodes``).
    """
    validate_dependencies(config, {s.name for s in config.steps})
    add_start_edges(graph, [s.name for s in config.steps if not s.depends_on])
    loop_exits = build_loop_exit_map(config)
    add_loop_exit_nodes(graph, loop_exits)
    wire_dependency_edges(graph, config, loop_exits)
    add_terminal_edges(graph, config)
    add_loop_edges(graph, config, loop_exits)


def compile_graph(graph: StateGraph, checkpointer: Any = None) -> Any:
    """Compile graph with optional checkpointer.

    Args:
        graph: Fully wired but uncompiled ``StateGraph``.
        checkpointer: Optional LangGraph checkpointer instance.  When
            provided, enables persistence, HITL interrupts, and time-travel
            debugging.  Requires ``langgraph>=1.2``.

    Returns:
        A compiled ``CompiledGraph`` ready to ``.invoke()`` or ``.stream()``.
    """
    if checkpointer is None:
        return graph.compile()
    return graph.compile(checkpointer=checkpointer)
