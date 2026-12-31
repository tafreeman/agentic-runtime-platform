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
import { useDuplicateWorkflow } from "../../hooks/useWorkflows";
import { isWorkflowBuilderEnabled } from "../../config/featureFlags";
import { formatApiError } from "../../lib/apiErrors";
import {
  computeAvailableWorkflowName,
  validateWorkflowName,
} from "./CreateWorkflowDialog";

const EMPTY_EXISTING_NAMES: readonly string[] = [];

export interface DuplicateWorkflowDialogProps {
  sourceName: string | null;
  onClose: () => void;
  existingNames?: readonly string[];
  onDuplicated?: (newName: string) => void;
  /** Gets focus back when the dialog closes, if it is still on the page. */
  returnFocusRef?: RefObject<HTMLElement | null>;
}

export default function DuplicateWorkflowDialog({
  sourceName,
  onClose,
  existingNames = EMPTY_EXISTING_NAMES,
  onDuplicated,
  returnFocusRef,
}: Readonly<DuplicateWorkflowDialogProps>) {
  const navigate = useNavigate();
  const duplicateMutation = useDuplicateWorkflow();
  const open = sourceName !== null;

  const suggestedName = useMemo(
    () =>
      sourceName
        ? computeAvailableWorkflowName(existingNames, `${sourceName}_copy`)
        : "",
    [existingNames, sourceName],
  );

  const [newName, setNewName] = useState(suggestedName);
  const [submitError, setSubmitError] = useState<unknown>(null);

  useEffect(() => {
    if (open) {
      setNewName(suggestedName);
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
    try {
      const created = await duplicateMutation.mutateAsync({
        sourceName,
        request: { name: trimmedName },
      });
      onClose();
      if (onDuplicated) {
        onDuplicated(created.name);
      } else {
        const encodedName = encodeURIComponent(created.name);
        const destination = isWorkflowBuilderEnabled()
          ? `/workflows/${encodedName}/edit`
          : `/workflows/${encodedName}`;
        navigate(destination);
      }
    } catch (err) {
      setSubmitError(err);
    }
  };

  return (
    <Dialog
      open={open}
      onOpenChange={(nextOpen) => {
        if (!nextOpen && !duplicateMutation.isPending) {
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
        className="sm:max-w-md"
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
          className="space-y-4"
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
            disabled={duplicateMutation.isPending}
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
              duplicateMutation.isPending
            }
          >
            {duplicateMutation.isPending ? (
              <Loader2 aria-hidden="true" className="size-4 animate-spin" />
            ) : (
              <Copy aria-hidden="true" className="size-3.5" />
            )}
            Duplicate workflow
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
