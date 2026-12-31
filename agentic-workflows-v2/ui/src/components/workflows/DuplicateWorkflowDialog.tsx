import {
  useEffect,
  useMemo,
  useState,
  type FormEvent,
  type RefObject,
} from "react";
import { useNavigate } from "react-router-dom";
import { AlertCircle, Copy, Loader2 } from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "../ui/dialog";
import { Button } from "../ui/button";
import { FieldError, useFieldError } from "../el/FieldError";
import type { RawDocument } from "../editor/documentModel";
import { parseWorkflowSource } from "../editor/yamlSync";
import {
  useCreateWorkflow,
  useDuplicateWorkflow,
} from "../../hooks/useWorkflows";
import { isWorkflowBuilderEnabled } from "../../config/featureFlags";
import { formatApiError } from "../../lib/apiErrors";
import type { EditorMode } from "../../pages/workflowEditor/editorState";
import {
  computeAvailableWorkflowName,
  validateWorkflowName,
} from "./CreateWorkflowDialog";

const EMPTY_EXISTING_NAMES: readonly string[] = [];

export type DuplicateSource = "draft" | "saved";

export interface DraftDuplicatePayload {
  mode: EditorMode;
  draftDocument: RawDocument | null;
  draftSource: string;
}

export interface DuplicateWorkflowDialogProps {
  sourceName: string | null;
  onClose: () => void;
  existingNames?: readonly string[];
  /** True when opened from a dirty workflow editor with unsaved edits. */
  isDirty?: boolean;
  /** Current editor draft used when duplicating the unsaved draft. */
  draft?: DraftDuplicatePayload;
  onDuplicated?: (newName: string, source: DuplicateSource) => void;
  /** Gets focus back when the dialog closes, if it is still on the page. */
  returnFocusRef?: RefObject<HTMLElement | null>;
}

export default function DuplicateWorkflowDialog({
  sourceName,
  onClose,
  existingNames = EMPTY_EXISTING_NAMES,
  isDirty = false,
  draft,
  onDuplicated,
  returnFocusRef,
}: Readonly<DuplicateWorkflowDialogProps>) {
  const navigate = useNavigate();
  const duplicateMutation = useDuplicateWorkflow();
  const createMutation = useCreateWorkflow();
  const open = sourceName !== null;
  const hasUnsavedDraft = isDirty && draft != null;
  const isPending = duplicateMutation.isPending || createMutation.isPending;

  const suggestedName = useMemo(
    () =>
      sourceName
        ? computeAvailableWorkflowName(existingNames, `${sourceName}_copy`)
        : "",
    [existingNames, sourceName],
  );

  const [newName, setNewName] = useState(suggestedName);
  const [selectedSource, setSelectedSource] =
    useState<DuplicateSource>("draft");
  const [submitError, setSubmitError] = useState<unknown>(null);

  useEffect(() => {
    if (open) {
      setNewName(suggestedName);
      setSelectedSource("draft");
      setSubmitError(null);
    }
  }, [open, suggestedName]);

  const nameError = useMemo(
    () => (open ? validateWorkflowName(newName.trim(), existingNames) : null),
    [open, newName, existingNames],
  );

  const submitErrorMessage =
    submitError != null ? formatApiError(submitError) : null;
  const fieldError = useFieldError(submitErrorMessage, {
    describedBy:
      nameError != null
        ? "duplicate-workflow-name-error duplicate-workflow-name-help"
        : "duplicate-workflow-name-help",
  });

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const trimmedName = newName.trim();
    if (!sourceName || !trimmedName || nameError != null) {
      return;
    }

    setSubmitError(null);
    const effectiveSource: DuplicateSource = hasUnsavedDraft
      ? selectedSource
      : "saved";

    try {
      let createdName: string;
      if (effectiveSource === "draft" && draft) {
        if (draft.mode === "yaml") {
          const parsed = parseWorkflowSource(draft.draftSource);
          if (!parsed.ok) {
            setSubmitError(new Error(parsed.error));
            return;
          }
          const created = await createMutation.mutateAsync({
            name: trimmedName,
            yaml_text: draft.draftSource,
          });
          createdName = created.name;
        } else if (draft.draftDocument != null) {
          const created = await createMutation.mutateAsync({
            name: trimmedName,
            document: draft.draftDocument,
          });
          createdName = created.name;
        } else {
          const parsed = parseWorkflowSource(draft.draftSource);
          if (!parsed.ok) {
            setSubmitError(new Error(parsed.error));
            return;
          }
          const created = await createMutation.mutateAsync({
            name: trimmedName,
            yaml_text: draft.draftSource,
          });
          createdName = created.name;
        }
      } else {
        const created = await duplicateMutation.mutateAsync({
          sourceName,
          request: { name: trimmedName },
        });
        createdName = created.name;
      }

      onClose();
      if (onDuplicated) {
        onDuplicated(createdName, effectiveSource);
      } else {
        const encodedName = encodeURIComponent(createdName);
        const destination = isWorkflowBuilderEnabled()
          ? `/workflows/${encodedName}/edit`
          : `/workflows/${encodedName}`;
        navigate(destination);
      }
    } catch (err) {
      setSubmitError(err);
    }
  };

  const submitLabel = hasUnsavedDraft
    ? selectedSource === "draft"
      ? "Create copy from draft"
      : "Create copy from saved"
    : "Duplicate workflow";

  return (
    <Dialog
      open={open}
      onOpenChange={(nextOpen) => {
        if (!nextOpen && !isPending) {
          onClose();
        }
      }}
    >
      <DialogContent
        data-testid="duplicate-workflow-dialog"
        onCloseAutoFocus={(event) => {
          if (returnFocusRef?.current?.isConnected) {
            event.preventDefault();
            returnFocusRef.current.focus();
          }
        }}
        className={hasUnsavedDraft ? "sm:max-w-[540px]" : "sm:max-w-md"}
      >
        <DialogHeader>
          <DialogTitle>Duplicate workflow</DialogTitle>
          <DialogDescription>
            Create an independent copy of{" "}
            <span className="font-mono font-medium text-el-ink">
              {sourceName}
            </span>{" "}
            under a new workflow name.
          </DialogDescription>
        </DialogHeader>

        <form
          id="duplicate-workflow-form"
          noValidate
          onSubmit={(e) => void handleSubmit(e)}
          className="space-y-5"
        >
          <div>
            <label
              htmlFor="duplicate-workflow-name"
              className="mb-1.5 block text-[11px] font-semibold tracking-[0.02em] text-el-ink"
            >
              New workflow name
            </label>
            <input
              id="duplicate-workflow-name"
              name="newName"
              type="text"
              required
              autoComplete="off"
              spellCheck={false}
              value={newName}
              onChange={(e) => {
                setNewName(e.target.value);
                if (submitError) setSubmitError(null);
              }}
              placeholder={suggestedName}
              {...fieldError.controlProps}
              aria-invalid={
                nameError != null || fieldError.hasError || undefined
              }
              className="focus-ring w-full rounded-md border border-el-control-border bg-el-surface px-3 py-2 font-mono text-[13px] text-el-ink placeholder:text-el-muted aria-invalid:border-el-danger"
            />
            <p
              id="duplicate-workflow-name-help"
              className="mt-1.5 text-xs text-el-muted"
            >
              Letters, numbers, underscores, hyphens, and dots only.
            </p>
            <FieldError
              id="duplicate-workflow-name-error"
              message={nameError}
              className="mt-1 text-xs text-el-danger"
            />
          </div>

          {hasUnsavedDraft && (
            <fieldset className="space-y-2.5">
              <legend className="text-[11px] font-semibold tracking-[0.02em] text-el-ink">
                Version to copy
              </legend>
              <div className="space-y-2.5">
                <label
                  className={`flex cursor-pointer items-start gap-3 rounded-lg border p-3.5 transition-colors ${
                    selectedSource === "draft"
                      ? "border-2 border-el-info bg-el-info-soft/40"
                      : "border-el-control-border bg-el-surface hover:bg-el-hover"
                  }`}
                >
                  <input
                    type="radio"
                    name="duplicateSource"
                    value="draft"
                    checked={selectedSource === "draft"}
                    onChange={() => {
                      setSelectedSource("draft");
                      if (submitError) setSubmitError(null);
                    }}
                    className="mt-0.5 size-4 accent-el-info"
                  />
                  <span className="min-w-0">
                    <span className="block text-sm font-semibold text-el-ink">
                      Current draft (includes unsaved edits)
                    </span>
                    <span className="mt-0.5 block text-xs text-el-muted">
                      Saves your unsaved changes into the new copy and leaves{" "}
                      <span className="font-mono text-el-ink">
                        {sourceName}
                      </span>{" "}
                      unchanged.
                    </span>
                  </span>
                </label>

                <label
                  className={`flex cursor-pointer items-start gap-3 rounded-lg border p-3.5 transition-colors ${
                    selectedSource === "saved"
                      ? "border-2 border-el-info bg-el-info-soft/40"
                      : "border-el-control-border bg-el-surface hover:bg-el-hover"
                  }`}
                >
                  <input
                    type="radio"
                    name="duplicateSource"
                    value="saved"
                    checked={selectedSource === "saved"}
                    onChange={() => {
                      setSelectedSource("saved");
                      if (submitError) setSubmitError(null);
                    }}
                    className="mt-0.5 size-4 accent-el-info"
                  />
                  <span className="min-w-0">
                    <span className="block text-sm font-semibold text-el-ink">
                      Last saved version on disk
                    </span>
                    <span className="mt-0.5 block text-xs text-el-muted">
                      Copies the last saved file and keeps your unsaved edits
                      open here.
                    </span>
                  </span>
                </label>
              </div>
            </fieldset>
          )}

          <FieldError
            id={fieldError.errorId}
            as="div"
            className="flex items-start gap-2 rounded-md border border-el-danger-control-border bg-el-danger-soft px-3 py-2 text-xs text-el-danger"
          >
            {submitErrorMessage ? (
              <>
                <AlertCircle
                  aria-hidden="true"
                  className="mt-0.5 size-4 shrink-0"
                />
                <span>{submitErrorMessage}</span>
              </>
            ) : null}
          </FieldError>
        </form>

        <DialogFooter>
          <Button
            type="button"
            variant="outline"
            onClick={onClose}
            disabled={isPending}
          >
            Cancel
          </Button>
          <Button
            type="submit"
            form="duplicate-workflow-form"
            disabled={
              !sourceName ||
              !newName.trim() ||
              nameError != null ||
              isPending
            }
          >
            {isPending ? (
              <Loader2 aria-hidden="true" className="size-4 animate-spin" />
            ) : !hasUnsavedDraft ? (
              <Copy aria-hidden="true" className="size-3.5" />
            ) : null}
            {submitLabel}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
