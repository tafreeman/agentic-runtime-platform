import { useMemo, useState } from "react";
import { CircleAlert, GitBranch, RotateCcw } from "lucide-react";
import type { StepResult } from "../../api/types";
import StatusBadge from "../common/StatusBadge";
import TierMark from "../common/TierMark";
import DurationDisplay from "../common/DurationDisplay";
import JsonViewer from "../common/JsonViewer";
import NoData from "../states/NoData";
import { Button } from "../ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "../ui/tabs";

type DetailTab = "output" | "input" | "metadata";

export interface StepForkabilityInfo {
  readonly forkable: boolean;
  readonly reason?: string | null;
  readonly source?: string;
}

interface RunDetailStepsProps {
  steps: StepResult[];
  selectedStep: string | null;
  onSelectStep: (stepName: string) => void;
  /** Opens the checkpoint-backed ReRunSheet for a failed step. */
  onResumeFromStep?: (stepName: string) => void;
  /** True when an active checkpoint exists for failed-step resume. */
  resumeAvailable?: boolean;
  /** Plain-text explanation when failed-step resume is unavailable. */
  resumeDisabledReason?: string | null;
  /** Opens the time-travel fork sheet starting from the given step. */
  onForkFromStep?: (stepName: string) => void;
  /** Per-step forkability metadata from GET /api/runs/{run_id}/checkpoints. */
  stepForkability?: ReadonlyMap<string, StepForkabilityInfo>;
}

export default function RunDetailSteps({
  steps,
  selectedStep,
  onSelectStep,
  onResumeFromStep,
  resumeAvailable = false,
  resumeDisabledReason,
  onForkFromStep,
  stepForkability,
}: RunDetailStepsProps) {
  const [activeTab, setActiveTab] = useState<DetailTab>("output");
  const selected = useMemo(() => {
    return (
      steps.find((step) => step.step_name === selectedStep) ??
      steps[0] ??
      null
    );
  }, [steps, selectedStep]);

  if (!selected) {
    return (
      <div className="py-6 text-center text-xs text-el-muted">
        No steps recorded
      </div>
    );
  }

  const selectedForkInfo = stepForkability?.get(selected.step_name);
  const selectedForkable = selectedForkInfo ? selectedForkInfo.forkable : true;
  const selectedForkTitle = selectedForkable
    ? `Fork a new run starting from ${selected.step_name}`
    : (selectedForkInfo?.reason ?? `Step ${selected.step_name} is not forkable`);

  return (
    <div className="space-y-3">
      <div className="space-y-1">
        {steps.map((step) => {
          const active = step.step_name === selected.step_name;
          const forkInfo = stepForkability?.get(step.step_name);
          const canFork = forkInfo ? forkInfo.forkable : true;
          const forkTitle = canFork
            ? `Fork from ${step.step_name}`
            : (forkInfo?.reason ?? `Step ${step.step_name} is not forkable`);
          return (
            <div key={step.step_name} className="flex items-center gap-1.5">
              <button
                type="button"
                aria-pressed={active}
                onClick={() => onSelectStep(step.step_name)}
                className={`focus-ring flex min-h-10 min-w-0 flex-1 items-center justify-between gap-2 rounded-md border px-2.5 py-1.5 text-left text-micro transition-colors ${
                  active
                    ? "border-el-accent-strong bg-el-accent-soft text-el-ink"
                    : "border-el-control-border bg-el-surface text-el-secondary hover:bg-el-subtle hover:text-el-ink"
                }`}
              >
                <span className="min-w-0 truncate font-mono">{step.step_name}</span>
                <StatusBadge status={step.status} />
              </button>
              {onForkFromStep ? (
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  disabled={!canFork}
                  aria-label={`Fork from ${step.step_name}`}
                  title={forkTitle}
                  onClick={() => onForkFromStep(step.step_name)}
                  className="h-10 flex-none gap-1 px-2.5 text-micro"
                >
                  <GitBranch aria-hidden="true" className="size-3.5" />
                  <span>Fork</span>
                </Button>
              ) : null}
            </div>
          );
        })}
      </div>

      <div className="overflow-hidden rounded-lg border border-el-divider bg-el-surface">
        <div className="border-b border-el-divider px-3 py-2">
          <div className="flex items-center justify-between gap-2">
            <div className="min-w-0">
              <div className="truncate font-mono text-xs text-el-ink">
                {selected.step_name}
              </div>
              <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-micro text-el-muted">
                <span className="tabular-nums">
                  Duration:{" "}
                  {selected.duration_ms == null ? (
                    <NoData />
                  ) : (
                    <DurationDisplay ms={selected.duration_ms} />
                  )}
                </span>
                {selected.model_used ? (
                  <span className="font-mono">{selected.model_used}</span>
                ) : null}
                {selected.tier != null ? (
                  <TierMark tier={selected.tier} />
                ) : null}
                {selected.tokens_used != null ? (
                  <span className="tabular-nums">Tokens: {selected.tokens_used}</span>
                ) : null}
              </div>
            </div>
            <div className="flex flex-none flex-wrap items-center gap-2">
              {onForkFromStep ? (
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  disabled={!selectedForkable}
                  title={selectedForkTitle}
                  onClick={() => onForkFromStep(selected.step_name)}
                  className="h-8 gap-1.5 text-xs"
                >
                  <GitBranch aria-hidden="true" className="size-3.5" />
                  <span>
                    Fork from{" "}
                    <code className="font-mono">{selected.step_name}</code>
                  </span>
                </Button>
              ) : null}
              {selected.status === "failed" && onResumeFromStep ? (
                <Button
                  type="button"
                  size="sm"
                  variant={resumeAvailable ? "default" : "outline"}
                  disabled={!resumeAvailable}
                  title={
                    resumeAvailable
                      ? `Re-run from ${selected.step_name} using saved checkpoint`
                      : (resumeDisabledReason ?? "Checkpoint unavailable")
                  }
                  onClick={() => onResumeFromStep(selected.step_name)}
                  className="h-8 gap-1.5 text-xs"
                >
                  <RotateCcw aria-hidden="true" className="size-3.5" />
                  <span>
                    Re-run from{" "}
                    <code className="font-mono">{selected.step_name}</code>
                  </span>
                </Button>
              ) : null}
              <StatusBadge status={selected.status} />
            </div>
          </div>
        </div>

        {selected.error ? (
          <div className="flex items-start gap-2 border-b border-el-divider bg-el-danger-soft px-3 py-2 font-mono text-micro text-el-danger">
            <CircleAlert aria-hidden="true" className="mt-px size-3.5 flex-none" />
            <span className="min-w-0 break-words">
              <span className="sr-only">Step error: </span>
              {selected.error}
            </span>
          </div>
        ) : null}

        <Tabs
          value={activeTab}
          onValueChange={(value) => setActiveTab(value as DetailTab)}
          className="gap-0"
        >
          <TabsList
            aria-label="Step detail sections"
            className="flex w-full justify-start border-b border-el-divider bg-el-subtle"
          >
            {(
              [
                ["output", "Output"],
                ["input", "Input"],
                ["metadata", "Metadata"],
              ] as const
            ).map(([value, label]) => (
              <TabsTrigger
                key={value}
                value={value}
                className="min-h-9 h-auto flex-none border-r border-b-2 border-r-el-divider px-3 text-xs font-normal text-el-muted hover:text-el-ink data-[state=active]:border-b-el-accent data-[state=active]:bg-el-surface data-[state=active]:text-el-ink"
              >
                {label}
              </TabsTrigger>
            ))}
          </TabsList>

          <TabsContent
            value="output"
            className="max-h-[360px] overflow-auto p-3 focus-ring-inset data-[state=inactive]:hidden"
          >
            <JsonViewer data={selected.output ?? null} defaultExpanded />
          </TabsContent>
          <TabsContent
            value="input"
            className="max-h-[360px] overflow-auto p-3 focus-ring-inset data-[state=inactive]:hidden"
          >
            <JsonViewer data={selected.input ?? null} defaultExpanded />
          </TabsContent>
          <TabsContent
            value="metadata"
            className="max-h-[360px] overflow-auto p-3 focus-ring-inset data-[state=inactive]:hidden"
          >
            <JsonViewer data={selected.metadata ?? null} defaultExpanded />
          </TabsContent>
        </Tabs>
      </div>
    </div>
  );
}
