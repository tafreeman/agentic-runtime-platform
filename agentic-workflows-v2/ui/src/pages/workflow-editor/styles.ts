import type { WorkflowEditorValidationIssue } from "../../api/types";

/** Bordered surface panel (graph, step strip, validation band). */
export const PANEL_CLASS = "rounded-lg border border-el-divider bg-el-surface";

/** Small tracked overline label (type floor: text-micro). */
export const OVERLINE_CLASS = "text-xs font-medium text-el-muted";

export interface ValidationBadge {
  text: string;
  textClass: string;
  dotClass: string;
}

/**
 * Status text + marker colour; "not validated" stays neutral, not green.
 */
export function getValidationBadge(
  issues: WorkflowEditorValidationIssue[]
): ValidationBadge {
  if (issues.length === 0) {
    return {
      text: "not validated",
      textClass: "text-el-muted",
      dotClass: "bg-el-neutral",
    };
  }
  const hasErrors = issues.some((issue) => issue.level === "error");
  if (hasErrors) {
    return {
      text: `${issues.length} blocking`,
      textClass: "text-el-danger",
      dotClass: "bg-el-danger",
    };
  }
  return {
    text: "valid",
    textClass: "text-el-success",
    dotClass: "bg-el-success",
  };
}
