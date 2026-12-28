import { useEffect, useRef } from "react";
import type { WorkflowEditorValidationIssue } from "../../api/types";
import { useLiveAnnouncer } from "../../hooks/useLiveAnnouncer";
import { LiveStatus } from "../../components/el/LiveStatus";
import { formatApiError } from "../../lib/apiErrors";
import { OVERLINE_CLASS, PANEL_CLASS, type ValidationBadge } from "./styles";

export interface WorkflowEditorValidationProps {
  badge: ValidationBadge;
  issues: WorkflowEditorValidationIssue[];
  isValidating: boolean;
  validateError: unknown;
  saveError: unknown;
}

export default function WorkflowEditorValidation({
  badge,
  issues,
  isValidating,
  validateError,
  saveError,
}: Readonly<WorkflowEditorValidationProps>) {
  const { announce } = useLiveAnnouncer();
  const prevValidatingRef = useRef(isValidating);
  const didMountRef = useRef(false);

  const validateErrorMessage =
    validateError != null ? formatApiError(validateError) : null;
  const saveErrorMessage =
    saveError != null ? formatApiError(saveError) : null;

  useEffect(() => {
    if (validateErrorMessage) {
      announce(`Validation error: ${validateErrorMessage}`, {
        politeness: "assertive",
      });
    }
  }, [validateErrorMessage, announce]);

  useEffect(() => {
    if (saveErrorMessage) {
      announce(`Save error: ${saveErrorMessage}`, {
        politeness: "assertive",
      });
    }
  }, [saveErrorMessage, announce]);

  useEffect(() => {
    const finishedValidating = prevValidatingRef.current && !isValidating;
    prevValidatingRef.current = isValidating;

    if (!didMountRef.current) {
      didMountRef.current = true;
      if (issues.length === 0) return;
    }

    if (isValidating) return;

    const errorCount = issues.filter((issue) => issue.level === "error").length;
    const warningCount = issues.length - errorCount;

    if (errorCount > 0) {
      const warningPart =
        warningCount > 0
          ? `, ${warningCount} ${warningCount === 1 ? "warning" : "warnings"}`
          : "";
      announce(
        `Validation found ${errorCount} ${errorCount === 1 ? "error" : "errors"}${warningPart}.`,
        { politeness: "assertive" }
      );
    } else if (warningCount > 0) {
      announce(
        `Validation found ${warningCount} ${warningCount === 1 ? "warning" : "warnings"}.`,
        { politeness: "polite" }
      );
    } else if (finishedValidating) {
      announce(`Validation status: ${badge.text}.`, { politeness: "polite" });
    }
  }, [issues, isValidating, badge.text, announce]);

  return (
    <div className={`p-[18px] xl:col-span-2 ${PANEL_CLASS}`}>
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
        {validateErrorMessage != null && (
          <div className="mb-2 rounded-md border border-el-danger/40 bg-el-danger-soft px-3 py-2 text-sm text-el-danger">
            {validateErrorMessage}
          </div>
        )}
      </LiveStatus>
      <LiveStatus tone="alert">
        {saveErrorMessage != null && (
          <div className="mb-2 rounded-md border border-el-danger/40 bg-el-danger-soft px-3 py-2 text-sm text-el-danger">
            {saveErrorMessage}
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
