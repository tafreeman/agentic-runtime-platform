import { describe, expect, it } from "vitest";
import {
  editorReducer,
  initialEditorState,
  isEditorDirty,
  type EditorState,
} from "../pages/workflowEditor/editorState";
import {
  formatBlockingBannerMessage,
  formatWarningCount,
  getValidationBadge,
  summarizeValidationIssues,
} from "../pages/workflow-editor/styles";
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

  it("switchMode syncs Visual <-> YAML losslessly and keeps clean round-trips clean", () => {
    const wf = workflow({
      source: "# comment\nname: wf\nsteps:\n  - name: a\n",
      document: { name: "wf", steps: [{ name: "a" }] },
    });
    const clean = editorReducer(initialEditorState, { type: "loaded", data: wf });
    expect(isEditorDirty(clean)).toBe(false);

    // Clean round-trip Visual -> YAML -> Visual stays clean and preserves source.
    const cleanYaml = editorReducer(clean, { type: "switchMode", next: "yaml" });
    expect(cleanYaml.mode).toBe("yaml");
    expect(cleanYaml.draftSource).toBe(wf.source);
    expect(isEditorDirty(cleanYaml)).toBe(false);

    const backToVisual = editorReducer(cleanYaml, {
      type: "switchMode",
      next: "visual",
    });
    expect(backToVisual.mode).toBe("visual");
    expect(isEditorDirty(backToVisual)).toBe(false);

    // Dirty Visual -> YAML serializes draftDocument into draftSource and stays dirty.
    const dirtyVisual = editorReducer(clean, {
      type: "editDocument",
      document: { name: "wf", steps: [{ name: "a", description: "updated" }] },
    });
    const syncedYaml = editorReducer(dirtyVisual, {
      type: "switchMode",
      next: "yaml",
    });
    expect(syncedYaml.mode).toBe("yaml");
    expect(syncedYaml.draftSource).toContain("description: updated");
    expect(isEditorDirty(syncedYaml)).toBe(true);

    // Dirty YAML -> Visual parses draftSource back into draftDocument and stays dirty.
    const editedYaml = editorReducer(syncedYaml, {
      type: "editSource",
      source: "name: wf\nsteps:\n  - name: a\n    description: from yaml\n",
    });
    const syncedVisual = editorReducer(editedYaml, {
      type: "switchMode",
      next: "visual",
    });
    expect(syncedVisual.mode).toBe("visual");
    expect(syncedVisual.modeSwitchError).toBeNull();
    expect(
      (syncedVisual.draftDocument?.steps as Array<Record<string, unknown>>)[0]
        ?.description
    ).toBe("from yaml");
    expect(isEditorDirty(syncedVisual)).toBe(true);
  });

  it("switchMode blocks YAML -> Visual on invalid YAML or non-mapping root with inline error", () => {
    const clean = editorReducer(initialEditorState, {
      type: "loaded",
      data: workflow(),
    });
    const yamlMode = editorReducer(clean, { type: "switchMode", next: "yaml" });

    const invalidSyntax = editorReducer(yamlMode, {
      type: "editSource",
      source: "name: wf\nsteps:\n  - [unclosed",
    });
    const blockedSyntax = editorReducer(invalidSyntax, {
      type: "switchMode",
      next: "visual",
    });
    expect(blockedSyntax.mode).toBe("yaml");
    expect(blockedSyntax.modeSwitchError).toMatch(/Invalid YAML/i);

    const nonMapping = editorReducer(yamlMode, {
      type: "editSource",
      source: "- just\n- a list\n",
    });
    const blockedList = editorReducer(nonMapping, {
      type: "switchMode",
      next: "visual",
    });
    expect(blockedList.mode).toBe("yaml");
    expect(blockedList.modeSwitchError).toMatch(/mapping object/i);
  });

  it("renameStep updates node/edge selection and re-keys pinnedOutputs and lastStepTestResults", () => {
    let state = editorReducer(initialEditorState, {
      type: "loaded",
      data: workflow({
        nodes: [
          { id: "a", agent: "x", description: "", depends_on: [], tier: null },
          { id: "b", agent: "y", description: "", depends_on: ["a"], tier: null },
        ],
        document: {
          name: "wf",
          steps: [
            { name: "a", depends_on: [], inputs: {}, outputs: { out: "out_ctx" } },
            {
              name: "b",
              depends_on: ["a"],
              inputs: { x: "${steps.a.outputs.out}" },
              outputs: {},
            },
          ],
        },
      }),
    });
    state = editorReducer(state, {
      type: "pinStepOutput",
      stepName: "a",
      outputs: { out: "hello" },
    });
    state = editorReducer(state, {
      type: "recordStepTestResult",
      stepName: "a",
      result: {
        step_name: "a",
        status: "completed",
        outputs: { out: "hello" },
        duration_ms: 12,
      } as never,
    });

    // Renaming while node "a" is selected updates node selection & re-keys maps.
    const renamedNode = editorReducer(state, {
      type: "renameStep",
      oldName: "a",
      newName: "extract",
    });
    expect(renamedNode.selection).toEqual({ kind: "node", id: "extract" });
    expect(renamedNode.pinnedOutputs).toEqual({ extract: { out: "hello" } });
    expect(Object.keys(renamedNode.lastStepTestResults)).toEqual(["extract"]);

    // Renaming while edge "extract->b" is selected updates the edge selection ID.
    const edgeSelected = editorReducer(renamedNode, {
      type: "select",
      selection: { kind: "edge", id: "extract->b" },
    });
    const renamedEdgeTarget = editorReducer(edgeSelected, {
      type: "renameStep",
      oldName: "b",
      newName: "summarize",
    });
    expect(renamedEdgeTarget.selection).toEqual({
      kind: "edge",
      id: "extract->summarize",
    });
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

  it("loaded replaces a dirty draft when another workflow opens, even without a document name", () => {
    let s = editorReducer(initialEditorState, {
      type: "loaded",
      data: workflow({ document: { steps: [{ name: "a" }] } }),
    });
    s = editorReducer(s, {
      type: "editDocument",
      document: { description: "unsaved", steps: [{ name: "a" }] },
    });
    expect(isEditorDirty(s)).toBe(true);

    const copy = workflow({
      name: "wf_copy",
      document: { name: "wf_copy", steps: [{ name: "a" }] },
    });
    s = editorReducer(s, { type: "loaded", data: copy });

    expect(isEditorDirty(s)).toBe(false);
    expect(s.draftDocument).toEqual(copy.document);
    expect(s.hasRemoteUpdate).toBe(false);
  });

  it("loaded preserves dirty YAML drafts on refetch and flags remote changes", () => {
    const initial = editorReducer(initialEditorState, {
      type: "loaded",
      data: workflow({ updated_at: "t0" }),
    });
    const yamlMode = editorReducer(initial, {
      type: "switchMode",
      next: "yaml",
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

  it("tracks all five validation lifecycle transitions and resets on load, adoptRemote, and save", () => {
    const wf = workflow({ updated_at: "t0" });
    let s = editorReducer(initialEditorState, { type: "loaded", data: wf });
    expect(s.validationStatus).toBe("unvalidated");
    expect(s.lastValidatedAt).toBeNull();

    // Editing before ever validating keeps validationStatus unvalidated.
    s = editorReducer(s, {
      type: "editDocument",
      document: { name: "wf", steps: [{ name: "a", description: "draft" }] },
    });
    expect(s.validationStatus).toBe("unvalidated");

    // 1. Clean pass -> valid with timestamp.
    s = editorReducer(s, {
      type: "validated",
      issues: [],
      validatedAt: "2026-12-31T10:00:00Z",
    });
    expect(s.validationStatus).toBe("valid");
    expect(s.lastValidatedAt).toBe("2026-12-31T10:00:00Z");

    // Editing document transitions valid -> stale and preserves lastValidatedAt.
    s = editorReducer(s, {
      type: "editDocument",
      document: { name: "wf", steps: [{ name: "a", description: "edited" }] },
    });
    expect(s.validationStatus).toBe("stale");
    expect(s.lastValidatedAt).toBe("2026-12-31T10:00:00Z");

    // 2. Warnings only -> warnings.
    s = editorReducer(s, {
      type: "validated",
      issues: [
        { level: "warning", message: "unused output" },
        { level: "warning", message: "fallback model" },
      ],
      validatedAt: "2026-12-31T10:01:00Z",
    });
    expect(s.validationStatus).toBe("warnings");
    expect(s.issues).toHaveLength(2);

    // Editing source transitions warnings -> stale while retaining prior issues.
    s = editorReducer(s, { type: "editSource", source: "name: wf\n# edit\n" });
    expect(s.validationStatus).toBe("stale");
    expect(s.issues).toHaveLength(2);

    // 3. Mixed errors and warnings -> invalid.
    s = editorReducer(s, {
      type: "validated",
      issues: [
        { level: "error", message: "missing prompt" },
        { level: "warning", message: "fallback model" },
      ],
      validatedAt: "2026-12-31T10:02:00Z",
    });
    expect(s.validationStatus).toBe("invalid");
    expect(s.issues).toHaveLength(2);

    // Renaming a step transitions invalid -> stale while retaining prior issues.
    s = editorReducer(s, {
      type: "renameStep",
      oldName: "a",
      newName: "ingest",
    });
    expect(s.validationStatus).toBe("stale");
    expect(s.issues).toHaveLength(2);

    // Adopting remote update resets validation state to unvalidated.
    const adopted = editorReducer(s, { type: "adoptRemote" });
    expect(adopted.validationStatus).toBe("unvalidated");
    expect(adopted.issues).toEqual([]);
    expect(adopted.lastValidatedAt).toBeNull();

    // Saving resets validation state to unvalidated.
    const saved = editorReducer(s, {
      type: "saved",
      workflow: wf,
      now: "2026-12-31T10:05:00Z",
    });
    expect(saved.validationStatus).toBe("unvalidated");
    expect(saved.issues).toEqual([]);
    expect(saved.lastValidatedAt).toBeNull();

    // Loading a clean workflow resets validation state to unvalidated.
    const revalidated = editorReducer(saved, {
      type: "validated",
      issues: [],
      validatedAt: "2026-12-31T10:06:00Z",
    });
    expect(revalidated.validationStatus).toBe("valid");
    const reloaded = editorReducer(revalidated, { type: "loaded", data: wf });
    expect(reloaded.validationStatus).toBe("unvalidated");
    expect(reloaded.lastValidatedAt).toBeNull();
  });
});

describe("validation summary and badge formatting", () => {
  it("separates blocking errors from warnings and formats all five lifecycle badges", () => {
    const mixed = [
      { level: "error" as const, message: "missing prompt" },
      { level: "warning" as const, message: "unused output" },
      { level: "warning" as const, message: "fallback model" },
    ];
    const summary = summarizeValidationIssues(mixed);
    expect(summary).toEqual({ errorCount: 1, warningCount: 2, totalCount: 3 });
    expect(formatWarningCount(1)).toBe("1 warning");
    expect(formatWarningCount(2)).toBe("2 warnings");
    expect(formatBlockingBannerMessage(summary)).toBe(
      "Validation found 1 blocking error and 2 warnings."
    );
    expect(
      formatBlockingBannerMessage({ errorCount: 1, warningCount: 0, totalCount: 1 })
    ).toBe("Validation found 1 blocking error.");
    expect(
      formatBlockingBannerMessage({ errorCount: 0, warningCount: 2, totalCount: 2 })
    ).toBeNull();

    expect(getValidationBadge([], "unvalidated")).toMatchObject({
      status: "unvalidated",
      text: "not validated",
      textClass: "text-el-muted",
      dotClass: "bg-el-neutral",
      pillClass: "",
    });
    expect(getValidationBadge([], "valid")).toMatchObject({
      status: "valid",
      text: "valid",
      textClass: "text-el-success",
      dotClass: "bg-el-success",
      pillClass: "bg-el-success-soft",
    });
    expect(
      getValidationBadge(
        [
          { level: "warning", message: "w1" },
          { level: "warning", message: "w2" },
        ],
        "warnings"
      )
    ).toMatchObject({
      status: "warnings",
      text: "2 warnings",
      textClass: "text-el-warning",
      dotClass: "bg-el-warning",
      pillClass: "bg-el-warning-soft",
      errorCount: 0,
      warningCount: 2,
    });
    expect(getValidationBadge(mixed, "invalid")).toMatchObject({
      status: "invalid",
      text: "1 blocking · 2 warnings",
      textClass: "text-el-danger",
      dotClass: "bg-el-danger",
      pillClass: "bg-el-danger-soft",
      errorCount: 1,
      warningCount: 2,
    });
    expect(getValidationBadge(mixed, "stale")).toMatchObject({
      status: "stale",
      text: "outdated",
      textClass: "text-el-warning",
      dotClass: "bg-el-warning",
      pillClass: "bg-el-warning-soft",
      errorCount: 1,
      warningCount: 2,
    });
  });
});
