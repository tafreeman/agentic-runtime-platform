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
});
