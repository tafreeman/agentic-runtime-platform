import { Pin, Plus } from "lucide-react";
import TierMark, { tierLevel } from "../../components/common/TierMark";
import WorkflowDAG from "../../components/dag/WorkflowDAG";
import type { deriveGraph } from "../../components/editor/documentModel";
import { Button } from "../../components/ui/button";
import type { EditorMode, Selection } from "../workflowEditor/editorState";
import { OVERLINE_CLASS, PANEL_CLASS } from "./styles";

/**
 * Capability-tier mark classes for a tier badge — the same scale as the DAG
 * step nodes and the workflow detail page: a numbered tier ("t2", "tier3",
 * "4") maps T0–T2 → low, T3 → mid, T4–T5 → high; named aliases fall back to
 * fast/haiku → low, sonnet → mid, smart/opus → high.
 */
function tierClass(tier: string | null | undefined): string {
  const t = (tier ?? "").toLowerCase();
  const digit = /(\d+)/.exec(t);
  if (digit) {
    const level = Number(digit[1]);
    if (level <= 2) return "border-el-tier-low text-el-tier-low";
    if (level === 3) return "border-el-tier-mid text-el-tier-mid";
    return "border-el-tier-high text-el-tier-high";
  }
  if (t.includes("fast") || t.includes("haiku")) {
    return "border-el-tier-low text-el-tier-low";
  }
  if (t.includes("smart") || t.includes("opus")) {
    return "border-el-tier-high text-el-tier-high";
  }
  if (t.includes("sonnet")) {
    return "border-el-tier-mid text-el-tier-mid";
  }
  return "border-el-divider text-el-muted";
}

export interface WorkflowEditorCanvasProps {
  graph: ReturnType<typeof deriveGraph>;
  mode: EditorMode;
  isReadOnly: boolean;
  selection: Selection;
  pinnedStepIds?: ReadonlySet<string>;
  onAddStep: () => void;
  onSelect: (selection: Selection) => void;
  onConnect: (source: string, target: string) => void;
}

export default function WorkflowEditorCanvas({
  graph,
  mode,
  isReadOnly,
  selection,
  pinnedStepIds,
  onAddStep,
  onSelect,
  onConnect,
}: Readonly<WorkflowEditorCanvasProps>) {
  return (
    <div className="flex min-w-0 flex-col gap-4">
      <div className={`flex min-h-[420px] flex-col p-3.5 ${PANEL_CLASS}`}>
        <div className="flex items-center justify-between gap-3">
          <span className={OVERLINE_CLASS}>
            Graph · click nodes and edges to configure · drag handles to connect
          </span>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={onAddStep}
            disabled={isReadOnly || mode !== "visual"}
            className="h-9"
          >
            <Plus aria-hidden="true" />
            add step
          </Button>
        </div>
        {/* Explicit height, not min-h/flex-1: WorkflowDAG's root is
            h-full and React Flow needs a measurable parent (#004).
            Percentage heights don't resolve against ancestors that
            only carry min-height, so the pane was 0px tall and the
            canvas rendered invisible. */}
        <div
          data-testid="editor-graph-pane"
          className="mt-2.5 h-[420px] overflow-hidden"
        >
          <WorkflowDAG
            dagNodes={graph.nodes}
            dagEdges={graph.edges}
            onNodeClick={(id) => onSelect({ kind: "node", id })}
            onEdgeClick={(id) => onSelect({ kind: "edge", id })}
            onConnect={mode === "visual" && !isReadOnly ? onConnect : undefined}
            selectedNodeId={selection?.kind === "node" ? selection.id : null}
            selectedEdgeId={selection?.kind === "edge" ? selection.id : null}
            pinnedStepIds={pinnedStepIds}
            showEdgeLabels
          />
        </div>
      </div>

      {/* step strip */}
      <div className={`p-3.5 ${PANEL_CLASS}`}>
        <span className={OVERLINE_CLASS}>Steps</span>
        <div className="mt-2.5 flex flex-wrap gap-1.5">
          {graph.nodes.length === 0 && (
            <div className="py-2 text-xs text-el-muted">no steps defined</div>
          )}
          {graph.nodes.map((node, index) => {
            const isSelected =
              selection?.kind === "node" && selection.id === node.id;
            return (
              <button
                type="button"
                key={node.id}
                onClick={() => onSelect({ kind: "node", id: node.id })}
                aria-pressed={isSelected}
                className={`flex min-h-9 items-center gap-2 rounded-md border px-2.5 py-1.5 text-left transition-colors focus-ring ${
                  isSelected
                    ? "border-el-accent-strong bg-el-subtle"
                    : "border-el-control-border bg-el-canvas hover:bg-el-hover"
                }`}
              >
                <span className="text-xs text-el-muted">{index + 1}</span>
                <span className="text-xs font-medium text-el-ink">
                  {node.id}
                </span>
                {pinnedStepIds?.has(node.id) && (
                  <span
                    data-testid={`step-strip-pinned-${node.id}`}
                    className="inline-flex items-center gap-0.5 rounded bg-el-info-soft px-1.5 py-px font-mono text-micro font-medium text-el-info"
                  >
                    <Pin aria-hidden="true" className="size-2.5" />
                    pinned
                  </span>
                )}
                {node.tier && (
                  <TierMark
                    tier={node.tier}
                    // Named aliases (fast/sonnet/opus) carry no digit;
                    // keep their text and the editor's alias tones.
                    label={tierLevel(node.tier) == null ? node.tier : undefined}
                    toneClass={tierClass(node.tier)}
                  />
                )}
              </button>
            );
          })}
        </div>
      </div>

      {/* connections strip */}
      <div className={`p-3.5 ${PANEL_CLASS}`}>
        <span className={OVERLINE_CLASS}>Connections</span>
        <div className="mt-2.5 flex flex-wrap gap-1.5">
          {graph.edges.length === 0 && (
            <div className="py-2 text-xs text-el-muted">
              no connections defined
            </div>
          )}
          {graph.edges.map((edge) => {
            const isSelected =
              selection?.kind === "edge" && selection.id === edge.id;
            return (
              <button
                type="button"
                key={edge.id}
                onClick={() => onSelect({ kind: "edge", id: edge.id })}
                aria-pressed={isSelected}
                className={`flex min-h-9 items-center gap-1.5 rounded-md border px-2.5 py-1.5 text-left transition-colors focus-ring ${
                  isSelected
                    ? "border-el-accent-strong bg-el-subtle"
                    : "border-el-control-border bg-el-canvas hover:bg-el-hover"
                }`}
              >
                <span className="text-xs font-medium text-el-ink">
                  {edge.source}
                </span>
                <span className="text-xs text-el-muted" aria-hidden="true">
                  →
                </span>
                <span className="sr-only"> to </span>
                <span className="text-xs font-medium text-el-ink">
                  {edge.target}
                </span>
              </button>
            );
          })}
        </div>
      </div>
    </div>
  );
}
