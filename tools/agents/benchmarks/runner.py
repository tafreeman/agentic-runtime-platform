#!/usr/bin/env python3
"""
Benchmark Runner - Interactive CLI
==================================

Interactive command-line interface for running multi-agent benchmarks.
Supports dataset, model, and workflow selection.

Usage:
    # Interactive mode
    python -m tools.agents.benchmarks.runner

    # Direct mode with arguments
    python -m tools.agents.benchmarks.runner --benchmark humaneval --model ollama:qwen2.5-coder --limit 5

    # Use preset configuration
    python -m tools.agents.benchmarks.runner --preset quick-test --model ollama:qwen2.5-coder

CLI subcommand handlers (cmd_* functions) live in :mod:`runner_commands`;
:func:`run_benchmark` and its helpers live in :mod:`runner_core` and are
re-exported here.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

# Add parent directory to path for imports
if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).parents[3]))

from tools.agents.benchmarks.evaluation_pipeline import (
    evaluate_task_output_llm,
)
from tools.agents.benchmarks.loader import load_benchmark
from tools.agents.benchmarks.registry import (
    PRESET_CONFIGS,
    BenchmarkConfig,
    BenchmarkRegistry,
)

# ---------------------------------------------------------------------------
# Re-exports for backward compatibility
# ---------------------------------------------------------------------------
from tools.agents.benchmarks.runner_commands import (
    cmd_clear_cache,
    cmd_discover_models,
    cmd_info,
    cmd_list_benchmarks,
    cmd_list_models,
    cmd_list_presets,
    cmd_run,
)
from tools.agents.benchmarks.runner_core import run_benchmark
from tools.agents.benchmarks.runner_ui import (
    interactive_mode,
    print_header,
    prompt_input,
    prompt_yes_no,
)
from tools.agents.benchmarks.workflow_pipeline import (
    extract_workflow_data,
    save_workflow_phases_md,
)

__all__ = [
    "BenchmarkConfig",
    "PRESET_CONFIGS",
    "cmd_clear_cache",
    "cmd_discover_models",
    "cmd_info",
    "cmd_list_benchmarks",
    "cmd_list_models",
    "cmd_list_presets",
    "cmd_run",
    "evaluate_task_output_llm",
    "extract_workflow_data",
    "interactive_mode",
    "load_benchmark",
    "main",
    "print_header",
    "prompt_input",
    "prompt_yes_no",
    "run_benchmark",
    "save_workflow_phases_md",
]

# =============================================================================
# MAIN
# =============================================================================


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Multi-Agent Benchmark Runner",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  Interactive mode:
    python -m tools.agents.benchmarks.runner

  Run HumanEval with a local model:
    python -m tools.agents.benchmarks.runner --benchmark humaneval --model ollama:qwen2.5-coder --limit 5

  Use a preset:
    python -m tools.agents.benchmarks.runner --preset quick-test --model ollama:qwen2.5-coder

  List available benchmarks:
    python -m tools.agents.benchmarks.runner --list
        """,
    )

    # Mode selection
    parser.add_argument(
        "--interactive",
        "-i",
        action="store_true",
        help="Interactive configuration mode",
    )
    parser.add_argument(
        "--list",
        "-l",
        action="store_true",
        help="List available benchmarks",
    )
    parser.add_argument(
        "--presets",
        action="store_true",
        help="List preset configurations",
    )
    parser.add_argument(
        "--info",
        metavar="BENCHMARK",
        help="Show detailed info about a benchmark",
    )
    parser.add_argument(
        "--clear-cache",
        action="store_true",
        help="Clear benchmark data cache",
    )
    parser.add_argument(
        "--list-models",
        action="store_true",
        help="List all available models from discovery",
    )
    parser.add_argument(
        "--discover",
        action="store_true",
        help="Run model discovery and update discovery_results.json",
    )

    # Run configuration
    parser.add_argument(
        "--benchmark",
        "-b",
        type=str,
        default="custom-local",
        help="Benchmark ID to run",
    )
    parser.add_argument(
        "--model",
        "-m",
        type=str,
        default="",
        help="Model to use, for example ollama:qwen2.5-coder (required to run)",
    )
    parser.add_argument(
        "--workflow",
        "-w",
        type=str,
        default="multi-agent",
        choices=["multi-agent", "single-agent", "chain-of-thought", "react"],
        help="Agent workflow",
    )
    parser.add_argument(
        "--limit",
        "-n",
        type=int,
        help="Max tasks to run",
    )
    parser.add_argument(
        "--preset",
        "-p",
        type=str,
        help="Use a preset configuration",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=300,
        help="Timeout per task (seconds)",
    )
    parser.add_argument(
        "--verbose",
        "-v",
        action="store_true",
        help="Verbose output",
    )
    parser.add_argument(
        "--output",
        "-o",
        type=str,
        help="Output file for results (JSON)",
    )

    args = parser.parse_args()

    try:
        # Handle info commands (each returns True if it handled the request)
        if _handle_info_command(args):
            return

        # Handle preset
        if args.preset:
            _handle_preset_run(args)
            return

        # Interactive mode (default if no benchmark specified via CLI)
        if args.interactive or (len(sys.argv) == 1):
            _handle_interactive_run()
            return

        # Direct run mode
        cmd_run(args)

    except KeyboardInterrupt:
        print("\n\nCancelled by user.")
        sys.exit(1)


def _handle_info_command(args: argparse.Namespace) -> bool:
    """Dispatch read-only info subcommands; return True if one was handled."""
    if args.list:
        cmd_list_benchmarks(args)
        return True

    if args.presets:
        cmd_list_presets(args)
        return True

    if args.info:
        args.benchmark = args.info
        cmd_info(args)
        return True

    if args.clear_cache:
        cmd_clear_cache(args)
        return True

    if args.list_models:
        cmd_list_models(args)
        return True

    if args.discover:
        cmd_discover_models(args)
        return True

    return False


def _apply_preset_overrides(
    preset: BenchmarkConfig, args: argparse.Namespace
) -> BenchmarkConfig:
    """Apply CLI overrides onto a preset config in place and return it."""
    config = preset
    if args.benchmark != "custom-local":
        config.benchmark_id = args.benchmark
    if args.model:
        config.model = args.model
    if args.limit:
        config.limit = args.limit
    config.verbose = args.verbose or config.verbose
    return config


def _handle_preset_run(args: argparse.Namespace) -> None:
    """Resolve a preset, apply overrides, run it, and optionally save results."""
    preset = PRESET_CONFIGS.get(args.preset)
    if not preset:
        print(f"Unknown preset: {args.preset}")
        print(f"Available: {list(PRESET_CONFIGS.keys())}")
        return

    config = _apply_preset_overrides(preset, args)
    errors = BenchmarkRegistry.validate_config(config)
    if errors:
        print("Configuration errors:")
        for err in errors:
            print(f"  - {err}")
        return

    results = run_benchmark(config)

    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            json.dump(results, f, indent=2)


def _handle_interactive_run() -> None:
    """Run the interactive configuration flow, then optionally save results."""
    config = interactive_mode()
    if not config:
        return

    results = run_benchmark(config)

    # Optionally save
    if prompt_yes_no("\nSave results to file?", False):
        output_path = prompt_input("Output file", "benchmark_results.json")
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(results, f, indent=2)
        print(f"Saved to: {output_path}")


if __name__ == "__main__":
    main()
