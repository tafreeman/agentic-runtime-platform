import {
  cloneDocument,
  type RawDocument,
} from "../../components/editor/documentModel";
import type {
  WorkflowEditorDocument,
  WorkflowEditorValidationIssue,
} from "../../api/types";

export type EditorMode = "visual" | "yaml";

export type Selection =
  | { kind: "node"; id: string }
  | { kind: "edge"; id: string }
  | null;

export interface EditorState {
  mode: EditorMode;
  selection: Selection;
  draftDocument: RawDocument | null;
  savedDocument: RawDocument | null;
  draftSource: string;
  savedSource: string;
  issues: WorkflowEditorValidationIssue[];
  lastSavedAt: string | null;
}

export type EditorAction =
  /** Server data arrived (initial load or refetch): reset drafts to it. */
  | { type: "loaded"; data: WorkflowEditorDocument }
  /** A save succeeded: adopt the persisted workflow as draft and saved copy. */
  | { type: "saved"; workflow: WorkflowEditorDocument; now: string }
  | { type: "validated"; issues: WorkflowEditorValidationIssue[] }
  | { type: "select"; selection: Selection }
  | { type: "editDocument"; document: RawDocument }
  | { type: "editSource"; source: string }
  /** Change mode; `discard` first resets the abandoned mode's draft. */
  | { type: "switchMode"; next: EditorMode; discard: boolean };

export const initialEditorState: EditorState = {
  mode: "visual",
  selection: null,
  draftDocument: null,
  savedDocument: null,
  draftSource: "",
  savedSource: "",
  issues: [],
  lastSavedAt: null,
};

function adoptWorkflow(
  state: EditorState,
  workflow: WorkflowEditorDocument,
  lastSavedAt: string | null
): EditorState {
  const document = workflow.document ?? null;
  return {
    ...state,
    draftDocument: document ? cloneDocument(document) : null,
    savedDocument: document ? cloneDocument(document) : null,
    draftSource: workflow.source ?? "",
    savedSource: workflow.source ?? "",
    issues: [],
    lastSavedAt,
  };
}

export function editorReducer(
  state: EditorState,
  action: EditorAction
): EditorState {
  switch (action.type) {
    case "loaded": {
      const next = adoptWorkflow(
        state,
        action.data,
        action.data.updated_at ?? null
      );
      if (next.selection) return next;
      const first = action.data.nodes[0]?.id;
      return { ...next, selection: first ? { kind: "node", id: first } : null };
    }
    case "saved":
      return adoptWorkflow(
        state,
        action.workflow,
        action.workflow.updated_at ?? action.now
      );
    case "validated":
      return { ...state, issues: action.issues };
    case "select":
      return { ...state, selection: action.selection };
    case "editDocument":
      return { ...state, draftDocument: action.document };
    case "editSource":
      return { ...state, draftSource: action.source };
    case "switchMode": {
      if (!action.discard) return { ...state, mode: action.next };
      // Reset the abandoned mode's draft so stale edits can't be saved later.
      return state.mode === "visual"
        ? {
            ...state,
            mode: action.next,
            draftDocument: state.savedDocument
              ? cloneDocument(state.savedDocument)
              : null,
          }
        : { ...state, mode: action.next, draftSource: state.savedSource };
    }
  }
}
