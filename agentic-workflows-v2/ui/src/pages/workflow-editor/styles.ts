import type { WorkflowEditorValidationIssue } from "../../api/types";
import type { ValidationStatus } from "../workflowEditor/editorState";

/** Bordered surface panel (graph, step strip, validation band). */
export const PANEL_CLASS = "rounded-lg border border-el-divider bg-el-surface";

/** Small tracked overline label (type floor: text-micro). */
export const OVERLINE_CLASS = "text-xs font-medium text-el-muted";

export interface ValidationIssueSummary {
  errorCount: number;
  warningCount: number;
  totalCount: number;
}

/**
 * Single source of truth for separating blocking errors from non-blocking
 * warnings across the header badge, top banner, validation panel, and toasts.
 */
export function summarizeValidationIssues(
  issues: readonly WorkflowEditorValidationIssue[]
): ValidationIssueSummary {
  let errorCount = 0;
  let warningCount = 0;
  for (const issue of issues) {
    if (issue.level === "error") {
      errorCount += 1;
    } else {
      warningCount += 1;
    }
  }
  return {
    errorCount,
    warningCount,
    totalCount: issues.length,
  };
}

export function formatWarningCount(count: number): string {
  return `${count} ${count === 1 ? "warning" : "warnings"}`;
}

export function formatBlockingBannerMessage(
  summary: ValidationIssueSummary
): string | null {
  if (summary.errorCount <= 0) return null;
  const errorLabel = summary.errorCount === 1 ? "error" : "errors";
  if (summary.warningCount > 0) {
    return `Validation found ${summary.errorCount} blocking ${errorLabel} and ${formatWarningCount(summary.warningCount)}.`;
  }
  return `Validation found ${summary.errorCount} blocking ${errorLabel}.`;
}

export interface ValidationBadge {
  status: ValidationStatus;
  text: string;
  textClass: string;
  dotClass: string;
  pillClass: string;
  errorCount: number;
  warningCount: number;
}

/**
 * Status text + marker colour derived from the explicit validation lifecycle
 * state and shared issue summary.
 */
export function getValidationBadge(
  issues: readonly WorkflowEditorValidationIssue[],
  status?: ValidationStatus
): ValidationBadge {
  const { errorCount, warningCount } = summarizeValidationIssues(issues);
  const resolvedStatus: ValidationStatus =
    status ??
    (errorCount > 0
      ? "invalid"
      : warningCount > 0
        ? "warnings"
        : "unvalidated");

  switch (resolvedStatus) {
    case "valid":
      return {
        status: "valid",
        text: "valid",
        textClass: "text-el-success",
        dotClass: "bg-el-success",
        pillClass: "bg-el-success-soft",
        errorCount,
        warningCount,
      };
    case "warnings":
      return {
        status: "warnings",
        text: formatWarningCount(warningCount),
        textClass: "text-el-warning",
        dotClass: "bg-el-warning",
        pillClass: "bg-el-warning-soft",
        errorCount,
        warningCount,
      };
    case "invalid":
      return {
        status: "invalid",
        text:
          warningCount > 0
            ? `${errorCount} blocking · ${formatWarningCount(warningCount)}`
            : `${errorCount} blocking`,
        textClass: "text-el-danger",
        dotClass: "bg-el-danger",
        pillClass: "bg-el-danger-soft",
        errorCount,
        warningCount,
      };
    case "stale":
      return {
        status: "stale",
        text: "outdated",
        textClass: "text-el-warning",
        dotClass: "bg-el-warning",
        pillClass: "bg-el-warning-soft",
        errorCount,
        warningCount,
      };
    case "unvalidated":
      return {
        status: "unvalidated",
        text: "not validated",
        textClass: "text-el-muted",
        dotClass: "bg-el-neutral",
        pillClass: "",
        errorCount,
        warningCount,
      };
  }
}
