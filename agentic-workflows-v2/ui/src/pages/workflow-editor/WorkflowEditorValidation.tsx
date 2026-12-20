import type { WorkflowEditorValidationIssue } from "../../api/types";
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
  return (
    <div className={`p-[18px] xl:col-span-2 ${PANEL_CLASS}`}>
      <div className="mb-3.5 flex items-center gap-3">
        <span className={OVERLINE_CLASS}>Validation</span>
        <span
          className={`flex items-center gap-1.5 font-mono text-micro ${badge.textClass}`}
        >
          <span
            aria-hidden="true"
            className={`inline-block h-1.5 w-1.5 rounded-full ${badge.dotClass}`}
          />
          {badge.text}
        </span>
      </div>

      {validateError != null && (
        <div className="mb-2 rounded-md border border-el-danger/40 bg-el-danger-soft px-3 py-2 text-sm text-el-danger">
          {formatApiError(validateError)}
        </div>
      )}
      {saveError != null && (
        <div className="mb-2 rounded-md border border-el-danger/40 bg-el-danger-soft px-3 py-2 text-sm text-el-danger">
          {formatApiError(saveError)}
        </div>
      )}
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
              <div className="font-medium">{issue.message}</div>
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
