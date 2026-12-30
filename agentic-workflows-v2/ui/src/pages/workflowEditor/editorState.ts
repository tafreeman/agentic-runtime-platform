import {
  cloneDocument,
  documentsEqual,
  type RawDocument,
} from "../../components/editor/documentModel";
import type {
  StepStatus,
  StepTestResult,
  WorkflowEditorDocument,
  WorkflowEditorValidationIssue,
} from "../../api/types";

export type EditorMode = "visual" | "yaml";

export type SeedMode = "from_run" | "manual_json";
export type OutputViewMode = "diff" | "raw_json";

export interface StepTestStreamLogItem {
  id: string;
  label: string;
  tone: "info" | "success" | "warning" | "error";
  elapsedSec?: number;
}

export interface StepLiveState {
  isRunning: boolean;
  runError: string | null;
  streamLog: StepTestStreamLogItem[];
  liveStatus: StepStatus | null;
  liveModel: string | null;
  liveDurationMs: number | null;
}

export interface StepSeedConfig {
  seedMode: SeedMode;
  outputView: OutputViewMode;
  selectedRunFilename: string;
  evaluateWhen: boolean;
  seedJsonText: string;
  hasManualEdit: boolean;
}

export const EMPTY_STEP_LIVE_STATE: StepLiveState = {
  isRunning: false,
  runError: null,
  streamLog: [],
  liveStatus: null,
  liveModel: null,
  liveDurationMs: null,
};

export const DEFAULT_STEP_SEED_CONFIG: StepSeedConfig = {
  seedMode: "from_run",
  outputView: "diff",
  selectedRunFilename: "",
  evaluateWhen: true,
  seedJsonText: "{}",
  hasManualEdit: false,
};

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
  hasRemoteUpdate: boolean;
  /** Session-scoped pinned step outputs keyed by step name. */
  pinnedOutputs: Record<string, Record<string, unknown>>;
  /** Session-scoped latest step test results keyed by step name. */
  lastStepTestResults: Record<string, StepTestResult>;
  /** Session-scoped per-step seed configuration keyed by step name. */
  stepSeedConfigs: Record<string, StepSeedConfig>;
  /** Session-scoped per-step live replay stream state keyed by step name. */
  liveStateByStep: Record<string, StepLiveState>;
}

export type EditorAction =
  /** Server data arrived (initial load or refetch): preserve dirty drafts. */
  | { type: "loaded"; data: WorkflowEditorDocument }
  /** User chose to adopt the latest server copy after a remote update. */
  | { type: "adoptRemote" }
  /** A save succeeded: adopt the persisted workflow as draft and saved copy. */
  | { type: "saved"; workflow: WorkflowEditorDocument; now: string }
  | { type: "validated"; issues: WorkflowEditorValidationIssue[] }
  | { type: "select"; selection: Selection }
  | { type: "editDocument"; document: RawDocument }
  | { type: "editSource"; source: string }
  /** Change mode; `discard` first resets the abandoned mode's draft. */
  | { type: "switchMode"; next: EditorMode; discard: boolean }
  /** Pin a step's output payload in editor session state. */
  | {
      type: "pinStepOutput";
      stepName: string;
      outputs: Record<string, unknown>;
    }
  /** Remove a single step's pinned output payload. */
  | { type: "unpinStepOutput"; stepName: string }
  /** Clear all session-pinned step outputs. */
  | { type: "clearPinnedOutputs" }
  /** Record the latest test result for a step in editor session state. */
  | { type: "recordStepTestResult"; stepName: string; result: StepTestResult }
  /** Patch a step's seed configuration in editor session state. */
  | {
      type: "patchStepSeedConfig";
      stepName: string;
      patch: Partial<StepSeedConfig>;
    }
  /** Update a step's live replay state in editor session state. */
  | {
      type: "updateStepLiveState";
      stepName: string;
      updater: (prev: StepLiveState) => StepLiveState;
    };

export const initialEditorState: EditorState = {
  mode: "visual",
  selection: null,
  draftDocument: null,
  savedDocument: null,
  draftSource: "",
  savedSource: "",
  issues: [],
  lastSavedAt: null,
  hasRemoteUpdate: false,
  pinnedOutputs: {},
  lastStepTestResults: {},
  stepSeedConfigs: {},
  liveStateByStep: {},
};

export function isEditorDirty(state: EditorState): boolean {
  if (state.mode === "visual") {
    return (
      state.draftDocument != null &&
      !documentsEqual(state.draftDocument, state.savedDocument)
    );
  }
  return state.draftSource !== state.savedSource;
}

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
    hasRemoteUpdate: false,
  };
}

export function editorReducer(
  state: EditorState,
  action: EditorAction
): EditorState {
  switch (action.type) {
    case "loaded": {
      if (isEditorDirty(state)) {
        const nextSavedDocument = action.data.document
          ? cloneDocument(action.data.document)
          : null;
        const nextSavedSource = action.data.source ?? "";
        const remoteChanged =
          !documentsEqual(nextSavedDocument, state.savedDocument) ||
          nextSavedSource !== state.savedSource;
        return {
          ...state,
          savedDocument: nextSavedDocument,
          savedSource: nextSavedSource,
          lastSavedAt: action.data.updated_at ?? state.lastSavedAt,
          hasRemoteUpdate: state.hasRemoteUpdate || remoteChanged,
        };
      }
      const next = adoptWorkflow(
        state,
        action.data,
        action.data.updated_at ?? null
      );
      if (next.selection) return next;
      const first = action.data.nodes[0]?.id;
      return { ...next, selection: first ? { kind: "node", id: first } : null };
    }
    case "adoptRemote":
      return {
        ...state,
        draftDocument: state.savedDocument
          ? cloneDocument(state.savedDocument)
          : null,
        draftSource: state.savedSource,
        issues: [],
        hasRemoteUpdate: false,
      };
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
    case "pinStepOutput":
      return {
        ...state,
        pinnedOutputs: {
          ...state.pinnedOutputs,
          [action.stepName]: { ...action.outputs },
        },
      };
    case "unpinStepOutput": {
      if (!(action.stepName in state.pinnedOutputs)) return state;
      const nextPinned = { ...state.pinnedOutputs };
      delete nextPinned[action.stepName];
      return { ...state, pinnedOutputs: nextPinned };
    }
    case "clearPinnedOutputs":
      return Object.keys(state.pinnedOutputs).length === 0
        ? state
        : { ...state, pinnedOutputs: {} };
    case "recordStepTestResult":
      return {
        ...state,
        lastStepTestResults: {
          ...state.lastStepTestResults,
          [action.stepName]: action.result,
        },
      };
    case "patchStepSeedConfig": {
      const current =
        state.stepSeedConfigs[action.stepName] ?? DEFAULT_STEP_SEED_CONFIG;
      return {
        ...state,
        stepSeedConfigs: {
          ...state.stepSeedConfigs,
          [action.stepName]: {
            ...current,
            ...action.patch,
          },
        },
      };
    }
    case "updateStepLiveState": {
      const current =
        state.liveStateByStep[action.stepName] ?? EMPTY_STEP_LIVE_STATE;
      return {
        ...state,
        liveStateByStep: {
          ...state.liveStateByStep,
          [action.stepName]: action.updater(current),
        },
      };
    }
  }
}
