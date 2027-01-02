import { useId } from "react";
import { GitBranch } from "lucide-react";
import type { ModelPackRef } from "../../../api/types";
import { useWorkflows } from "../../../hooks/useWorkflows";
import { Button } from "../../ui/button";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "../../ui/select";

interface PackBindingsProps {
  workflow: string;
  onWorkflowChange: (value: string) => void;
  bindings: Record<string, ModelPackRef> | undefined;
  selectedArchived: boolean;
  dirty: boolean;
  nextVersion: number;
  apiDown: boolean;
  describedBy?: string;
  clearPending: boolean;
  onBind: () => void;
  onClearBinding: (workflowName: string) => void;
}

export function PackBindings({
  workflow,
  onWorkflowChange,
  bindings,
  selectedArchived,
  dirty,
  nextVersion,
  apiDown,
  describedBy,
  clearPending,
  onBind,
  onClearBinding,
}: PackBindingsProps) {
  const dirtyHintId = useId();
  const bindDescribedBy =
    [describedBy, dirty ? dirtyHintId : undefined].filter(Boolean).join(" ") ||
    undefined;
  const workflowsQuery = useWorkflows();
  const workflows = workflowsQuery.data ?? [];
  const isLoading = workflowsQuery.isLoading;
  const isUnavailable = apiDown || workflowsQuery.isError;
  const isEmpty = !isLoading && !isUnavailable && workflows.length === 0;
  const hasValidSelection = workflow.length > 0 && workflows.includes(workflow);
  const selectorDisabled =
    isLoading || isUnavailable || isEmpty || selectedArchived || apiDown;

  let placeholder = "Select a workflow";
  if (isLoading) {
    placeholder = "Loading workflows…";
  } else if (isUnavailable) {
    placeholder = "Workflows unavailable";
  } else if (isEmpty) {
    placeholder = "No workflows available";
  }

  const entries = bindings ? Object.entries(bindings) : [];

  return (
    <section aria-labelledby="binding-title">
      <div className="flex items-center gap-2">
        <GitBranch className="h-4 w-4 text-el-muted" aria-hidden="true" />
        <h3
          id="binding-title"
          className="text-[15px] font-semibold text-el-ink"
        >
          Workflow binding
        </h3>
      </div>
      <p className="mt-2 text-xs leading-5 text-el-muted">
        Bind this exact version to a workflow. A run-level selection can still
        override it.
      </p>
      <div className="mt-3 flex max-w-xl gap-2">
        <Select
          value={hasValidSelection ? workflow : ""}
          onValueChange={onWorkflowChange}
          disabled={selectorDisabled}
        >
          <SelectTrigger
            aria-label="Workflow name"
            className="w-full"
            aria-describedby={describedBy}
          >
            <SelectValue placeholder={placeholder} />
          </SelectTrigger>
          <SelectContent position="popper">
            {workflows.map((name) => (
              <SelectItem key={name} value={name}>
                {name}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <Button
          variant="outline"
          onClick={onBind}
          disabled={
            !hasValidSelection ||
            selectedArchived ||
            dirty ||
            apiDown ||
            isLoading ||
            isUnavailable
          }
          aria-describedby={bindDescribedBy}
        >
          Bind
        </Button>
      </div>
      {dirty && (
        <p id={dirtyHintId} className="mt-2 text-xs text-el-muted">
          Save as version {nextVersion} before binding unsaved edits to a
          workflow.
        </p>
      )}
      {isLoading && (
        <p className="mt-2 text-xs text-el-muted" role="status">
          Loading workflow catalog…
        </p>
      )}
      {workflowsQuery.isError && !apiDown && (
        <div className="mt-2 flex items-center gap-2 text-xs text-el-muted" role="status">
          <span>Couldn&apos;t load workflows from the catalog.</span>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => void workflowsQuery.refetch()}
          >
            Retry
          </Button>
        </div>
      )}
      {isEmpty && (
        <p className="mt-2 text-xs text-el-muted" role="status">
          No workflows available in the catalog yet.
        </p>
      )}
      {entries.length > 0 && (
        <dl className="mt-4 grid gap-2 text-xs sm:grid-cols-2">
          {entries.map(([name, ref]) => (
            <div
              key={name}
              className="flex items-center justify-between gap-3 border-b border-el-divider-soft py-2"
            >
              <dt className="text-el-secondary">{name}</dt>
              <dd className="flex items-center gap-2">
                <span className="font-mono text-el-muted">
                  {ref.id}@{ref.version}
                </span>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  aria-label={`Remove ${name} binding`}
                  onClick={() => onClearBinding(name)}
                  disabled={clearPending || apiDown}
                  aria-describedby={describedBy}
                >
                  Remove
                </Button>
              </dd>
            </div>
          ))}
        </dl>
      )}
    </section>
  );
}
