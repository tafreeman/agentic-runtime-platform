import type { Dispatch } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  saveWorkflowEditor,
  saveWorkflowEditorDocument,
  validateWorkflowEditor,
  validateWorkflowEditorDocument,
} from "../../api/client";
import type { EditorAction, EditorState } from "./editorState";

/** Save and validate mutations for the editor, dispatching results into state. */
export function useWorkflowEditorMutations(
  name: string | undefined,
  state: EditorState,
  dispatch: Dispatch<EditorAction>
) {
  const queryClient = useQueryClient();
  const { mode, draftDocument, draftSource } = state;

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
      dispatch({ type: "validated", issues: response.issues ?? [] });
    },
  });

  return { saveMutation, validateMutation };
}
