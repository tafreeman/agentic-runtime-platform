import { useState } from "react";
import { ArrowRight, Unlink } from "lucide-react";
import { Button } from "../ui/button";
import type { EdgeInfo } from "./documentModel";

const FIELD_LABEL_CLASS =
  "mb-1.5 block text-xs font-medium text-el-muted";

// focus-ring: the 2px --el-focus outline replaces the old 50%-tint ring.
const INPUT_CLASS =
  "w-full rounded-md border border-el-control-border bg-el-raised px-2.5 py-1.5 font-mono text-xs text-el-ink placeholder:text-el-muted focus-ring";

export interface EdgeInspectorProps {
  edge: EdgeInfo;
  readOnly: boolean;
  /** Update or add one target-step input mapping expression. */
  onPatchMapping: (inputKey: string, expression: string) => void;
  /** Remove one target-step input mapping. */
  onRemoveMapping: (inputKey: string) => void;
  /** Update the target step's `when` condition. */
  onPatchWhen: (when: string) => void;
  /** Remove the dependency this edge represents. */
  onRemoveEdge: () => void;
}

/**
 * Inspector for a selected DAG edge: shows exactly what flows from source to
 * target (the target's input expressions referencing the source step), lets
 * the user add/edit/remove those expressions and the target's condition, and
 * can sever the dependency entirely.
 */
export default function EdgeInspector({
  edge,
  readOnly,
  onPatchMapping,
  onRemoveMapping,
  onPatchWhen,
  onRemoveEdge,
}: Readonly<EdgeInspectorProps>) {
  const [isAdding, setIsAdding] = useState(false);
  const [newKey, setNewKey] = useState("");
  const [newExpression, setNewExpression] = useState("");
  const [expressionTouched, setExpressionTouched] = useState(false);

  const defaultExpressionFor = (key: string) =>
    `\${steps.${edge.source}.outputs.${key.trim() || "result"}}`;

  const openAddForm = () => {
    setNewKey("");
    setNewExpression(defaultExpressionFor(""));
    setExpressionTouched(false);
    setIsAdding(true);
  };

  const handleNewKeyChange = (value: string) => {
    setNewKey(value);
    if (!expressionTouched) {
      setNewExpression(defaultExpressionFor(value));
    }
  };

  const handleConfirmAdd = () => {
    const trimmedKey = newKey.trim();
    const trimmedExpr = newExpression.trim();
    if (!trimmedKey || !trimmedExpr || readOnly) return;
    onPatchMapping(trimmedKey, trimmedExpr);
    setIsAdding(false);
    setNewKey("");
    setNewExpression("");
    setExpressionTouched(false);
  };

  return (
    <div className="rounded-md border border-el-divider bg-el-canvas p-4">
      <div className="flex items-center justify-between gap-3">
        <div className="flex min-w-0 items-center gap-2 font-mono text-xs text-el-ink">
          <span className="truncate font-semibold">{edge.source}</span>
          <ArrowRight
            aria-hidden="true"
            className="h-3.5 w-3.5 flex-none text-el-muted"
          />
          <span className="truncate font-semibold">{edge.target}</span>
        </div>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={onRemoveEdge}
          disabled={readOnly}
          className="h-9 text-el-danger hover:text-el-danger"
        >
          <Unlink aria-hidden="true" />
          remove edge
        </Button>
      </div>
      <p className="mt-1 text-xs text-el-muted">
        dependency edge — {edge.target} runs after {edge.source}
      </p>

      <div className="mt-4">
        <div className="mb-1.5 flex items-center justify-between gap-2">
          <span className="text-xs font-medium text-el-muted">
            Data flowing along this edge
          </span>
          <button
            type="button"
            onClick={openAddForm}
            disabled={readOnly}
            className="inline-flex min-h-8 items-center rounded-md border border-el-control-border bg-el-raised px-2 py-1 text-xs font-medium text-el-info transition-colors hover:bg-el-hover disabled:cursor-not-allowed disabled:opacity-50 focus-ring"
          >
            + add mapping
          </button>
        </div>
        {edge.mappings.length === 0 && !isAdding && (
          <p className="text-xs text-el-muted">
            ordering-only dependency — {edge.target} reads no outputs from{" "}
            {edge.source}
          </p>
        )}
        <div className="space-y-2">
          {edge.mappings.map((mapping) => (
            <div key={mapping.key}>
              <label
                className="mb-1 block text-xs text-el-secondary"
                htmlFor={`mapping-${edge.source}-${edge.target}-${mapping.key}`}
              >
                {mapping.key}
              </label>
              <div className="flex items-center gap-2">
                <input
                  id={`mapping-${edge.source}-${edge.target}-${mapping.key}`}
                  type="text"
                  value={mapping.expression}
                  onChange={(event) =>
                    onPatchMapping(mapping.key, event.target.value)
                  }
                  disabled={readOnly}
                  className={`${INPUT_CLASS} flex-1`}
                />
                <button
                  type="button"
                  onClick={() => onRemoveMapping(mapping.key)}
                  disabled={readOnly}
                  aria-label={`Remove mapping ${mapping.key}`}
                  className="inline-flex h-8 w-8 flex-none items-center justify-center rounded-md text-sm text-el-muted transition-colors hover:bg-el-hover hover:text-el-danger disabled:cursor-not-allowed disabled:opacity-50 focus-ring"
                >
                  ×
                </button>
              </div>
            </div>
          ))}
          {isAdding && (
            <div className="space-y-2 rounded-md border border-el-divider bg-el-surface p-2.5">
              <div className="flex items-center gap-2">
                <input
                  type="text"
                  value={newKey}
                  onChange={(event) => handleNewKeyChange(event.target.value)}
                  disabled={readOnly}
                  placeholder="target_input_key"
                  aria-label="Mapping input key"
                  className={`${INPUT_CLASS} w-1/3 min-w-0`}
                />
                <input
                  type="text"
                  value={newExpression}
                  onChange={(event) => {
                    setExpressionTouched(true);
                    setNewExpression(event.target.value);
                  }}
                  disabled={readOnly}
                  placeholder={defaultExpressionFor("key")}
                  aria-label="Mapping expression"
                  className={`${INPUT_CLASS} min-w-0 flex-1`}
                />
              </div>
              <div className="flex items-center justify-end gap-2">
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={() => setIsAdding(false)}
                  className="h-8 text-xs"
                >
                  Cancel
                </Button>
                <Button
                  type="button"
                  size="sm"
                  onClick={handleConfirmAdd}
                  disabled={readOnly || !newKey.trim() || !newExpression.trim()}
                  className="h-8 text-xs"
                >
                  Add
                </Button>
              </div>
            </div>
          )}
        </div>
      </div>

      <div className="mt-4">
        <label
          className={FIELD_LABEL_CLASS}
          htmlFor={`edge-when-${edge.source}-${edge.target}`}
        >
          Target condition (when)
        </label>
        <input
          id={`edge-when-${edge.source}-${edge.target}`}
          type="text"
          value={edge.when ?? ""}
          onChange={(event) => onPatchWhen(event.target.value)}
          disabled={readOnly}
          placeholder="always runs"
          className={INPUT_CLASS}
        />
      </div>
    </div>
  );
}
