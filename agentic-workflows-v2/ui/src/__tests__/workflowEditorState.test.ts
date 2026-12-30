import { describe, expect, it } from "vitest";
import {
  editorReducer,
  initialEditorState,
  type EditorState,
} from "../pages/workflowEditor/editorState";
import type { WorkflowEditorDocument } from "../api/types";

function workflow(
  over: Partial<WorkflowEditorDocument> = {}
): WorkflowEditorDocument {
  return {
    name: "wf",
    description: "",
    source: "name: wf\n",
    nodes: [{ id: "a", agent: "x", description: "", depends_on: [], tier: null }],
    edges: [],
    document: { name: "wf", steps: [{ name: "a" }] },
    ...over,
  } as WorkflowEditorDocument;
}

describe("editorReducer", () => {
  it("loaded seeds drafts, clones the document and selects the first node", () => {
    const wf = workflow({ updated_at: "t0" });
    const s = editorReducer(initialEditorState, { type: "loaded", data: wf });
    expect(s.selection).toEqual({ kind: "node", id: "a" });
    expect(s.draftDocument).toEqual(wf.document);
    expect(s.draftDocument).not.toBe(wf.document);
    expect(s.savedDocument).not.toBe(s.draftDocument);
    expect(s.draftSource).toBe("name: wf\n");
    expect(s.lastSavedAt).toBe("t0");
  });

  it("loaded keeps an existing selection and tolerates missing data", () => {
    const kept: EditorState = {
      ...initialEditorState,
      selection: { kind: "edge", id: "a->b" },
    };
    expect(
      editorReducer(kept, { type: "loaded", data: workflow() }).selection
    ).toEqual({ kind: "edge", id: "a->b" });
    const s = editorReducer(initialEditorState, {
      type: "loaded",
      data: workflow({ nodes: [], document: null, updated_at: null }),
    });
    expect(s.selection).toBeNull();
    expect(s.draftDocument).toBeNull();
    expect(s.lastSavedAt).toBeNull();
  });

  it("saved falls back to the supplied clock when the server omits updated_at", () => {
    const s = editorReducer(
      { ...initialEditorState, issues: [{ level: "error", message: "x" }] },
      { type: "saved", workflow: workflow(), now: "now" }
    );
    expect(s.lastSavedAt).toBe("now");
    expect(s.issues).toEqual([]);
  });

  it("validated, select and edit actions replace single fields", () => {
    let s = editorReducer(initialEditorState, {
      type: "validated",
      issues: [{ level: "warning", message: "w" }],
    });
    expect(s.issues).toHaveLength(1);
    s = editorReducer(s, { type: "select", selection: { kind: "node", id: "z" } });
    expect(s.selection).toEqual({ kind: "node", id: "z" });
    s = editorReducer(s, { type: "editSource", source: "x" });
    expect(s.draftSource).toBe("x");
    const doc = { name: "n" };
    s = editorReducer(s, { type: "editDocument", document: doc });
    expect(s.draftDocument).toBe(doc);
  });

  it("switchMode discards only the abandoned mode's draft when asked", () => {
    const base: EditorState = {
      ...initialEditorState,
      draftDocument: { name: "edited" },
      savedDocument: { name: "saved" },
      draftSource: "edited",
      savedSource: "saved",
    };
    const keep = editorReducer(base, { type: "switchMode", next: "yaml", discard: false });
    expect(keep.mode).toBe("yaml");
    expect(keep.draftDocument).toEqual({ name: "edited" });

    const fromVisual = editorReducer(base, { type: "switchMode", next: "yaml", discard: true });
    expect(fromVisual.draftDocument).toEqual({ name: "saved" });
    expect(fromVisual.draftSource).toBe("edited");

    const fromYaml = editorReducer(
      { ...base, mode: "yaml" },
      { type: "switchMode", next: "visual", discard: true }
    );
    expect(fromYaml.draftSource).toBe("saved");
    expect(fromYaml.draftDocument).toEqual({ name: "edited" });

    const noSaved = editorReducer(
      { ...base, savedDocument: null },
      { type: "switchMode", next: "yaml", discard: true }
    );
    expect(noSaved.draftDocument).toBeNull();
  });

  it("loaded preserves dirty visual drafts on refetch and tracks hasRemoteUpdate", () => {
    const initial = editorReducer(initialEditorState, {
      type: "loaded",
      data: workflow({ updated_at: "t0" }),
    });
    const editedDoc = { name: "wf", steps: [{ name: "a" }, { name: "local_step" }] };
    const dirty = editorReducer(initial, { type: "editDocument", document: editedDoc });

    // Refetch with identical server content keeps draft and does not flag a remote update.
    const sameRefetch = editorReducer(dirty, {
      type: "loaded",
      data: workflow({ updated_at: "t0" }),
    });
    expect(sameRefetch.draftDocument).toEqual(editedDoc);
    expect(sameRefetch.hasRemoteUpdate).toBe(false);

    // Refetch with changed server content keeps draft, updates baseline, and sets hasRemoteUpdate.
    const remoteWf = workflow({
      source: "name: wf\n# updated on server\n",
      document: { name: "wf", steps: [{ name: "a" }, { name: "server_step" }] },
      updated_at: "t1",
    });
    const changedRefetch = editorReducer(sameRefetch, {
      type: "loaded",
      data: remoteWf,
    });
    expect(changedRefetch.draftDocument).toEqual(editedDoc);
    expect(changedRefetch.draftSource).toBe("name: wf\n");
    expect(changedRefetch.savedDocument).toEqual(remoteWf.document);
    expect(changedRefetch.savedSource).toBe(remoteWf.source);
    expect(changedRefetch.lastSavedAt).toBe("t1");
    expect(changedRefetch.hasRemoteUpdate).toBe(true);

    // Subsequent identical refetch keeps hasRemoteUpdate true until adopted.
    const repeatRefetch = editorReducer(changedRefetch, {
      type: "loaded",
      data: remoteWf,
    });
    expect(repeatRefetch.hasRemoteUpdate).toBe(true);

    // Adopting the remote update replaces drafts with latest baseline and clears the flag.
    const adopted = editorReducer(repeatRefetch, { type: "adoptRemote" });
    expect(adopted.draftDocument).toEqual(remoteWf.document);
    expect(adopted.draftDocument).not.toBe(adopted.savedDocument);
    expect(adopted.draftSource).toBe(remoteWf.source);
    expect(adopted.hasRemoteUpdate).toBe(false);
  });

  it("loaded preserves dirty YAML drafts on refetch and flags remote changes", () => {
    const initial = editorReducer(initialEditorState, {
      type: "loaded",
      data: workflow({ updated_at: "t0" }),
    });
    const yamlMode = editorReducer(initial, {
      type: "switchMode",
      next: "yaml",
      discard: false,
    });
    const dirtyYaml = editorReducer(yamlMode, {
      type: "editSource",
      source: "name: wf\n# local yaml edit\n",
    });

    const remoteWf = workflow({
      source: "name: wf\n# remote yaml edit\n",
      updated_at: "t2",
    });
    const refetched = editorReducer(dirtyYaml, {
      type: "loaded",
      data: remoteWf,
    });

    expect(refetched.draftSource).toBe("name: wf\n# local yaml edit\n");
    expect(refetched.savedSource).toBe("name: wf\n# remote yaml edit\n");
    expect(refetched.hasRemoteUpdate).toBe(true);
  });

  it("patches per-step seed configs and updates live replay state without losing them on selection or edits", () => {
    let s = editorReducer(initialEditorState, {
      type: "patchStepSeedConfig",
      stepName: "parse_diff",
      patch: {
        seedMode: "manual_json",
        evaluateWhen: false,
        selectedRunFilename: "run-1.json",
        seedJsonText: '{"raw_patch": "diff"}',
        hasManualEdit: true,
      },
    });
    expect(s.stepSeedConfigs.parse_diff).toEqual({
      seedMode: "manual_json",
      outputView: "diff",
      selectedRunFilename: "run-1.json",
      evaluateWhen: false,
      seedJsonText: '{"raw_patch": "diff"}',
      hasManualEdit: true,
    });

    s = editorReducer(s, {
      type: "updateStepLiveState",
      stepName: "parse_diff",
      updater: (prev) => ({
        ...prev,
        isRunning: true,
        liveStatus: "running",
        streamLog: [
          ...prev.streamLog,
          { id: "start-0", label: "Started parse_diff", tone: "info" },
        ],
      }),
    });
    expect(s.liveStateByStep.parse_diff?.isRunning).toBe(true);
    expect(s.liveStateByStep.parse_diff?.streamLog).toHaveLength(1);

    // Selecting another step or editing the document preserves per-step test state.
    s = editorReducer(s, {
      type: "select",
      selection: { kind: "node", id: "analyze" },
    });
    s = editorReducer(s, {
      type: "editDocument",
      document: { name: "wf", steps: [{ name: "parse_diff" }] },
    });
    expect(s.stepSeedConfigs.parse_diff?.seedJsonText).toBe('{"raw_patch": "diff"}');
    expect(s.liveStateByStep.parse_diff?.isRunning).toBe(true);
  });
});
