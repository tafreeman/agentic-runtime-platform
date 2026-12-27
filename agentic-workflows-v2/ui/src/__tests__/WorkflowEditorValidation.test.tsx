import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { LiveAnnouncerProvider } from "../hooks/useLiveAnnouncer";
import WorkflowEditorValidation from "../pages/workflow-editor/WorkflowEditorValidation";
import { getValidationBadge } from "../pages/workflow-editor/styles";
import type { WorkflowEditorValidationIssue } from "../api/types";

describe("WorkflowEditorValidation", () => {
  it("renders explicit Error and Warning text labels for every issue row", () => {
    const issues: WorkflowEditorValidationIssue[] = [
      { level: "error", message: "Missing agent field", path: "steps[0].agent" },
      { level: "warning", message: "Unused output variable", path: "steps[1].outputs" },
    ];

    render(
      <LiveAnnouncerProvider>
        <WorkflowEditorValidation
          badge={getValidationBadge(issues)}
          issues={issues}
          isValidating={false}
          validateError={null}
          saveError={null}
        />
      </LiveAnnouncerProvider>
    );

    expect(screen.getByText("Error")).toBeInTheDocument();
    expect(screen.getByText("Missing agent field")).toBeInTheDocument();
    expect(screen.getByText("Warning")).toBeInTheDocument();
    expect(screen.getByText("Unused output variable")).toBeInTheDocument();

    expect(screen.getByTestId("live-announcer-assertive")).toHaveTextContent(
      "Validation found 1 error, 1 warning."
    );
  });

  it("announces warning-only validation results politely and API errors assertively", () => {
    const warningIssues: WorkflowEditorValidationIssue[] = [
      { level: "warning", message: "Deprecated model alias", path: "steps[0].model" },
    ];

    const { rerender } = render(
      <LiveAnnouncerProvider>
        <WorkflowEditorValidation
          badge={getValidationBadge(warningIssues)}
          issues={warningIssues}
          isValidating={false}
          validateError={null}
          saveError={null}
        />
      </LiveAnnouncerProvider>
    );

    expect(screen.getByTestId("live-announcer-polite")).toHaveTextContent(
      "Validation found 1 warning."
    );

    rerender(
      <LiveAnnouncerProvider>
        <WorkflowEditorValidation
          badge={getValidationBadge([])}
          issues={[]}
          isValidating={false}
          validateError={new Error("Schema service unavailable")}
          saveError={null}
        />
      </LiveAnnouncerProvider>
    );

    expect(screen.getByTestId("live-announcer-assertive")).toHaveTextContent(
      /Validation error:.*Schema service unavailable/
    );
  });
});
