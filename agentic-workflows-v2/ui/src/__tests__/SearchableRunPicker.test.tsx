import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { RunSummary } from "../api/types";
import SearchableRunPicker from "../components/evaluations/SearchableRunPicker";

function makeRun(
  overrides: Partial<RunSummary> & { filename: string },
): RunSummary {
  return {
    run_id: overrides.filename.replace(".json", ""),
    workflow_name: "code_review",
    status: "success",
    success_rate: 1,
    total_duration_ms: 1200,
    step_count: 3,
    failed_step_count: 0,
    start_time: "2026-04-11T12:00:00Z",
    end_time: "2026-04-11T12:01:00Z",
    evaluation_score: null,
    evaluation_grade: null,
    ...overrides,
  };
}

const SCORED = makeRun({
  filename: "scored.json",
  run_id: "a4f29b11",
  workflow_name: "code_review",
  evaluation_score: 91,
  evaluation_grade: "A",
});

const UNSCORED = makeRun({
  filename: "unscored.json",
  run_id: "91c80e22",
  workflow_name: "pr_triage",
  evaluation_score: null,
  evaluation_grade: null,
});

describe("SearchableRunPicker", () => {
  it("shows each run's scored letter grade or Unscored badge", () => {
    render(
      <SearchableRunPicker
        runs={[SCORED, UNSCORED]}
        query=""
        selectedFilename={null}
        onSelect={vi.fn()}
      />,
    );

    const scoredBtn = screen.getByRole("button", { name: /code_review/i });
    const unscoredBtn = screen.getByRole("button", { name: /pr_triage/i });

    expect(scoredBtn).toHaveTextContent("A");
    expect(scoredBtn).not.toHaveTextContent("Unscored");
    expect(unscoredBtn).toHaveTextContent("Unscored");
  });

  it("hides scored runs when Unscored only is active", () => {
    render(
      <SearchableRunPicker
        runs={[SCORED, UNSCORED]}
        query=""
        selectedFilename={null}
        onSelect={vi.fn()}
      />,
    );

    expect(screen.getByRole("button", { name: /code_review/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /pr_triage/i })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("checkbox", { name: /unscored only/i }));

    expect(
      screen.queryByRole("button", { name: /code_review/i }),
    ).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /pr_triage/i })).toBeInTheDocument();
  });

  it("shows a helpful empty message when Unscored only filters out all runs", () => {
    render(
      <SearchableRunPicker
        runs={[SCORED]}
        query=""
        selectedFilename={null}
        onSelect={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByRole("checkbox", { name: /unscored only/i }));
    expect(
      screen.getByText(/all loaded runs have already been scored/i),
    ).toBeInTheDocument();
  });

  it("renders 'just now' consistently for recent and slightly clock-skewed runs", () => {
    const skewed = makeRun({
      filename: "skewed.json",
      run_id: "skew1234",
      workflow_name: "skew_flow",
      start_time: new Date(Date.now() + 10_000).toISOString(),
    });
    render(
      <SearchableRunPicker
        runs={[skewed]}
        query=""
        selectedFilename={null}
        onSelect={vi.fn()}
      />,
    );

    const btn = screen.getByRole("button", { name: /skew_flow/i });
    expect(btn).toHaveTextContent("just now");
    expect(btn).not.toHaveTextContent(/-\d+s ago/);
  });
});
