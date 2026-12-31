import type { RefObject } from "react";
import type { WorkflowEditorValidationIssue } from "../../api/types";
import { LiveStatus } from "../../components/el/LiveStatus";
import { formatApiError } from "../../lib/apiErrors";
import { OVERLINE_CLASS, PANEL_CLASS, type ValidationBadge } from "./styles";

export interface WorkflowEditorValidationProps {
  badge: ValidationBadge;
  issues: WorkflowEditorValidationIssue[];
  isValidating: boolean;
  validateError: unknown;
  saveError: unknown;
  containerRef?: RefObject<HTMLDivElement | null>;
}

export default function WorkflowEditorValidation({
  badge,
  issues,
  isValidating,
  validateError,
  saveError,
  containerRef,
}: Readonly<WorkflowEditorValidationProps>) {
  return (
    <div
      ref={containerRef}
      id="workflow-editor-validation"
      tabIndex={-1}
      className={`p-[18px] outline-hidden focus-ring xl:col-span-2 ${PANEL_CLASS}`}
    >
      <div className="mb-3.5 flex items-center gap-3">
        <span className={OVERLINE_CLASS}>Validation</span>
        <LiveStatus
          as="span"
          tone="status"
          atomic
          className={`flex items-center gap-1.5 font-mono text-micro ${badge.textClass}`}
        >
          <span
            aria-hidden="true"
            className={`inline-block h-1.5 w-1.5 rounded-full ${badge.dotClass}`}
          />
          {badge.text}
        </LiveStatus>
      </div>

      <LiveStatus tone="alert">
        {validateError != null && (
          <div className="mb-2 rounded-md border border-el-danger/40 bg-el-danger-soft px-3 py-2 text-sm text-el-danger">
            {formatApiError(validateError)}
          </div>
        )}
      </LiveStatus>
      <LiveStatus tone="alert">
        {saveError != null && (
          <div className="mb-2 rounded-md border border-el-danger/40 bg-el-danger-soft px-3 py-2 text-sm text-el-danger">
            {formatApiError(saveError)}
          </div>
        )}
      </LiveStatus>
      {issues.length === 0 && !isValidating && (
        <div className="rounded-md border border-el-divider-soft bg-el-subtle px-3 py-2 text-sm text-el-muted">
          No validation messages yet. Run validation to preview schema and graph
          issues.
        </div>
      )}
      <div className="space-y-2">
        {issues.map((issue, index) => {
          const isIssueError = issue.level === "error";
          return (
            <div
              key={`${issue.level}-${issue.path ?? "root"}-${index}`}
              className={`rounded-md border px-3 py-2 font-mono text-xs ${
                isIssueError
                  ? "border-el-danger/40 bg-el-danger-soft text-el-danger"
                  : "border-el-warning/40 bg-el-warning-soft text-el-warning"
              }`}
            >
              <div className="flex items-baseline gap-2">
                <span
                  className={`inline-flex flex-none items-center rounded-sm border px-1.5 py-0.5 text-micro font-semibold uppercase tracking-wider ${
                    isIssueError
                      ? "border-el-danger/40 text-el-danger"
                      : "border-el-warning/40 text-el-warning"
                  }`}
                >
                  {isIssueError ? "Error" : "Warning"}
                </span>
                <div className="font-medium">{issue.message}</div>
              </div>
              {issue.path && (
                <div className="mt-1 font-mono text-xs">{issue.path}</div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
