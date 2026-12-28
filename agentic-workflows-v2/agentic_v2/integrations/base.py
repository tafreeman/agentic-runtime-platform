"""Base adapter interfaces for framework-neutral integration."""

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any


@dataclass
class CanonicalEvent:
    """Unified event model for workflow execution tracing.

    All framework adapters emit events in this canonical format to
    enable consistent observability and debugging across LangChain,
    Microsoft Agent Framework, and other integrations.
    """

    type: str  # e.g., "workflow_start", "step_start", "step_complete", "workflow_end"
    timestamp: datetime
    step_name: str | None = None
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Convert event to dictionary for JSON serialization."""
        return {
            "type": self.type,
            "timestamp": self.timestamp.isoformat(),
            "step_name": self.step_name,
            "data": self.data,
        }

    def to_json(self) -> str:
        """Convert event to JSON string."""
        return json.dumps(self.to_dict(), default=str)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CanonicalEvent":
        """Create event from dictionary."""
        return cls(
            type=data["type"],
            timestamp=datetime.fromisoformat(data["timestamp"]),
            step_name=data.get("step_name"),
            data=data.get("data", {}),
        )


class TraceAdapter(ABC):
    """Abstract base class for execution tracing adapters.

    TraceAdapter implementations receive CanonicalEvent instances during
    workflow execution and can emit them to various backends (console,
    file, OpenTelemetry, etc.).
    """

    @abstractmethod
    def emit(self, event: CanonicalEvent) -> None:
        """Emit a canonical event to the tracing backend.

        Args:
            event: The event to emit
        """
        pass

    def emit_workflow_start(
        self, workflow_name: str, run_id: str, inputs: dict[str, Any]
    ) -> None:
        """Helper to emit a workflow start event."""
        self.emit(
            CanonicalEvent(
                type="workflow_start",
                timestamp=datetime.now(UTC),
                data={
                    "workflow_name": workflow_name,
                    "run_id": run_id,
                    "inputs": inputs,
                },
            )
        )

    def emit_workflow_end(
        self, workflow_name: str, run_id: str, status: str, outputs: dict[str, Any]
    ) -> None:
        """Helper to emit a workflow end event."""
        self.emit(
            CanonicalEvent(
                type="workflow_end",
                timestamp=datetime.now(UTC),
                data={
                    "workflow_name": workflow_name,
                    "run_id": run_id,
                    "status": status,
                    "outputs": outputs,
                },
            )
        )

    def emit_step_start(
        self, step_name: str, run_id: str, inputs: dict[str, Any]
    ) -> None:
        """Helper to emit a step start event."""
        self.emit(
            CanonicalEvent(
                type="step_start",
                timestamp=datetime.now(UTC),
                step_name=step_name,
                data={"run_id": run_id, "inputs": inputs},
            )
        )

    def emit_step_complete(
        self, step_name: str, run_id: str, status: str, outputs: dict[str, Any]
    ) -> None:
        """Helper to emit a step complete event."""
        self.emit(
            CanonicalEvent(
                type="step_complete",
                timestamp=datetime.now(UTC),
                step_name=step_name,
                data={"run_id": run_id, "status": status, "outputs": outputs},
            )
        )
