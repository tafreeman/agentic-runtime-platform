import type { RefObject } from "react";
import { CheckCircle2, Info, Loader2 } from "lucide-react";
import type { WorkflowEditorValidationIssue } from "../../api/types";
import { LiveStatus } from "../../components/el/LiveStatus";
import { Button } from "../../components/ui/button";
import { formatApiError } from "../../lib/apiErrors";
import type { ValidationStatus } from "../workflowEditor/editorState";
import { OVERLINE_CLASS, PANEL_CLASS, type ValidationBadge } from "./styles";

export interface WorkflowEditorValidationProps {
  badge: ValidationBadge;
  validationStatus?: ValidationStatus;
  lastValidatedAt?: string | null;
  issues: WorkflowEditorValidationIssue[];
  isValidating: boolean;
  isValidateDisabled?: boolean;
  onValidate?: () => void;
  validateError: unknown;
  saveError: unknown;
  containerRef?: RefObject<HTMLDivElement | null>;
}

export default function WorkflowEditorValidation({
  badge,
  validationStatus,
  lastValidatedAt = null,
  issues,
  isValidating,
  isValidateDisabled = false,
  onValidate,
  validateError,
  saveError,
  containerRef,
}: Readonly<WorkflowEditorValidationProps>) {
  const status = validationStatus ?? badge.status;
  const formattedValidatedAt = lastValidatedAt
    ? new Date(lastValidatedAt).toLocaleTimeString()
    : null;

  return (
    <div
      ref={containerRef}
      id="workflow-editor-validation"
      tabIndex={-1}
      className={`p-[18px] outline-hidden focus-ring xl:col-span-2 ${PANEL_CLASS}`}
    >
      <div className="mb-3.5 flex flex-wrap items-center gap-3">
        <span className={OVERLINE_CLASS}>Validation</span>
        <LiveStatus
          as="span"
          tone="status"
          atomic
          className={`inline-flex items-center gap-1.5 font-mono text-micro ${
            badge.pillClass ? `rounded-full px-2 py-0.5 ${badge.pillClass}` : ""
          } ${badge.textClass}`}
        >
          <span
            aria-hidden="true"
            className={`inline-block h-1.5 w-1.5 rounded-full ${badge.dotClass}`}
          />
          {badge.text}
          {status === "stale" && formattedValidatedAt && (
            <span>· last checked {formattedValidatedAt}</span>
          )}
        </LiveStatus>
        {status !== "unvalidated" &&
          status !== "stale" &&
          formattedValidatedAt && (
            <span className="text-xs text-el-muted">
              Last validated {formattedValidatedAt}
            </span>
          )}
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

      {status === "stale" && (
        <div
          data-testid="validation-stale-notice"
          className="mb-3 flex flex-wrap items-center justify-between gap-3 rounded-md border border-el-warning/40 bg-el-warning-soft px-3.5 py-2.5 text-sm text-el-warning"
        >
          <div className="flex items-center gap-2">
            <Info aria-hidden="true" className="size-4 flex-none" />
            <span>
              Workflow edited since last validation. Revalidate to confirm your
              fixes.
            </span>
          </div>
          {onValidate && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={onValidate}
              disabled={isValidateDisabled || isValidating}
              aria-busy={isValidating}
              className="border-el-warning-control-border bg-el-raised text-el-warning hover:bg-el-warning-soft"
            >
              {isValidating && (
                <Loader2 aria-hidden="true" className="animate-spin" />
              )}
              {isValidating ? "Validating…" : "Revalidate"}
            </Button>
          )}
        </div>
      )}

      {issues.length === 0 && !isValidating && status === "unvalidated" && (
        <div className="rounded-md border border-el-divider-soft bg-el-subtle px-3 py-2 text-sm text-el-muted">
          No validation messages yet. Run validation to preview schema and graph
          issues.
        </div>
      )}

      {issues.length === 0 && !isValidating && status === "valid" && (
        <div
          data-testid="validation-clean-pass"
          className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-el-success/40 bg-el-success-soft px-3 py-2 text-sm text-el-success"
        >
          <div className="flex items-center gap-2 font-medium">
            <CheckCircle2 aria-hidden="true" className="size-4 flex-none" />
            <span>Workflow is valid. No schema or graph issues found.</span>
          </div>
          {formattedValidatedAt && (
            <span className="font-mono text-micro text-el-success">
              Checked {formattedValidatedAt}
            </span>
          )}
        </div>
      )}

      {issues.length > 0 && (
        <div
          data-testid="validation-issues-list"
          className={`space-y-2 ${status === "stale" ? "opacity-80" : ""}`}
        >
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
      )}
    </div>
  );
}
