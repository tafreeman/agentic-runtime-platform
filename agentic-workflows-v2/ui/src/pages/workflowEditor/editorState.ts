import {
  cloneDocument,
  documentsEqual,
  getStep,
  getSteps,
  renameStep,
  type RawDocument,
} from "../../components/editor/documentModel";
import {
  parseWorkflowSource,
  serializeWorkflowDocument,
} from "../../components/editor/yamlSync";
import type {
  StepStatus,
  StepTestResult,
  WorkflowEditorDocument,
  WorkflowEditorValidationIssue,
} from "../../api/types";
import { summarizeValidationIssues } from "../workflow-editor/styles";

export type EditorMode = "visual" | "yaml";

export type ValidationStatus =
  | "unvalidated"
  | "valid"
  | "warnings"
  | "invalid"
  | "stale";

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
  /** Server name of the loaded workflow; `name` is optional in the document. */
  workflowName: string | null;
  draftDocument: RawDocument | null;
  savedDocument: RawDocument | null;
  draftSource: string;
  savedSource: string;
  issues: WorkflowEditorValidationIssue[];
  validationStatus: ValidationStatus;
  lastValidatedAt: string | null;
  /** Inline parse error shown when YAML -> Visual sync fails. */
  modeSwitchError: string | null;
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
  | {
      type: "validated";
      issues: WorkflowEditorValidationIssue[];
      validatedAt?: string;
    }
  | { type: "select"; selection: Selection }
  | { type: "editDocument"; document: RawDocument }
  | { type: "editSource"; source: string }
  /** Rename a step and re-key selection, pinnedOutputs, and test results. */
  | { type: "renameStep"; oldName: string; newName: string }
  /** Lossless mode switch between Visual and YAML modes. */
  | { type: "switchMode"; next: EditorMode }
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
  workflowName: null,
  draftDocument: null,
  savedDocument: null,
  draftSource: "",
  savedSource: "",
  issues: [],
  validationStatus: "unvalidated",
  lastValidatedAt: null,
  modeSwitchError: null,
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
    workflowName: workflow.name,
    draftDocument: document ? cloneDocument(document) : null,
    savedDocument: document ? cloneDocument(document) : null,
    draftSource: workflow.source ?? "",
    savedSource: workflow.source ?? "",
    issues: [],
    validationStatus: "unvalidated",
    lastValidatedAt: null,
    modeSwitchError: null,
    lastSavedAt,
    hasRemoteUpdate: false,
  };
}

function markValidationStale(status: ValidationStatus): ValidationStatus {
  return status === "unvalidated" ? "unvalidated" : "stale";
}

function rekeyRecord<T>(
  record: Record<string, T>,
  oldKey: string,
  newKey: string
): Record<string, T> {
  if (!(oldKey in record)) return record;
  const next = { ...record };
  next[newKey] = next[oldKey]!;
  delete next[oldKey];
  return next;
}

function renameSelection(
  selection: Selection,
  oldName: string,
  newName: string
): Selection {
  if (!selection) return null;
  if (selection.kind === "node") {
    return selection.id === oldName ? { kind: "node", id: newName } : selection;
  }
  const [source, target] = selection.id.split("->");
  if (!source || !target) return selection;
  if (source !== oldName && target !== oldName) return selection;
  const nextSource = source === oldName ? newName : source;
  const nextTarget = target === oldName ? newName : target;
  return { kind: "edge", id: `${nextSource}->${nextTarget}` };
}

function reconcileSelection(
  selection: Selection,
  document: RawDocument
): Selection {
  const steps = getSteps(document);
  const firstId = steps[0]?.name ? String(steps[0].name) : null;
  const fallback: Selection = firstId ? { kind: "node", id: firstId } : null;

  if (!selection) return fallback;
  if (selection.kind === "node") {
    return getStep(document, selection.id) ? selection : fallback;
  }
  const [source, target] = selection.id.split("->");
  if (!source || !target) return fallback;
  const targetStep = getStep(document, target);
  const deps = Array.isArray(targetStep?.depends_on)
    ? targetStep.depends_on.map(String)
    : [];
  return deps.includes(source) ? selection : fallback;
}

export function editorReducer(
  state: EditorState,
  action: EditorAction
): EditorState {
  switch (action.type) {
    case "loaded": {
      const isDifferentWorkflow =
        state.workflowName !== null &&
        action.data.name !== state.workflowName;

      if (!isDifferentWorkflow && isEditorDirty(state)) {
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
      const baseState = isDifferentWorkflow ? initialEditorState : state;
      const next = adoptWorkflow(
        baseState,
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
        validationStatus: "unvalidated",
        lastValidatedAt: null,
        modeSwitchError: null,
        hasRemoteUpdate: false,
      };
    case "saved":
      return adoptWorkflow(
        state,
        action.workflow,
        action.workflow.updated_at ?? action.now
      );
    case "validated": {
      const { errorCount, warningCount } = summarizeValidationIssues(
        action.issues
      );
      const validationStatus: ValidationStatus =
        errorCount > 0 ? "invalid" : warningCount > 0 ? "warnings" : "valid";
      return {
        ...state,
        issues: action.issues,
        validationStatus,
        lastValidatedAt: action.validatedAt ?? new Date().toISOString(),
      };
    }
    case "select":
      return { ...state, selection: action.selection };
    case "editDocument":
      return {
        ...state,
        draftDocument: action.document,
        validationStatus: markValidationStale(state.validationStatus),
        modeSwitchError: null,
      };
    case "editSource":
      return {
        ...state,
        draftSource: action.source,
        validationStatus: markValidationStale(state.validationStatus),
        modeSwitchError: null,
      };
    case "renameStep": {
      if (!state.draftDocument) return state;
      const trimmed = action.newName.trim();
      const nextDocument = renameStep(state.draftDocument, action.oldName, trimmed);
      if (nextDocument === state.draftDocument) return state;
      return {
        ...state,
        draftDocument: nextDocument,
        validationStatus: markValidationStale(state.validationStatus),
        selection: renameSelection(state.selection, action.oldName, trimmed),
        pinnedOutputs: rekeyRecord(state.pinnedOutputs, action.oldName, trimmed),
        lastStepTestResults: rekeyRecord(
          state.lastStepTestResults,
          action.oldName,
          trimmed
        ),
        stepSeedConfigs: rekeyRecord(
          state.stepSeedConfigs,
          action.oldName,
          trimmed
        ),
        liveStateByStep: rekeyRecord(
          state.liveStateByStep,
          action.oldName,
          trimmed
        ),
      };
    }
    case "switchMode": {
      if (action.next === state.mode) return state;

      if (action.next === "yaml") {
        // Visual -> YAML: preserve original source when clean so round-trips stay clean.
        const isCleanVisual =
          state.draftDocument === null ||
          documentsEqual(state.draftDocument, state.savedDocument);
        const nextSource = isCleanVisual
          ? state.savedSource
          : serializeWorkflowDocument(state.draftDocument!);
        return {
          ...state,
          mode: "yaml",
          draftSource: nextSource,
          modeSwitchError: null,
        };
      }

      // YAML -> Visual: reuse savedDocument when clean; otherwise parse draftSource.
      if (state.draftSource === state.savedSource && state.savedDocument !== null) {
        const nextDoc = cloneDocument(state.savedDocument);
        return {
          ...state,
          mode: "visual",
          draftDocument: nextDoc,
          selection: reconcileSelection(state.selection, nextDoc),
          modeSwitchError: null,
        };
      }

      const parsed = parseWorkflowSource(state.draftSource);
      if (!parsed.ok) {
        return {
          ...state,
          modeSwitchError: parsed.error,
        };
      }

      return {
        ...state,
        mode: "visual",
        draftDocument: parsed.document,
        selection: reconcileSelection(state.selection, parsed.document),
        modeSwitchError: null,
      };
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
