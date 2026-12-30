import type { RefObject } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import {
  activateModelPack,
  archiveModelPack,
  bindModelPack,
  clearModelPackBinding,
  createModelPack,
  deactivateModelPack,
  duplicateModelPack,
  exportModelPack,
  getModelPackDependencies,
  importModelPack,
  validateModelPack,
  versionModelPack,
} from "../../../api/client";
import type {
  ModelPack,
  ModelPackCreateRequest,
  ModelPackUpdateRequest,
  ModelPackValidationResponse,
} from "../../../api/types";
import { formatApiError } from "../../../lib/apiErrors";
import { draftToUpdate, type PackDraft } from "../pack-builder/packDraft";
import { downloadJson, refKey, toastFailure, type EditorState } from "./packUtils";

export type PackAction =
  | "validate"
  | "activate"
  | "deactivate"
  | "archive"
  | "export";

export interface DuplicatePackInput {
  newId: string;
  name?: string;
}

interface UseModelPackActionsOptions {
  selected: ModelPack | null;
  editor: EditorState;
  draft: PackDraft;
  workflow: string;
  importRef: RefObject<HTMLInputElement | null>;
  onSelectPack: (pack: ModelPack) => void;
  onCreateSuccess: () => void;
  onDuplicateSuccess?: () => void;
  onWorkflowBound: () => void;
  onValidation: (result: ModelPackValidationResponse) => void;
  onFormError: (error: string | null) => void;
  onArchiveDone: () => void;
}

const ACTION_SUCCESS_MESSAGES: Record<
  Exclude<PackAction, "validate" | "export">,
  string
> = {
  activate: "Global pack activated",
  deactivate: "Global activation cleared",
  archive: "Pack archived",
};

async function runArchiveAction(ref: { id: string; version: number }) {
  const dependencies = await getModelPackDependencies(ref);
  if (dependencies.globally_active || dependencies.workflows.length > 0) {
    const usedBy = dependencies.globally_active
      ? "the global default"
      : dependencies.workflows.join(", ");
    throw new Error(`Pack is still used by ${usedBy}.`);
  }
  return archiveModelPack(ref);
}

async function runPackAction(action: PackAction, selected: ModelPack | null) {
  if (action === "deactivate") return deactivateModelPack();
  if (!selected) throw new Error("Select a model pack.");
  const ref = { id: selected.id, version: selected.version };
  if (action === "validate") return validateModelPack(ref);
  if (action === "activate") return activateModelPack(ref);
  if (action === "export") return exportModelPack(ref);
  return runArchiveAction(ref);
}

export function useModelPackActions({
  selected,
  editor,
  draft,
  workflow,
  importRef,
  onSelectPack,
  onCreateSuccess,
  onDuplicateSuccess,
  onWorkflowBound,
  onValidation,
  onFormError,
  onArchiveDone,
}: UseModelPackActionsOptions) {
  const queryClient = useQueryClient();

  const refresh = async () => {
    await queryClient.invalidateQueries({ queryKey: ["model-packs"] });
  };

  const selectAfterRefresh = async (pack: ModelPack) => {
    await refresh();
    onSelectPack(pack);
  };

  const createMutation = useMutation({
    mutationFn: createModelPack,
    onSuccess: async (pack) => {
      toast.success(`Created ${pack.name} v${pack.version}`);
      onCreateSuccess();
      await selectAfterRefresh(pack);
    },
    onError: toastFailure,
  });

  const versionMutation = useMutation({
    mutationFn: ({
      packId,
      update,
    }: {
      packId: string;
      update: ModelPackUpdateRequest;
    }) => versionModelPack(packId, update),
    onSuccess: async (pack) => {
      toast.success(`Saved immutable version ${pack.version}`);
      await selectAfterRefresh(pack);
    },
    onError: (error) => onFormError(formatApiError(error)),
  });

  const saveNewVersion = () => {
    if (!selected) return;
    onFormError(null);
    versionMutation.mutate({
      packId: selected.id,
      update: {
        name: editor.name.trim(),
        description: editor.description.trim(),
        ...draftToUpdate(draft),
      },
    });
  };

  const actionMutation = useMutation({
    mutationFn: (action: PackAction) => runPackAction(action, selected),
    onSuccess: async (result, action) => {
      if (action === "validate" && "valid" in result) {
        onValidation(result);
        toast[result.valid ? "success" : "error"](
          result.valid ? "Pack validation passed" : "Pack validation failed",
        );
        return;
      }
      if (action === "export" && "schema_version" in result) {
        downloadJson(
          `${result.pack.id}-v${result.pack.version}.model-pack.json`,
          result,
        );
        return;
      }
      toast.success(
        ACTION_SUCCESS_MESSAGES[
          action as Exclude<PackAction, "validate" | "export">
        ],
      );
      onArchiveDone();
      await refresh();
    },
    onError: toastFailure,
  });

  const bindMutation = useMutation({
    mutationFn: async () => {
      if (!selected || !workflow.trim()) {
        throw new Error("Enter a workflow name.");
      }
      return bindModelPack(
        { id: selected.id, version: selected.version },
        workflow.trim(),
      );
    },
    onSuccess: async () => {
      toast.success(`Bound pack to ${workflow.trim()}`);
      onWorkflowBound();
      await refresh();
    },
    onError: toastFailure,
  });

  const clearBindingMutation = useMutation({
    mutationFn: clearModelPackBinding,
    onSuccess: async (_result, workflowName) => {
      toast.success(`Removed ${workflowName} binding`);
      await refresh();
    },
    onError: toastFailure,
  });

  const duplicateMutation = useMutation({
    mutationFn: async ({ newId, name }: DuplicatePackInput) => {
      if (!selected) throw new Error("Select a model pack.");
      const id = newId.trim();
      if (!id) throw new Error("Pack ID is required.");
      const resolvedName = name?.trim() || `${selected.name} copy`;
      return duplicateModelPack(
        { id: selected.id, version: selected.version },
        { new_id: id, name: resolvedName },
      );
    },
    onSuccess: async (pack) => {
      toast.success(`Duplicated as ${pack.id}`);
      onDuplicateSuccess?.();
      await selectAfterRefresh(pack);
    },
    onError: toastFailure,
  });

  const handleImport = async (file: File | undefined) => {
    if (!file) return;
    try {
      const document = JSON.parse(await file.text()) as {
        schema_version: 1;
        pack: ModelPackCreateRequest;
      };
      const pack = await importModelPack(document);
      toast.success(`Imported ${pack.name}`);
      await selectAfterRefresh(pack);
    } catch (error) {
      toastFailure(error instanceof Error ? error : new Error("Import failed"));
    } finally {
      if (importRef.current) importRef.current.value = "";
    }
  };

  return {
    createMutation,
    versionMutation,
    actionMutation,
    bindMutation,
    clearBindingMutation,
    duplicateMutation,
    saveNewVersion,
    handleImport,
  };
}

export { refKey };
