import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import RunDetailSteps from "../components/runs/RunDetail";
import type { StepResult } from "../api/types";

const steps: StepResult[] = [
  {
    step_name: "ingest",
    status: "success",
    duration_ms: 1200,
    model_used: "gpt-4o-mini",
    tokens_used: 120,
    tier: 1,
    input: { source: "repo" },
    output: { files: 4 },
    error: null,
    metadata: { model_inferred: true },
  },
  {
    step_name: "review",
    status: "failed",
    duration_ms: 2800,
    model_used: "gpt-4o",
    tokens_used: 340,
    tier: 3,
    input: { summary: "input" },
    output: {},
    error: "Validation failed",
    metadata: null,
  },
];

describe("RunDetailSteps", () => {
  it("renders the selected panel and switches tabs", () => {
    const onSelectStep = vi.fn();
    render(
      <RunDetailSteps
        steps={steps}
        selectedStep="ingest"
        onSelectStep={onSelectStep}
      />
    );

    expect(screen.getByText("gpt-4o-mini")).toBeInTheDocument();
    // The step's tier renders as the shared, self-describing tier mark.
    expect(screen.getByTitle("Tier 1 — capability tier")).toHaveTextContent("T1");
    expect(screen.getByText('"files"')).toBeInTheDocument();

    const outputTab = screen.getByRole("tab", { name: "Output" });
    const inputTab = screen.getByRole("tab", { name: "Input" });
    expect(outputTab).toHaveAttribute("aria-selected", "true");
    const panel = screen.getByRole("tabpanel");
    expect(panel).toHaveAttribute("aria-labelledby", outputTab.id);
    expect(outputTab).toHaveAttribute("aria-controls", panel.id);

    fireEvent.mouseDown(inputTab, { button: 0 });
    expect(inputTab).toHaveAttribute("aria-selected", "true");
    expect(screen.getByText('"source"')).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /review/i }));
    expect(onSelectStep).toHaveBeenCalledWith("review");
  });

  it("supports arrow-key navigation across step detail tabs", async () => {
    render(
      <RunDetailSteps
        steps={steps}
        selectedStep="ingest"
        onSelectStep={() => undefined}
      />
    );

    const outputTab = screen.getByRole("tab", { name: "Output" });
    const inputTab = screen.getByRole("tab", { name: "Input" });
    const metadataTab = screen.getByRole("tab", { name: "Metadata" });

    act(() => {
      outputTab.focus();
    });
    fireEvent.keyDown(outputTab, { key: "ArrowRight" });
    await waitFor(() => expect(inputTab).toHaveFocus());
    expect(inputTab).toHaveAttribute("aria-selected", "true");

    fireEvent.keyDown(inputTab, { key: "End" });
    await waitFor(() => expect(metadataTab).toHaveFocus());
    expect(metadataTab).toHaveAttribute("aria-selected", "true");

    fireEvent.keyDown(metadataTab, { key: "Home" });
    await waitFor(() => expect(outputTab).toHaveFocus());
    expect(outputTab).toHaveAttribute("aria-selected", "true");
  });

  it("renders errors for failed steps", () => {
    render(
      <RunDetailSteps
        steps={steps}
        selectedStep="review"
        onSelectStep={() => undefined}
      />
    );

    expect(screen.getByText("Validation failed")).toBeInTheDocument();
    expect(screen.getByText("Tokens: 340")).toBeInTheDocument();
  });

  it("renders an enabled Re-run trigger on failed steps when checkpoint resume is available", () => {
    const onResumeFromStep = vi.fn();
    render(
      <RunDetailSteps
        steps={steps}
        selectedStep="review"
        onSelectStep={() => undefined}
        onResumeFromStep={onResumeFromStep}
        resumeAvailable={true}
      />
    );

    const button = screen.getByRole("button", { name: /Re-run from review/i });
    expect(button).toBeEnabled();
    fireEvent.click(button);
    expect(onResumeFromStep).toHaveBeenCalledWith("review");
  });

  it("disables the per-step Re-run trigger when no checkpoint is available and hides it on successful steps", () => {
    const { rerender } = render(
      <RunDetailSteps
        steps={steps}
        selectedStep="review"
        onSelectStep={() => undefined}
        onResumeFromStep={() => undefined}
        resumeAvailable={false}
        resumeDisabledReason="No active checkpoint"
      />
    );

    const button = screen.getByRole("button", { name: /Re-run from review/i });
    expect(button).toBeDisabled();
    expect(button).toHaveAttribute("title", "No active checkpoint");

    rerender(
      <RunDetailSteps
        steps={steps}
        selectedStep="ingest"
        onSelectStep={() => undefined}
        onResumeFromStep={() => undefined}
        resumeAvailable={true}
      />
    );
    expect(screen.queryByRole("button", { name: /Re-run from/i })).toBeNull();
  });

  it("renders a contextual Fork button in the selected step header without repeating inline row Fork buttons", () => {
    const onForkFromStep = vi.fn();
    const forkability = new Map([
      ["ingest", { forkable: true, reason: null, source: "run_log" }],
      [
        "review",
        {
          forkable: false,
          reason: "Upstream step 'ingest' returned non-serializable data.",
          source: "run_log",
        },
      ],
    ]);

    const { rerender } = render(
      <RunDetailSteps
        steps={steps}
        selectedStep="ingest"
        onSelectStep={() => undefined}
        onForkFromStep={onForkFromStep}
        stepForkability={forkability}
      />
    );

    const ingestForkButtons = screen.getAllByRole("button", {
      name: /Fork from ingest/i,
    });
    expect(ingestForkButtons).toHaveLength(1);
    expect(
      screen.queryByRole("button", { name: /Fork from review/i })
    ).toBeNull();
    expect(ingestForkButtons[0]).toBeEnabled();
    fireEvent.click(ingestForkButtons[0]!);
    expect(onForkFromStep).toHaveBeenCalledWith("ingest");

    rerender(
      <RunDetailSteps
        steps={steps}
        selectedStep="review"
        onSelectStep={() => undefined}
        onForkFromStep={onForkFromStep}
        stepForkability={forkability}
      />
    );

    const reviewForkBtn = screen.getByRole("button", {
      name: /Fork from review/i,
    });
    expect(reviewForkBtn).toBeDisabled();
    expect(reviewForkBtn).toHaveAttribute(
      "title",
      "Upstream step 'ingest' returned non-serializable data."
    );
  });
});
