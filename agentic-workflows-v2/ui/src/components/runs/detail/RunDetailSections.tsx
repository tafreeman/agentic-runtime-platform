import type { ReactNode } from "react";
import type { UseQueryResult } from "@tanstack/react-query";
import type {
  DAGResponse,
  EvaluationResult,
  RunRoutingProvenance,
  WorkflowEditorDocument,
} from "../../../api/types";
import type { StepState } from "../../../hooks/useWorkflowStream";
import WorkflowDAG from "../../dag/WorkflowDAG";
import BAsciiBar from "../../common/BAsciiBar";
import StatusBadge from "../../common/StatusBadge";
import TierMark from "../../common/TierMark";
import InlineError from "../../states/InlineError";
import { ScrollableRegion } from "../../ui/scrollable-region";
import type { EvalTone } from "./runDetailModel";

/**
 * Evaluation scorecard colors by tone. `bar` is BAsciiBar's semantic color
 * prop (el-success / el-warning / el-danger).
 */
export const EVAL_TONE: Record<
  EvalTone,
  { text: string; bar: "success" | "warning" | "danger" }
> = {
  pass: { text: "text-el-success", bar: "success" },
  review: { text: "text-el-warning", bar: "warning" },
  fail: { text: "text-el-danger", bar: "danger" },
};

/**
 * Hairline detail section: a sentence-case sans title over its content. One
 * box per section (no card nested in a card).
 */
export function DetailCard({
  title,
  children,
}: Readonly<{ title: string; children: ReactNode }>) {
  return (
    <section className="overflow-hidden rounded-lg border border-el-divider bg-el-surface">
      <h2 className="m-0 border-b border-el-divider px-3 py-2 font-sans text-xs font-semibold text-el-ink">
        {title}
      </h2>
      {children}
    </section>
  );
}

export function RoutingProvenanceCard({
  routing,
}: Readonly<{ routing: RunRoutingProvenance }>) {
  return (
    <DetailCard title="Routing provenance">
      <div className="space-y-4 p-4 text-xs">
        <dl className="grid gap-x-5 gap-y-2 sm:grid-cols-2">
          <div>
            <dt className="text-el-muted">Policy source</dt>
            <dd className="mt-0.5 font-semibold text-el-ink">{routing.source}</dd>
          </div>
          <div>
            <dt className="text-el-muted">Selected pack</dt>
            <dd className="mt-0.5 font-mono text-el-secondary">
              {routing.pack
                ? `${routing.pack.id}@${routing.pack.version}`
                : "built-in routing"}
            </dd>
          </div>
          {routing.requested_model_override && (
            <div className="sm:col-span-2">
              <dt className="text-el-muted">Direct override</dt>
              <dd className="mt-0.5 font-mono text-el-secondary">{routing.requested_model_override}</dd>
            </div>
          )}
        </dl>
        {routing.resolved_steps.length > 0 && (
          <div className="relative overflow-x-auto border-t border-el-divider-soft pt-3">
            <table className="w-full text-left">
              <thead className="text-micro font-semibold uppercase tracking-[0.8px] text-el-muted">
                <tr><th className="pb-2 pr-4">Step</th><th className="pb-2 pr-4">Tier</th><th className="pb-2 pr-4">Provider</th><th className="pb-2">Resolved model</th></tr>
              </thead>
              <tbody className="font-mono text-micro text-el-secondary">
                {routing.resolved_steps.map((step, index) => (
                  <tr key={`${step.step}-${index}`} className="border-t border-el-divider-soft">
                    <td className="py-2 pr-4">{step.step}</td>
                    <td className="py-2 pr-4">
                      {step.tier == null ? "—" : <TierMark tier={step.tier} />}
                    </td>
                    <td className="py-2 pr-4">{step.provider ?? "—"}</td>
                    <td className="py-2">{step.model ?? "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </DetailCard>
  );
}

export function EvaluationSummaryCard({
  evalData,
  evalPct,
  evalTone,
}: Readonly<{
  evalData: EvaluationResult;
  evalPct: number;
  evalTone: { text: string; bar: "success" | "warning" | "danger" };
}>) {
  return (
    <section className="rounded-lg border border-el-divider bg-el-surface p-[18px]">
      <div className="flex items-center justify-between gap-2">
        <h2 className="m-0 font-sans text-xs font-semibold text-el-ink">Evaluation</h2>
        <StatusBadge status={evalData.passed ? "passed" : "failed"} />
      </div>
      <div className="mt-3 flex items-end gap-3.5">
        <div className="flex flex-col items-center">
          <div
            className={`font-display text-[42px] font-semibold leading-[0.9] ${evalTone.text}`}
          >
            {evalData.grade}
          </div>
          <div className="mt-1 text-micro text-el-muted">Grade</div>
        </div>
        <div className="pb-1 text-micro text-el-secondary">
          Weighted score{" "}
          <span className="font-semibold tabular-nums text-el-ink">
            {evalData.weighted_score.toFixed(1)}
          </span>{" "}
          / 100
        </div>
      </div>
      <div className="mt-3">
        <BAsciiBar value={evalPct} color={evalTone.bar} />
      </div>
    </section>
  );
}

/** Workflow YAML tab body; the query is fetched lazily by the panel. */
export function YamlTabBody({
  workflowName,
  yamlQuery,
}: Readonly<{
  workflowName: string;
  yamlQuery: UseQueryResult<WorkflowEditorDocument>;
}>) {
  return (
    <div className="flex-1 overflow-y-auto p-3">
      <DetailCard title={`${workflowName}.yaml`}>
        {yamlQuery.isLoading ? (
          <div className="p-4 text-xs text-el-muted">
            Loading workflow YAML…
          </div>
        ) : yamlQuery.isError ? (
          <div className="p-4">
            <InlineError
              message="Couldn't load the workflow YAML."
              error={yamlQuery.error}
              onRetry={() => void yamlQuery.refetch()}
            />
          </div>
        ) : yamlQuery.data?.source ? (
          <ScrollableRegion
            as="pre"
            aria-label={`${workflowName} workflow YAML`}
            className="overflow-x-auto whitespace-pre p-4 font-mono text-micro leading-relaxed text-el-secondary"
          >
            {yamlQuery.data.source}
          </ScrollableRegion>
        ) : (
          <div className="p-4 text-xs text-el-muted">
            Workflow YAML unavailable
          </div>
        )}
      </DetailCard>
    </div>
  );
}

export function DagPane({
  layout,
  dag,
  dagLoading,
  dagError,
  dagErrorValue,
  stepStates,
  edgeCounts,
  kickbackEdges,
  onNodeClick,
}: Readonly<{
  layout: "aside" | "page";
  dag: DAGResponse | undefined;
  dagLoading: boolean;
  dagError: boolean;
  dagErrorValue: unknown;
  stepStates: Map<string, StepState>;
  edgeCounts: Map<string, number>;
  kickbackEdges: Set<string>;
  onNodeClick: (step: string) => void;
}>) {
  return (
    <div className={layout === "page" ? "h-[520px]" : "h-[320px]"}>
      {dag ? (
        <WorkflowDAG
          dagNodes={dag.nodes}
          dagEdges={dag.edges}
          stepStates={stepStates}
          edgeCounts={edgeCounts}
          kickbackEdges={kickbackEdges}
          onNodeClick={onNodeClick}
        />
      ) : dagLoading ? (
        <div className="flex h-full items-center justify-center text-xs text-el-muted">
          Loading graph…
        </div>
      ) : dagError ? (
        <div className="flex h-full items-center justify-center p-4">
          <InlineError
            className="w-full"
            message="Couldn't load the workflow DAG."
            error={dagErrorValue}
          />
        </div>
      ) : (
        <div className="flex h-full items-center justify-center text-xs text-el-muted">
          Graph unavailable
        </div>
      )}
    </div>
  );
}
