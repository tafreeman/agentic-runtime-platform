import type { Dispatch } from "react";
import { toast } from "sonner";
import {
  addDependency,
  addStep,
  computeStepDeletionImpact,
  patchStep,
  patchStepInput,
  patchStepOutput,
  removeDependency,
  removeStep,
  removeStepInput,
  removeStepOutput,
  renameStepInputKey,
  renameStepOutputKey,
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
  isReadOnly: boolean;
  selectedEdge: EdgeInfo | null;
  dispatch: Dispatch<EditorAction>;
}

export function useEditorStepActions({
  draftDocument,
  mode,
  selection,
  isReadOnly,
  selectedEdge,
  dispatch,
}: UseEditorStepActionsParams) {
  const setSelection = (next: Selection) =>
    dispatch({ type: "select", selection: next });

  const applyDocument = (next: RawDocument) => {
    dispatch({ type: "editDocument", document: next });
  };

  const handleModeSwitch = (nextMode: EditorMode) => {
    if (nextMode === mode) return;
    dispatch({ type: "switchMode", next: nextMode });
  };

  const handleAddStep = () => {
    if (!draftDocument || isReadOnly) return;
    const after = selection?.kind === "node" ? selection.id : null;
    const { document, name: newName } = addStep(draftDocument, after);
    applyDocument(document);
    setSelection({ kind: "node", id: newName });
  };

  const handleRenameStep = (newName: string) => {
    if (!draftDocument || isReadOnly || selection?.kind !== "node") return;
    dispatch({ type: "renameStep", oldName: selection.id, newName });
  };

  const handleDeleteStep = (stepName: string) => {
    if (!draftDocument || isReadOnly) return;
    const impact = computeStepDeletionImpact(draftDocument, stepName);
    applyDocument(removeStep(draftDocument, stepName));
    setSelection(null);
    if (impact.affectedSteps.length > 0) {
      const stepLabel = impact.affectedSteps.length === 1 ? "step" : "steps";
      const mappingPart =
        impact.totalScrubbedInputs > 0
          ? ` and removed ${impact.totalScrubbedInputs} input ${
              impact.totalScrubbedInputs === 1 ? "mapping" : "mappings"
            }`
          : "";
      toast.success(`Deleted step "${stepName}"`, {
        description: `Updated ${impact.affectedSteps.length} downstream ${stepLabel}${mappingPart}.`,
      });
    } else {
      toast.success(`Deleted step "${stepName}"`);
    }
  };

  const handleConnect = (source: string, target: string) => {
    if (!draftDocument || isReadOnly) return;
    applyDocument(addDependency(draftDocument, source, target));
    setSelection({ kind: "edge", id: `${source}->${target}` });
  };

  const handlePatchMapping = (inputKey: string, expression: string) => {
    if (!draftDocument || isReadOnly || !selectedEdge) return;
    applyDocument(
      patchStepInput(draftDocument, selectedEdge.target, inputKey, expression)
    );
  };

  const handleRemoveMapping = (inputKey: string) => {
    if (!draftDocument || isReadOnly || !selectedEdge) return;
    applyDocument(removeStepInput(draftDocument, selectedEdge.target, inputKey));
  };

  const handlePatchWhen = (when: string) => {
    if (!draftDocument || isReadOnly || !selectedEdge) return;
    applyDocument(
      patchStep(draftDocument, selectedEdge.target, {
        when: when || undefined,
      })
    );
  };

  const handleRemoveEdge = () => {
    if (!draftDocument || isReadOnly || !selectedEdge) return;
    applyDocument(
      removeDependency(draftDocument, selectedEdge.source, selectedEdge.target)
    );
    setSelection({ kind: "node", id: selectedEdge.target });
  };

  const handlePatchStep = (patch: RawStep) => {
    if (!draftDocument || isReadOnly || selection?.kind !== "node") return;
    applyDocument(patchStep(draftDocument, selection.id, patch));
  };

  const handlePatchStepInput = (inputKey: string, expression: string) => {
    if (!draftDocument || isReadOnly || selection?.kind !== "node") return;
    applyDocument(
      patchStepInput(draftDocument, selection.id, inputKey, expression)
    );
  };

  const handleRemoveStepInput = (inputKey: string) => {
    if (!draftDocument || isReadOnly || selection?.kind !== "node") return;
    applyDocument(removeStepInput(draftDocument, selection.id, inputKey));
  };

  const handleRenameStepInputKey = (
    oldKey: string,
    newKey: string,
    expression: string
  ) => {
    if (!draftDocument || isReadOnly || selection?.kind !== "node") return;
    applyDocument(
      renameStepInputKey(draftDocument, selection.id, oldKey, newKey, expression)
    );
  };

  const handlePatchStepOutput = (outputKey: string, value: string) => {
    if (!draftDocument || isReadOnly || selection?.kind !== "node") return;
    applyDocument(
      patchStepOutput(draftDocument, selection.id, outputKey, value)
    );
  };

  const handleRemoveStepOutput = (outputKey: string) => {
    if (!draftDocument || isReadOnly || selection?.kind !== "node") return;
    applyDocument(removeStepOutput(draftDocument, selection.id, outputKey));
  };

  const handleRenameStepOutputKey = (
    oldKey: string,
    newKey: string,
    value: string
  ) => {
    if (!draftDocument || isReadOnly || selection?.kind !== "node") return;
    applyDocument(
      renameStepOutputKey(draftDocument, selection.id, oldKey, newKey, value)
    );
  };

  const handleDeleteSelectedStep = () => {
    if (selection?.kind === "node") handleDeleteStep(selection.id);
  };

  const handleAddDependency = (source: string) => {
    if (!draftDocument || isReadOnly || selection?.kind !== "node") return;
    applyDocument(addDependency(draftDocument, source, selection.id));
  };

  const handleRemoveDependency = (source: string) => {
    if (!draftDocument || isReadOnly || selection?.kind !== "node") return;
    applyDocument(removeDependency(draftDocument, source, selection.id));
  };

  const handleEditSource = (source: string) => {
    if (isReadOnly) return;
    dispatch({ type: "editSource", source });
  };

  return {
    setSelection,
    handleModeSwitch,
    handleAddStep,
    handleRenameStep,
    handleConnect,
    handlePatchMapping,
    handleRemoveMapping,
    handlePatchWhen,
    handleRemoveEdge,
    handlePatchStep,
    handlePatchStepInput,
    handleRemoveStepInput,
    handleRenameStepInputKey,
    handlePatchStepOutput,
    handleRemoveStepOutput,
    handleRenameStepOutputKey,
    handleDeleteStep,
    handleDeleteSelectedStep,
    handleAddDependency,
    handleRemoveDependency,
    handleEditSource,
  };
}
