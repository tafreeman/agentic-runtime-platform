import { AlertTriangle } from "lucide-react";
import type { StepDeletionImpact } from "../../components/editor/documentModel";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "../../components/ui/alert-dialog";

export interface DeleteStepDialogProps {
  impact: StepDeletionImpact | null;
  onCancel: () => void;
  onConfirm: (stepName: string) => void;
}

function formatImpactDetails(
  removesDependency: boolean,
  scrubbedCount: number
): string {
  const parts: string[] = [];
  if (removesDependency) {
    parts.push("removes dependency");
  }
  if (scrubbedCount > 0) {
    const label = scrubbedCount === 1 ? "input mapping" : "input mappings";
    parts.push(
      removesDependency
        ? `${scrubbedCount} ${label}`
        : `removes ${scrubbedCount} ${label}`
    );
  }
  return parts.join(" and ");
}

export function DeleteStepDialog({
  impact,
  onCancel,
  onConfirm,
}: Readonly<DeleteStepDialogProps>) {
  const open = impact !== null;
  const hasAffected = (impact?.affectedSteps.length ?? 0) > 0;

  return (
    <AlertDialog
      open={open}
      onOpenChange={(nextOpen) => {
        if (!nextOpen) onCancel();
      }}
    >
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>
            Delete step{" "}
            <code className="rounded bg-el-subtle px-1.5 py-0.5 font-mono text-base text-el-ink">
              {impact?.stepName}
            </code>
            ?
          </AlertDialogTitle>
          <AlertDialogDescription>
            {hasAffected
              ? "Deleting this step removes it from the workflow and updates downstream references:"
              : "Deleting this step removes it from the workflow. No downstream steps reference it."}
          </AlertDialogDescription>
        </AlertDialogHeader>

        {impact && hasAffected && (
          <div className="rounded-md border border-el-danger/30 bg-el-danger-soft p-3 text-xs text-el-danger">
            <ul className="space-y-2">
              {impact.affectedSteps.map((item) => (
                <li key={item.stepName} className="flex items-start gap-2">
                  <AlertTriangle
                    aria-hidden="true"
                    className="mt-0.5 size-4 flex-none"
                  />
                  <span>
                    <code className="font-mono font-semibold">
                      {item.stepName}
                    </code>{" "}
                    —{" "}
                    {formatImpactDetails(
                      item.removesDependency,
                      item.scrubbedInputs.length
                    )}
                    {item.scrubbedInputs.length > 0 && (
                      <>
                        {" ("}
                        {item.scrubbedInputs.map((mapping, idx) => (
                          <span key={mapping.key}>
                            {idx > 0 && ", "}
                            <code className="font-mono">
                              {mapping.expression}
                            </code>
                          </span>
                        ))}
                        {")"}
                      </>
                    )}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        )}

        <AlertDialogFooter>
          <AlertDialogCancel onClick={onCancel}>Cancel</AlertDialogCancel>
          <AlertDialogAction
            variant="destructive"
            onClick={() => {
              if (impact) onConfirm(impact.stepName);
            }}
          >
            Delete step
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
