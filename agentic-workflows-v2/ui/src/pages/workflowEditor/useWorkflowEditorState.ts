import { useEffect, useReducer, type Dispatch } from "react";
import type { WorkflowEditorDocument } from "../../api/types";
import {
  editorReducer,
  initialEditorState,
  type EditorAction,
  type EditorState,
} from "./editorState";

/**
 * Editor draft/saved/selection state for `WorkflowEditorPage`. Re-seeds the
 * drafts from `data` whenever the query returns a new object.
 */
export function useWorkflowEditorState(
  data: WorkflowEditorDocument | undefined
): [EditorState, Dispatch<EditorAction>] {
  const [state, dispatch] = useReducer(editorReducer, initialEditorState);

  useEffect(() => {
    if (!data) return;
    dispatch({ type: "loaded", data });
  }, [data]);

  return [state, dispatch];
}
