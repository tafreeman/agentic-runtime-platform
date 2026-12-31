import type { Dispatch } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import {
  saveWorkflowEditor,
  saveWorkflowEditorDocument,
  validateWorkflowEditor,
  validateWorkflowEditorDocument,
} from "../../api/client";
import { toastFailure } from "../../components/common/toastError";
import type { EditorAction, EditorState } from "./editorState";

export interface UseWorkflowEditorMutationsOptions {
  onViewIssues?: () => void;
}

/** Save and validate mutations for the editor, dispatching results into state. */
export function useWorkflowEditorMutations(
  name: string | undefined,
  state: EditorState,
  dispatch: Dispatch<EditorAction>,
  options?: UseWorkflowEditorMutationsOptions
) {
  const queryClient = useQueryClient();
  const { mode, draftDocument, draftSource } = state;
  const onViewIssues = options?.onViewIssues;

  const saveMutation = useMutation({
    mutationFn: async () => {
      if (!name) throw new Error("Workflow name is required.");
      if (mode === "visual") {
        if (!draftDocument) throw new Error("No document loaded.");
        return saveWorkflowEditorDocument(name, draftDocument);
      }
      return saveWorkflowEditor(name, { source: draftSource });
    },
    onSuccess: (response) => {
      const workflow = response.workflow;
      dispatch({ type: "saved", workflow, now: new Date().toISOString() });
      queryClient.setQueryData(["workflow-editor", name], workflow);
      void queryClient.invalidateQueries({ queryKey: ["workflow-dag", name] });
      void queryClient.invalidateQueries({ queryKey: ["workflows"] });
      toast.success(name ? `Saved workflow "${name}"` : "Workflow saved");
    },
    onError: (error) => {
      toastFailure(error);
    },
  });

  const validateMutation = useMutation({
    mutationFn: async () => {
      if (!name) throw new Error("Workflow name is required.");
      if (mode === "visual") {
        if (!draftDocument) throw new Error("No document loaded.");
        return validateWorkflowEditorDocument(name, draftDocument);
      }
      return validateWorkflowEditor(name, { source: draftSource });
    },
    onSuccess: (response) => {
      const issues = response.issues ?? [];
      dispatch({ type: "validated", issues });

      const errorCount = issues.filter((issue) => issue.level === "error").length;
      const warningCount = issues.length - errorCount;
      const viewAction = onViewIssues
        ? { label: "View issues", onClick: onViewIssues }
        : undefined;

      if (errorCount > 0) {
        const errorLabel = errorCount === 1 ? "error" : "errors";
        const warningNote =
          warningCount > 0
            ? `${warningCount} ${warningCount === 1 ? "warning" : "warnings"} also reported.`
            : undefined;
        toast.error(`Validation found ${errorCount} blocking ${errorLabel}`, {
          description: warningNote,
          action: viewAction,
        });
      } else if (warningCount > 0) {
        const warningLabel = warningCount === 1 ? "warning" : "warnings";
        toast.warning(
          `Workflow is valid with ${warningCount} ${warningLabel}`,
          {
            action: viewAction,
          }
        );
      } else {
        toast.success("Workflow is valid", {
          description: "No schema or graph issues found.",
        });
      }
    },
    onError: (error) => {
      toastFailure(error);
    },
  });

  return { saveMutation, validateMutation };
}
