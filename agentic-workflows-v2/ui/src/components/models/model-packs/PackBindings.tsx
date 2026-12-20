import { GitBranch } from "lucide-react";
import type { ModelPackRef } from "../../../api/types";
import { Button } from "../../ui/button";
import { Input } from "../../ui/input";

interface PackBindingsProps {
  workflow: string;
  onWorkflowChange: (value: string) => void;
  bindings: Record<string, ModelPackRef> | undefined;
  selectedArchived: boolean;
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
  apiDown,
  describedBy,
  clearPending,
  onBind,
  onClearBinding,
}: PackBindingsProps) {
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
        <Input
          aria-label="Workflow name"
          placeholder="code-review"
          value={workflow}
          onChange={(event) => onWorkflowChange(event.target.value)}
        />
        <Button
          variant="outline"
          onClick={onBind}
          disabled={!workflow.trim() || selectedArchived || apiDown}
          aria-describedby={describedBy}
        >
          Bind
        </Button>
      </div>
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
