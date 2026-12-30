import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { ExecutionEvent } from "../api/types";
import StepLogPanel from "../components/live/StepLogPanel";

const events = [
  { type: "connection_established" },
  { type: "workflow_start", workflow_name: "review_flow" },
  { type: "step_start", step: "review" },
  { type: "step_end", step: "review", status: "success", duration_ms: 1500 },
  { type: "step_error", step: "fix", duration_ms: 40 },
  { type: "evaluation_complete", passed: false, weighted_score: 61.25, grade: "D" },
  { type: "workflow_end", status: "failed" },
  { type: "error", error: "socket closed" },
  { type: "keepalive" },
] as unknown as ExecutionEvent[];

describe("StepLogPanel", () => {
  it("shows a waiting note with no displayable events", () => {
    render(<StepLogPanel events={[{ type: "keepalive" } as unknown as ExecutionEvent]} />);
    expect(screen.getByText(/waiting for events/i)).toBeInTheDocument();
    expect(screen.getByText("0 events")).toBeInTheDocument();
  });

  it("renders one status-colored line per event, skipping keepalives", () => {
    render(<StepLogPanel events={events} />);

    expect(screen.getByText("7 events")).toBeInTheDocument();
    expect(screen.getByText('Workflow "review_flow" started')).toHaveClass("text-el-info");
    expect(screen.getByText('Step "review" success (1.5s)')).toHaveClass("text-el-success");
    expect(screen.getByText('Step "fix" failed (40ms)')).toHaveClass("text-el-danger");
    expect(screen.getByText("Evaluation complete: 61.3 (D)")).toHaveClass("text-el-warning");
    expect(screen.getByText("Workflow failed")).toHaveClass("text-el-danger");
    expect(screen.getByText("Error: socket closed")).toHaveClass("text-el-danger");
  });

  it("skips token deltas and never dumps raw JSON for other events", () => {
    render(
      <StepLogPanel
        events={
          [
            { type: "token_delta", step: "review", delta: "chunk" },
            { type: "approval_required", tool_name: "shell", agent_or_step: "fix" },
            { type: "approval_decision", tool_name: "shell", decision: "approved" },
            { type: "future_event" },
          ] as unknown as ExecutionEvent[]
        }
      />,
    );

    expect(screen.getByText("3 events")).toBeInTheDocument();
    expect(screen.queryByText(/chunk/)).not.toBeInTheDocument();
    expect(screen.getByText("Approval required: shell (fix)")).toHaveClass("text-el-warning");
    expect(screen.getByText("Approval approved: shell")).toBeInTheDocument();
    expect(screen.getByText("Event: future_event")).toBeInTheDocument();
    expect(screen.queryByText(/\{"type"/)).not.toBeInTheDocument();
  });

  it("collapses and expands the log from its labelled toggle", () => {
    render(<StepLogPanel events={events} />);

    const toggle = screen.getByRole("button", { name: /event log/i });
    const log = screen.getByRole("log", { name: "Event log" });
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(toggle).toHaveAttribute("aria-controls", log.id);

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(toggle).not.toHaveAttribute("aria-controls");
    expect(screen.queryByRole("log", { name: "Event log" })).not.toBeInTheDocument();
  });

  it("displays trimmed inline event.error text on failed step events and makes it searchable", () => {
    const stepErrorEvents = [
      {
        type: "step_end",
        step: "lint",
        status: "failed",
        duration_ms: 120,
        error: "  eslint exited with code 1  ",
      },
      {
        type: "step_complete",
        step: "build",
        status: "failed",
        duration_ms: 1500,
        error: "TypeScript compile error",
      },
      {
        type: "step_error",
        step: "fix",
        duration_ms: 40,
        error: "Tool timeout after 30s",
      },
      {
        type: "step_end",
        step: "plan",
        status: "success",
        duration_ms: 50,
        error: "ignored on success",
      },
    ] as unknown as ExecutionEvent[];

    render(<StepLogPanel events={stepErrorEvents} />);

    expect(
      screen.getByText('Step "lint" failed (120ms): eslint exited with code 1'),
    ).toHaveClass("text-el-danger");
    expect(
      screen.getByText('Step "build" failed (1.5s): TypeScript compile error'),
    ).toHaveClass("text-el-danger");
    expect(
      screen.getByText('Step "fix" failed (40ms): Tool timeout after 30s'),
    ).toHaveClass("text-el-danger");
    expect(screen.getByText('Step "plan" success (50ms)')).toHaveClass("text-el-success");

    const searchInput = screen.getByRole("textbox", { name: "Filter events" });
    fireEvent.change(searchInput, { target: { value: "TIMEOUT AFTER 30S" } });

    expect(screen.getByText('Step "fix" failed (40ms): Tool timeout after 30s')).toBeInTheDocument();
    expect(screen.queryByText(/eslint exited/)).not.toBeInTheDocument();
    expect(screen.getAllByText("1 of 4 events").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByRole("status")).toHaveTextContent("1 of 4 events");

    const clearSearch = screen.getByRole("button", { name: "Clear search" });
    fireEvent.click(clearSearch);
    expect(searchInput).toHaveValue("");
    expect(screen.getByText("4 events")).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("");
  });

  it("filters events by severity level and shows per-level counts", () => {
    const mixedEvents = [
      ...events,
      { type: "evaluation_start" },
      { type: "evaluation_complete", passed: true, weighted_score: 92.0, grade: "A" },
      { type: "approval_required", tool_name: "shell", agent_or_step: "fix" },
      { type: "approval_decision", tool_name: "shell", decision: "approved", agent_or_step: "fix" },
      { type: "workflow_end", status: "success" },
    ] as unknown as ExecutionEvent[];

    render(<StepLogPanel events={mixedEvents} />);

    // Errors: step_error, workflow_end(failed), error => 3
    // Warnings: evaluation_complete(failed), evaluation_start, approval_required => 3
    // Info: workflow_start, step_start, step_end(success), evaluation_complete(passed), approval_decision, workflow_end(success) => 6
    const allBtn = screen.getByRole("button", { name: "All" });
    const errorsBtn = screen.getByRole("button", { name: "Errors 3" });
    const warningsBtn = screen.getByRole("button", { name: "Warnings 3" });
    const infoBtn = screen.getByRole("button", { name: "Info 6" });

    expect(allBtn).toHaveAttribute("aria-pressed", "true");
    expect(errorsBtn).toHaveAttribute("aria-pressed", "false");

    fireEvent.click(errorsBtn);
    expect(errorsBtn).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("status")).toHaveTextContent("3 of 12 events");
    expect(screen.getByText('Step "fix" failed (40ms)')).toBeInTheDocument();
    expect(screen.getByText("Workflow failed")).toBeInTheDocument();
    expect(screen.getByText("Error: socket closed")).toBeInTheDocument();
    expect(screen.queryByText('Workflow "review_flow" started')).not.toBeInTheDocument();

    fireEvent.click(warningsBtn);
    expect(warningsBtn).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("status")).toHaveTextContent("3 of 12 events");
    expect(screen.getByText("Evaluation started")).toBeInTheDocument();
    expect(screen.getByText("Evaluation complete: 61.3 (D)")).toBeInTheDocument();
    expect(screen.getByText("Approval required: shell (fix)")).toBeInTheDocument();
    expect(screen.queryByText("Error: socket closed")).not.toBeInTheDocument();

    fireEvent.click(infoBtn);
    expect(infoBtn).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("status")).toHaveTextContent("6 of 12 events");
    expect(screen.getByText('Workflow "review_flow" started')).toBeInTheDocument();
    expect(screen.getByText("Evaluation complete: 92.0 (A)")).toBeInTheDocument();
    expect(screen.getByText("Workflow success")).toBeInTheDocument();
    expect(screen.queryByText("Evaluation started")).not.toBeInTheDocument();

    fireEvent.click(allBtn);
    expect(allBtn).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByText("12 events")).toBeInTheDocument();
  });

  it("toggles step scoping for step and approval events and resets when selectedStep becomes null", () => {
    const stepScopedEvents = [
      { type: "workflow_start", workflow_name: "review_flow" },
      { type: "step_start", step: "review" },
      { type: "step_end", step: "review", status: "success", duration_ms: 1500 },
      { type: "step_error", step: "fix", duration_ms: 40, error: "timeout" },
      { type: "approval_required", tool_name: "shell", agent_or_step: "fix" },
      { type: "approval_decision", tool_name: "shell", decision: "approved", agent_or_step: "fix" },
    ] as unknown as ExecutionEvent[];

    const { rerender } = render(
      <StepLogPanel events={stepScopedEvents} selectedStep={null} />,
    );
    expect(screen.queryByRole("button", { name: /^Step:/ })).not.toBeInTheDocument();

    rerender(<StepLogPanel events={stepScopedEvents} selectedStep="fix" />);
    const stepChip = screen.getByRole("button", { name: "Step: fix" });
    expect(stepChip).toHaveAttribute("aria-pressed", "false");
    // Off by default: all 6 events remain visible.
    expect(screen.getByText("6 events")).toBeInTheDocument();

    fireEvent.click(stepChip);
    expect(stepChip).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("status")).toHaveTextContent("3 of 6 events");
    expect(screen.getByText('Step "fix" failed (40ms): timeout')).toBeInTheDocument();
    expect(screen.getByText("Approval required: shell (fix)")).toBeInTheDocument();
    expect(screen.getByText("Approval approved: shell")).toBeInTheDocument();
    expect(screen.queryByText('Step "review" started')).not.toBeInTheDocument();

    // Advancing selectedStep while enabled updates the active scope target.
    rerender(<StepLogPanel events={stepScopedEvents} selectedStep="review" />);
    expect(screen.getByRole("button", { name: "Step: review" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(screen.getByRole("status")).toHaveTextContent("2 of 6 events");
    expect(screen.getByText('Step "review" started')).toBeInTheDocument();
    expect(screen.queryByText('Step "fix" failed (40ms): timeout')).not.toBeInTheDocument();

    // Clearing selectedStep disables step scope cleanly so events reappear.
    rerender(<StepLogPanel events={stepScopedEvents} selectedStep={null} />);
    expect(screen.queryByRole("button", { name: /^Step:/ })).not.toBeInTheDocument();
    expect(screen.getByText("6 events")).toBeInTheDocument();
    expect(screen.getByText('Workflow "review_flow" started')).toBeInTheDocument();
  });

  it("shows No matching events with Clear filters button when filters exclude all events", () => {
    render(<StepLogPanel events={events} selectedStep="fix" />);

    fireEvent.change(screen.getByRole("textbox", { name: "Filter events" }), {
      target: { value: "does-not-exist" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Errors 3" }));
    fireEvent.click(screen.getByRole("button", { name: "Step: fix" }));

    expect(screen.getByText("No matching events")).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("0 of 7 events");
    expect(screen.queryByText(/waiting for events/i)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Clear filters" }));

    expect(screen.queryByText("No matching events")).not.toBeInTheDocument();
    expect(screen.getByText("7 events")).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Filter events" })).toHaveValue("");
    expect(screen.getByRole("button", { name: "All" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "Step: fix" })).toHaveAttribute(
      "aria-pressed",
      "false",
    );
  });

  it("renders the event log as a keyboard-focusable ScrollableRegion preserving polite live-region semantics", () => {
    render(<StepLogPanel events={events} />);

    const log = screen.getByRole("log", { name: "Event log" });
    expect(log).toHaveAttribute("data-slot", "scrollable-region");
    expect(log).toHaveAttribute("tabindex", "0");
    expect(log).toHaveAttribute("aria-live", "polite");
    expect(log).toHaveAttribute("aria-relevant", "additions");
    expect(log).toHaveClass("focus-ring-inset");
  });
});
