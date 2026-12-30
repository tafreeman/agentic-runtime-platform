import { fireEvent, render, screen } from "@testing-library/react";
import type { UseQueryResult } from "@tanstack/react-query";
import { describe, expect, it } from "vitest";
import type { EvaluationStepScore, WorkflowEditorDocument } from "../api/types";
import StepScoreDetails from "../components/evaluations/StepScoreDetails";
import { YamlTabBody } from "../components/runs/detail/RunDetailSections";

describe("ScrollableRegion adoption in StepScoreDetails and YamlTabBody", () => {
  it("renders expanded StepScoreDetails JSON as a keyboard-focusable <pre> ScrollableRegion", () => {
    const scores: EvaluationStepScore[] = [
      {
        step_name: "review_findings",
        score: 0.92,
        status: "success",
      } as EvaluationStepScore,
    ];

    render(<StepScoreDetails stepScores={scores} />);

    fireEvent.click(screen.getByRole("button", { name: /review_findings/i }));

    const region = screen.getByRole("region", {
      name: "review_findings score JSON",
    });
    expect(region.tagName).toBe("PRE");
    expect(region).toHaveAttribute("data-slot", "scrollable-region");
    expect(region).toHaveAttribute("tabindex", "0");
    expect(region).toHaveClass("focus-ring-inset");
  });

  it("renders RunDetailSections YamlTabBody source as a keyboard-focusable <pre> ScrollableRegion", () => {
    const yamlQuery = {
      isLoading: false,
      isError: false,
      data: {
        name: "code_review",
        source: "name: code_review\nsteps:\n  - name: parse_code\n",
      },
    } as unknown as UseQueryResult<WorkflowEditorDocument>;

    render(<YamlTabBody workflowName="code_review" yamlQuery={yamlQuery} />);

    const region = screen.getByRole("region", {
      name: "code_review workflow YAML",
    });
    expect(region.tagName).toBe("PRE");
    expect(region).toHaveAttribute("data-slot", "scrollable-region");
    expect(region).toHaveAttribute("tabindex", "0");
    expect(region).toHaveClass("focus-ring-inset");
    expect(region).toHaveTextContent("name: code_review");
  });
});
