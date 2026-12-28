import { useState, type Dispatch } from "react";
import {
  addDependency,
  addStep,
  patchStep,
  patchStepInput,
  removeDependency,
  removeStep,
  type EdgeInfo,
  type RawDocument,
  type RawStep,
} from "../../components/editor/documentModel";
import type {
  EditorAction,
  EditorMode,
  Selection,
} from "../workflowEditor/editorState";

export interface UseEditorStepActionsParams {
  draftDocument: RawDocument | null;
  mode: EditorMode;
  selection: Selection;
  isDirty: boolean;
  isReadOnly: boolean;
  selectedEdge: EdgeInfo | null;
  dispatch: Dispatch<EditorAction>;
}

export function useEditorStepActions({
  draftDocument,
  mode,
  selection,
  isDirty,
  isReadOnly,
  selectedEdge,
  dispatch,
}: UseEditorStepActionsParams) {
  const [pendingModeSwitch, setPendingModeSwitch] = useState<EditorMode | null>(
    null
  );

  const setSelection = (next: Selection) =>
    dispatch({ type: "select", selection: next });

  const applyDocument = (next: RawDocument) => {
    dispatch({ type: "editDocument", document: next });
  };

  const handleModeSwitch = (nextMode: EditorMode) => {
    if (nextMode === mode) return;
    if (isDirty) {
      setPendingModeSwitch(nextMode);
      return;
    }
    dispatch({ type: "switchMode", next: nextMode, discard: false });
  };

  const confirmModeSwitch = () => {
    if (!pendingModeSwitch) return;
    const nextMode = pendingModeSwitch;
    setPendingModeSwitch(null);
    dispatch({ type: "switchMode", next: nextMode, discard: true });
  };

  const cancelModeSwitch = () => {
    setPendingModeSwitch(null);
  };

  const handleAddStep = () => {
    if (!draftDocument || isReadOnly) return;
    const after = selection?.kind === "node" ? selection.id : null;
    const { document, name: newName } = addStep(draftDocument, after);
    applyDocument(document);
    setSelection({ kind: "node", id: newName });
  };

  const handleDeleteStep = (stepName: string) => {
    if (!draftDocument || isReadOnly) return;
    applyDocument(removeStep(draftDocument, stepName));
    setSelection(null);
  };

  const handleConnect = (source: string, target: string) => {
    if (!draftDocument || isReadOnly) return;
    applyDocument(addDependency(draftDocument, source, target));
    setSelection({ kind: "edge", id: `${source}->${target}` });
  };

  const handlePatchMapping = (inputKey: string, expression: string) => {
    if (!draftDocument || !selectedEdge) return;
    applyDocument(
      patchStepInput(draftDocument, selectedEdge.target, inputKey, expression)
    );
  };

  const handlePatchWhen = (when: string) => {
    if (!draftDocument || !selectedEdge) return;
    applyDocument(
      patchStep(draftDocument, selectedEdge.target, {
        when: when || undefined,
      })
    );
  };

  const handleRemoveEdge = () => {
    if (!draftDocument || !selectedEdge) return;
    applyDocument(
      removeDependency(draftDocument, selectedEdge.source, selectedEdge.target)
    );
    setSelection({ kind: "node", id: selectedEdge.target });
  };

  const handlePatchStep = (patch: RawStep) => {
    if (!draftDocument || selection?.kind !== "node") return;
    applyDocument(patchStep(draftDocument, selection.id, patch));
  };

  const handleDeleteSelectedStep = () => {
    if (selection?.kind === "node") handleDeleteStep(selection.id);
  };

  const handleAddDependency = (source: string) => {
    if (!draftDocument || selection?.kind !== "node") return;
    applyDocument(addDependency(draftDocument, source, selection.id));
  };

  const handleRemoveDependency = (source: string) => {
    if (!draftDocument || selection?.kind !== "node") return;
    applyDocument(removeDependency(draftDocument, source, selection.id));
  };

  const handleEditSource = (source: string) => {
    dispatch({ type: "editSource", source });
  };

  return {
    pendingModeSwitch,
    confirmModeSwitch,
    cancelModeSwitch,
    setSelection,
    handleModeSwitch,
    handleAddStep,
    handleConnect,
    handlePatchMapping,
    handlePatchWhen,
    handleRemoveEdge,
    handlePatchStep,
    handleDeleteSelectedStep,
    handleAddDependency,
    handleRemoveDependency,
    handleEditSource,
  };
}
