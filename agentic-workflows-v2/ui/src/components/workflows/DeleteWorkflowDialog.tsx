import { useEffect, useState, type RefObject } from "react";
import { AlertCircle, Loader2, Trash2 } from "lucide-react";
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "../ui/alert-dialog";
import { Button } from "../ui/button";
import { FieldError } from "../el/FieldError";
import { useDeleteWorkflow } from "../../hooks/useWorkflows";
import { formatApiError } from "../../lib/apiErrors";

export interface DeleteWorkflowDialogProps {
  workflowName: string | null;
  onClose: () => void;
  onDeleted?: (deletedName: string) => void;
  /** Gets focus back when the dialog closes, if it is still on the page. */
  returnFocusRef?: RefObject<HTMLElement | null>;
}

export default function DeleteWorkflowDialog({
  workflowName,
  onClose,
  onDeleted,
  returnFocusRef,
}: Readonly<DeleteWorkflowDialogProps>) {
  const deleteMutation = useDeleteWorkflow();
  const open = workflowName !== null;
  const [confirmationInput, setConfirmationInput] = useState("");
  const [submitError, setSubmitError] = useState<unknown>(null);

  useEffect(() => {
    if (open) {
      setConfirmationInput("");
      setSubmitError(null);
    }
  }, [open, workflowName]);

  const isConfirmed =
    workflowName !== null && confirmationInput.trim() === workflowName;
  const submitErrorMessage =
    submitError != null ? formatApiError(submitError) : null;

  const handleConfirmDelete = async () => {
    if (!workflowName || !isConfirmed) return;
    setSubmitError(null);
    try {
      await deleteMutation.mutateAsync(workflowName);
      onDeleted?.(workflowName);
      onClose();
    } catch (err) {
      setSubmitError(err);
    }
  };

  return (
    <AlertDialog
      open={open}
      onOpenChange={(nextOpen) => {
        if (!nextOpen && !deleteMutation.isPending) {
          onClose();
        }
      }}
    >
      <AlertDialogContent
        data-testid="delete-workflow-dialog"
        onCloseAutoFocus={(event) => {
          if (returnFocusRef?.current?.isConnected) {
            event.preventDefault();
            returnFocusRef.current.focus();
          }
        }}
      >
        <AlertDialogHeader>
          <AlertDialogTitle>Delete workflow</AlertDialogTitle>
          <AlertDialogDescription>
            This permanently removes the YAML definition for{" "}
            <span className="font-mono font-semibold text-el-ink">
              {workflowName}
            </span>{" "}
            from disk. Historical run logs associated with this workflow are
            preserved.
          </AlertDialogDescription>
        </AlertDialogHeader>

        <div className="space-y-3">
          <div>
            <label
              htmlFor="delete-workflow-confirm"
              className="mb-1.5 block text-xs font-medium text-el-ink"
            >
              Type{" "}
              <span className="font-mono font-semibold">{workflowName}</span> to
              confirm
            </label>
            <input
              id="delete-workflow-confirm"
              type="text"
              autoComplete="off"
              spellCheck={false}
              value={confirmationInput}
              onChange={(e) => {
                setConfirmationInput(e.target.value);
                if (submitError) setSubmitError(null);
              }}
              placeholder={workflowName ?? ""}
              className="focus-ring w-full rounded-md border border-el-control-border bg-el-surface px-3 py-2 font-mono text-[13px] text-el-ink placeholder:text-el-muted"
            />
          </div>

          <FieldError
            id="delete-workflow-error"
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
        </div>

        <AlertDialogFooter>
          <AlertDialogCancel
            disabled={deleteMutation.isPending}
            onClick={onClose}
          >
            Cancel
          </AlertDialogCancel>
          <Button
            type="button"
            variant="destructive"
            disabled={!isConfirmed || deleteMutation.isPending}
            onClick={() => void handleConfirmDelete()}
          >
            {deleteMutation.isPending ? (
              <Loader2 aria-hidden="true" className="size-4 animate-spin" />
            ) : (
              <Trash2 aria-hidden="true" className="size-3.5" />
            )}
            Delete workflow
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
