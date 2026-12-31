import { useCallback, useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  AlertCircle,
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Circle,
  Loader2,
  Pin,
  PinOff,
  Play,
  SkipForward,
  Square,
  Trash2,
  X,
} from "lucide-react";
import { getRunDetail, listRuns } from "../../api/client";
import type { RunSummary, StepTestResult } from "../../api/types";
import type { RawDocument, RawStep } from "../../components/editor/documentModel";
import { LiveStatus } from "../../components/el/LiveStatus";
import { Button } from "../../components/ui/button";
import { FieldError, useFieldError } from "../../components/el/FieldError";
import { ScrollableRegion } from "../../components/ui/scrollable-region";
import InlineError from "../../components/states/InlineError";
import {
  DEFAULT_STEP_SEED_CONFIG,
  EMPTY_STEP_LIVE_STATE,
  type StepLiveState,
  type StepSeedConfig,
} from "../workflowEditor/editorState";
import {
  useStepTestRunner,
  type RunStepParams,
} from "../workflowEditor/useStepTestRunner";
import { PANEL_CLASS } from "./styles";
import {
  buildSeedPayload,
  computeLineDiff,
  extractBaselineStepOutput,
  extractStepInputReferences,
  findMissingReferences,
  formatJsonForDiff,
  parseSeedJson,
} from "./stepTestUtils";

export interface StepTestDrawerProps {
  workflowName: string;
  draftDocument: RawDocument | null;
  draftSource: string;
  mode: "visual" | "yaml";
  selectedStep: RawStep | null;
  stepNames?: string[];
  onSelectStep?: (stepName: string) => void;
  onClose?: () => void;
  isCollapsed?: boolean;
  onToggleCollapse?: () => void;
  apiDown: boolean;
  pinnedOutputs: Record<string, Record<string, unknown>>;
  lastStepTestResults: Record<string, StepTestResult>;
  stepSeedConfigs?: Record<string, StepSeedConfig>;
  onPatchStepSeedConfig?: (
    stepName: string,
    patch: Partial<StepSeedConfig>
  ) => void;
  liveStateByStep?: Record<string, StepLiveState>;
  onRunStep?: (params: RunStepParams) => Promise<void>;
  onStopStep?: (stepName: string) => void;
  onPinOutput: (stepName: string, outputs: Record<string, unknown>) => void;
  onUnpinOutput: (stepName: string) => void;
  onClearAllPins: () => void;
  onRecordResult: (stepName: string, result: StepTestResult) => void;
}

function formatRunOptionLabel(run: RunSummary): string {
  const id = run.run_id ?? run.filename;
  const status = run.status ? ` · ${run.status}` : "";
  if (!run.start_time) return `Run ${id}${status}`;
  const diffMs = Date.now() - new Date(run.start_time).getTime();
  if (Number.isNaN(diffMs) || diffMs < 0) return `Run ${id}${status}`;
  const mins = Math.floor(diffMs / 60_000);
  const age =
    mins < 1
      ? "just now"
      : mins < 60
        ? `${mins}m ago`
        : mins < 1440
          ? `${Math.floor(mins / 60)}h ago`
          : `${Math.floor(mins / 1440)}d ago`;
  return `Run ${id} (${age})${status}`;
}

function formatSeconds(ms: number | undefined): string {
  if (ms == null || Number.isNaN(ms)) return "0.00s";
  return `${(ms / 1000).toFixed(2)}s`;
}

export default function StepTestDrawer({
  workflowName,
  draftDocument,
  draftSource,
  mode,
  selectedStep,
  stepNames,
  onSelectStep,
  onClose,
  isCollapsed: controlledCollapsed,
  onToggleCollapse,
  apiDown,
  pinnedOutputs,
  lastStepTestResults,
  stepSeedConfigs: controlledSeedConfigs,
  onPatchStepSeedConfig,
  liveStateByStep: controlledLiveStateByStep,
  onRunStep: controlledRunStep,
  onStopStep: controlledStopStep,
  onPinOutput,
  onUnpinOutput,
  onClearAllPins,
  onRecordResult,
}: Readonly<StepTestDrawerProps>) {
  const stepName =
    typeof selectedStep?.name === "string" ? selectedStep.name : null;

  const availableSteps = useMemo(() => {
    if (stepNames && stepNames.length > 0) return stepNames;
    const rawSteps = draftDocument?.steps;
    if (!Array.isArray(rawSteps)) return [];
    return rawSteps
      .map((s) => (s && typeof s.name === "string" ? s.name : null))
      .filter((n): n is string => Boolean(n));
  }, [stepNames, draftDocument]);

  const inSheet = Boolean(onClose);
  const [localCollapsed, setLocalCollapsed] = useState(false);
  const isCollapsed = controlledCollapsed ?? localCollapsed;
  const handleToggleCollapse = () => {
    if (onToggleCollapse) {
      onToggleCollapse();
    } else {
      setLocalCollapsed((c) => !c);
    }
  };

  const [localSeedConfigs, setLocalSeedConfigs] = useState<
    Record<string, StepSeedConfig>
  >({});
  const effectiveSeedConfigs = controlledSeedConfigs ?? localSeedConfigs;

  const patchStepSeedConfig = useCallback(
    (targetStep: string, patch: Partial<StepSeedConfig>) => {
      if (onPatchStepSeedConfig) {
        onPatchStepSeedConfig(targetStep, patch);
      } else {
        setLocalSeedConfigs((prev) => ({
          ...prev,
          [targetStep]: {
            ...(prev[targetStep] ?? DEFAULT_STEP_SEED_CONFIG),
            ...patch,
          },
        }));
      }
    },
    [onPatchStepSeedConfig]
  );

  const [localLiveStateByStep, setLocalLiveStateByStep] = useState<
    Record<string, StepLiveState>
  >({});
  const updateLocalStepLiveState = useCallback(
    (targetStep: string, updater: (prev: StepLiveState) => StepLiveState) => {
      setLocalLiveStateByStep((prev) => ({
        ...prev,
        [targetStep]: updater(prev[targetStep] ?? EMPTY_STEP_LIVE_STATE),
      }));
    },
    []
  );
  const fallbackRunner = useStepTestRunner({
    updateStepLiveState: updateLocalStepLiveState,
    onRecordResult,
    abortOnUnmount: false,
  });

  const effectiveLiveStateByStep =
    controlledLiveStateByStep ?? localLiveStateByStep;
  const runStep = controlledRunStep ?? fallbackRunner.runStep;
  const stopStep = controlledStopStep ?? fallbackRunner.stopStep;

  const currentSeedConfig = stepName
    ? (effectiveSeedConfigs[stepName] ?? DEFAULT_STEP_SEED_CONFIG)
    : DEFAULT_STEP_SEED_CONFIG;
  const {
    seedMode,
    outputView,
    selectedRunFilename,
    evaluateWhen,
    seedJsonText,
    hasManualEdit,
  } = currentSeedConfig;

  const currentLiveState = stepName
    ? (effectiveLiveStateByStep[stepName] ?? EMPTY_STEP_LIVE_STATE)
    : EMPTY_STEP_LIVE_STATE;
  const {
    isRunning,
    runError,
    streamLog,
    liveStatus,
    liveModel,
    liveDurationMs,
  } = currentLiveState;

  const runningStepNames = useMemo(
    () =>
      Object.entries(effectiveLiveStateByStep)
        .filter(([, state]) => state.isRunning)
        .map(([name]) => name),
    [effectiveLiveStateByStep]
  );
  const hasAnyRunning = runningStepNames.length > 0;

  const runsQuery = useQuery({
    queryKey: ["step-test-runs", workflowName],
    queryFn: () => listRuns(workflowName, 20),
    enabled: Boolean(workflowName) && !apiDown && !isCollapsed,
    staleTime: 15_000,
  });

  const recentRuns = runsQuery.data ?? [];

  // Default to the most recent run when available and in "from_run" mode.
  useEffect(() => {
    const firstRun = recentRuns[0];
    if (
      stepName &&
      seedMode === "from_run" &&
      !selectedRunFilename &&
      firstRun
    ) {
      patchStepSeedConfig(stepName, { selectedRunFilename: firstRun.filename });
    }
  }, [
    stepName,
    recentRuns,
    seedMode,
    selectedRunFilename,
    patchStepSeedConfig,
  ]);

  const selectedRunSummary = useMemo(
    () => recentRuns.find((r) => r.filename === selectedRunFilename) ?? null,
    [recentRuns, selectedRunFilename]
  );

  const runDetailQuery = useQuery({
    queryKey: ["step-test-run-detail", selectedRunFilename],
    queryFn: () => getRunDetail(selectedRunFilename),
    enabled: Boolean(selectedRunFilename) && !apiDown && !isCollapsed,
    staleTime: 60_000,
  });

  const referencedSteps = useMemo(() => {
    const refs = extractStepInputReferences(selectedStep);
    return Array.from(new Set(refs.stepOutputs.map((r) => r.stepName)));
  }, [selectedStep]);

  const autoSeedPayload = useMemo(() => {
    if (!stepName) return { workflow_inputs: {}, steps: {} };
    return buildSeedPayload({
      runDetail: seedMode === "from_run" ? runDetailQuery.data : null,
      pinnedOutputs,
      selectedStepName: stepName,
      referencedSteps,
    });
  }, [stepName, seedMode, runDetailQuery.data, pinnedOutputs, referencedSteps]);

  // Keep textarea synchronized with hydrated seed when not manually edited.
  // Skip overwriting with `{}` while a baseline run query is in an error state.
  useEffect(() => {
    if (!stepName || hasManualEdit) return;
    if (
      seedMode === "from_run" &&
      (runsQuery.isError || runDetailQuery.isError)
    ) {
      return;
    }
    const displayObj =
      Object.keys(autoSeedPayload.workflow_inputs).length > 0
        ? autoSeedPayload
        : autoSeedPayload.steps;
    const nextText = JSON.stringify(displayObj, null, 2);
    if (nextText !== seedJsonText) {
      patchStepSeedConfig(stepName, { seedJsonText: nextText });
    }
  }, [
    stepName,
    autoSeedPayload,
    hasManualEdit,
    seedMode,
    seedJsonText,
    runsQuery.isError,
    runDetailQuery.isError,
    patchStepSeedConfig,
  ]);

  const parsedSeed = useMemo(() => parseSeedJson(seedJsonText), [seedJsonText]);
  const seedErrorMessage = !parsedSeed.ok
    ? `Invalid JSON in Seed JSON payload: ${parsedSeed.error}`
    : null;
  const seedFieldError = useFieldError(seedErrorMessage);

  const missingKeys = useMemo(
    () =>
      findMissingReferences(
        selectedStep,
        parsedSeed.ok ? parsedSeed.payload : null
      ),
    [selectedStep, parsedSeed]
  );

  const baselineOutput = useMemo(
    () => extractBaselineStepOutput(runDetailQuery.data, stepName),
    [runDetailQuery.data, stepName]
  );

  const currentResult: StepTestResult | null = stepName
    ? (lastStepTestResults[stepName] ?? null)
    : null;

  const isCurrentStepPinned = Boolean(stepName && stepName in pinnedOutputs);
  const pinnedNames = Object.keys(pinnedOutputs);
  const upstreamPinnedNames = pinnedNames.filter((n) => n !== stepName);

  const diffLines = useMemo(() => {
    if (!currentResult || !baselineOutput) return [];
    return computeLineDiff(
      formatJsonForDiff(baselineOutput),
      formatJsonForDiff(currentResult.outputs)
    );
  }, [baselineOutput, currentResult]);

  const handleStopStep = () => {
    if (!stepName) return;
    stopStep(stepName);
  };

  const handleRunStep = async () => {
    const targetStep = stepName;
    if (!targetStep || !parsedSeed.ok || isRunning) return;

    await runStep({
      workflowName,
      targetStep,
      mode,
      draftDocument,
      draftSource,
      seedMode,
      selectedRunSummary,
      workflowInputs: parsedSeed.payload.workflow_inputs,
      stepOutputOverrides: parsedSeed.payload.steps,
      pinnedOutputs,
      upstreamPinnedNames,
      evaluateWhen,
    });
  };

  const handlePinCurrentOutput = () => {
    if (!stepName || !currentResult) return;
    if (isCurrentStepPinned) {
      onUnpinOutput(stepName);
    } else {
      onPinOutput(stepName, currentResult.outputs);
    }
  };

  const displayDurationMs =
    liveDurationMs ?? currentResult?.duration_ms ?? null;
  const displayModel = liveModel ?? currentResult?.model_used ?? null;
  const displayStatus = liveStatus ?? currentResult?.status ?? null;
  const isTerminalStatus =
    displayStatus === "success" ||
    displayStatus === "failed" ||
    displayStatus === "skipped";

  return (
    <section
      data-testid="step-test-drawer"
      aria-label="Step Test Drawer"
      className={
        inSheet
          ? "flex h-full min-h-0 flex-1 flex-col overflow-hidden bg-el-surface"
          : `col-span-full flex flex-col overflow-hidden ${PANEL_CLASS}`
      }
    >
      {/* Drawer Header */}
      <div className="flex shrink-0 flex-wrap items-center justify-between gap-3 border-b border-el-divider px-4 py-2.5">
        <div className="flex flex-wrap items-center gap-2.5">
          {!inSheet && (
            <button
              type="button"
              onClick={handleToggleCollapse}
              aria-expanded={!isCollapsed}
              aria-label={
                isCollapsed
                  ? "Expand step test drawer"
                  : "Collapse step test drawer"
              }
              className="rounded p-1 text-el-muted transition-colors hover:bg-el-hover hover:text-el-ink focus-ring"
            >
              {isCollapsed ? (
                <ChevronUp aria-hidden="true" className="size-4" />
              ) : (
                <ChevronDown aria-hidden="true" className="size-4" />
              )}
            </button>
          )}
          <span className="font-display text-sm font-semibold text-el-ink">
            Step Test Drawer
          </span>
          {onSelectStep && availableSteps.length > 0 ? (
            <select
              aria-label="Select step to test"
              value={stepName ?? ""}
              onChange={(e) => {
                if (e.target.value) onSelectStep(e.target.value);
              }}
              className="h-8 rounded-md border border-el-control-border bg-el-canvas px-2.5 font-mono text-xs font-medium text-el-ink focus-ring"
            >
              {!stepName && (
                <option value="" disabled>
                  Select a step…
                </option>
              )}
              {availableSteps.map((nameOption) => (
                <option key={nameOption} value={nameOption}>
                  {nameOption}
                </option>
              ))}
            </select>
          ) : (
            stepName && (
              <>
                <span className="text-el-muted">·</span>
                <span className="font-mono text-xs font-medium text-el-info">
                  {stepName}
                </span>
              </>
            )
          )}
          {hasAnyRunning && (
            <span
              data-testid="step-test-running-badge"
              className="inline-flex items-center gap-1.5 rounded-md bg-el-info-soft px-2 py-0.5 font-mono text-[11px] font-medium text-el-info"
            >
              <Loader2 aria-hidden="true" className="size-3 animate-spin" />
              {runningStepNames.length === 1
                ? `Running ${runningStepNames[0]}…`
                : `Running ${runningStepNames.length} steps…`}
            </span>
          )}
          {!isRunning && isTerminalStatus && (
            <span
              data-testid="step-test-header-status"
              className={`inline-flex items-center gap-1 rounded-md px-2 py-0.5 font-mono text-[11px] font-medium ${
                displayStatus === "success"
                  ? "bg-el-success-soft text-el-success"
                  : displayStatus === "failed"
                    ? "bg-el-danger-soft text-el-danger"
                    : "bg-el-warning-soft text-el-warning"
              }`}
            >
              <span>{displayStatus}</span>
              {displayDurationMs != null && (
                <>
                  <span aria-hidden="true">·</span>
                  <span>{formatSeconds(displayDurationMs)}</span>
                </>
              )}
            </span>
          )}
          {pinnedNames.length > 0 && (
            <span className="inline-flex items-center gap-1 rounded-md bg-el-info-soft px-2 py-0.5 font-mono text-[11px] font-medium text-el-info">
              <Pin aria-hidden="true" className="size-3" />
              {pinnedNames.length} pinned
            </span>
          )}
          {pinnedNames.length > 0 && (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={onClearAllPins}
              className="h-8 text-xs text-el-muted hover:text-el-ink"
            >
              <Trash2 aria-hidden="true" className="size-3.5" />
              Clear all pins
            </Button>
          )}
        </div>

        <div className="flex items-center gap-2">
          <Button
            type="button"
            size="sm"
            onClick={() => void handleRunStep()}
            disabled={!stepName || apiDown || isRunning || !parsedSeed.ok}
            aria-busy={isRunning}
            className="h-8"
          >
            {isRunning ? (
              <Loader2 aria-hidden="true" className="size-3.5 animate-spin" />
            ) : (
              <Play aria-hidden="true" className="size-3.5" />
            )}
            {isRunning ? "Running…" : "Run step"}
          </Button>
          {isRunning && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={handleStopStep}
              className="h-8 border-el-danger text-el-danger hover:bg-el-danger-soft hover:text-el-danger"
            >
              <Square aria-hidden="true" className="size-3.5" />
              Stop
            </Button>
          )}
          {onClose && (
            <Button
              type="button"
              variant="ghost"
              size="icon-sm"
              onClick={onClose}
              aria-label="Close step test drawer"
              className="text-el-muted hover:text-el-ink"
            >
              <X aria-hidden="true" className="size-4" />
            </Button>
          )}
        </div>
      </div>

      {/* 3-Pane Drawer Body */}
      {(inSheet || !isCollapsed) && (
        <div
          data-testid="step-test-drawer-body"
          className={`grid min-h-[290px] grid-cols-1 divide-y divide-el-divider lg:grid-cols-3 lg:divide-x lg:divide-y-0 ${
            inSheet ? "min-h-0 flex-1 overflow-y-auto lg:overflow-hidden" : ""
          }`}
        >
          {/* Left Pane: Seed source */}
          <div className="flex min-h-0 flex-col gap-2.5 p-3.5">
            <div className="flex items-center justify-between gap-2">
              <span className="font-mono text-[11px] font-semibold uppercase tracking-wider text-el-muted">
                Seed source
              </span>
              <div
                role="group"
                aria-label="Seed source mode"
                className="inline-flex rounded-md border border-el-divider bg-el-canvas p-0.5"
              >
                <button
                  type="button"
                  onClick={() => {
                    if (stepName && seedMode !== "from_run") {
                      patchStepSeedConfig(stepName, {
                        seedMode: "from_run",
                        hasManualEdit: false,
                      });
                    }
                  }}
                  aria-pressed={seedMode === "from_run"}
                  className={`rounded px-2 py-0.5 text-xs font-medium transition-colors ${
                    seedMode === "from_run"
                      ? "bg-el-surface text-el-ink shadow-xs"
                      : "text-el-muted hover:text-el-ink"
                  }`}
                >
                  From run
                </button>
                <button
                  type="button"
                  onClick={() => {
                    if (stepName && seedMode !== "manual_json") {
                      patchStepSeedConfig(stepName, {
                        seedMode: "manual_json",
                      });
                    }
                  }}
                  aria-pressed={seedMode === "manual_json"}
                  className={`rounded px-2 py-0.5 text-xs font-medium transition-colors ${
                    seedMode === "manual_json"
                      ? "bg-el-surface text-el-ink shadow-xs"
                      : "text-el-muted hover:text-el-ink"
                  }`}
                >
                  Manual JSON
                </button>
              </div>
            </div>

            {seedMode === "from_run" &&
              (runsQuery.isError ? (
                <InlineError
                  data-testid="step-test-runs-error"
                  message={`Couldn't load recent runs for ${workflowName}.`}
                  error={runsQuery.error}
                  onRetry={() => void runsQuery.refetch()}
                />
              ) : (
                <select
                  aria-label="Select baseline run"
                  value={selectedRunFilename}
                  onChange={(e) => {
                    if (stepName) {
                      patchStepSeedConfig(stepName, {
                        selectedRunFilename: e.target.value,
                        hasManualEdit: false,
                      });
                    }
                  }}
                  disabled={runsQuery.isLoading || recentRuns.length === 0}
                  className="w-full rounded-md border border-el-control-border bg-el-canvas px-2.5 py-1.5 font-mono text-xs text-el-ink focus-ring"
                >
                  {runsQuery.isLoading ? (
                    <option value="">Loading recent runs...</option>
                  ) : recentRuns.length === 0 ? (
                    <option value="">No prior runs for {workflowName}</option>
                  ) : (
                    recentRuns.map((run) => (
                      <option key={run.filename} value={run.filename}>
                        {formatRunOptionLabel(run)}
                      </option>
                    ))
                  )}
                </select>
              ))}

            {seedMode === "from_run" && runDetailQuery.isLoading && (
              <div
                data-testid="step-test-run-detail-loading"
                className="flex items-center gap-1.5 font-mono text-[11px] text-el-muted"
              >
                <Loader2 aria-hidden="true" className="size-3 animate-spin" />
                <span>Loading baseline run details…</span>
              </div>
            )}

            {seedMode === "from_run" && runDetailQuery.isError && (
              <InlineError
                data-testid="step-test-run-detail-error"
                message="Couldn't load baseline run details."
                error={runDetailQuery.error}
                onRetry={() => void runDetailQuery.refetch()}
              />
            )}

            {/* Pinned upstream output chips */}
            {upstreamPinnedNames.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-[11px] text-el-muted">Pinned:</span>
                {upstreamPinnedNames.map((pinnedName) => (
                  <span
                    key={pinnedName}
                    className="inline-flex items-center gap-1 rounded border border-el-info/40 bg-el-info-soft px-1.5 py-0.5 font-mono text-[11px] text-el-info"
                  >
                    <Pin aria-hidden="true" className="size-2.5" />
                    {pinnedName}
                    <button
                      type="button"
                      onClick={() => onUnpinOutput(pinnedName)}
                      aria-label={`Unpin ${pinnedName}`}
                      className="ml-0.5 rounded hover:text-el-ink"
                    >
                      <PinOff aria-hidden="true" className="size-3" />
                    </button>
                  </span>
                ))}
              </div>
            )}

            {/* evaluate_when toggle */}
            <label className="flex cursor-pointer items-center gap-2 text-xs text-el-ink">
              <input
                type="checkbox"
                checked={evaluateWhen}
                onChange={(e) => {
                  if (stepName) {
                    patchStepSeedConfig(stepName, {
                      evaluateWhen: e.target.checked,
                    });
                  }
                }}
                className="size-3.5 rounded border-el-divider accent-el-info"
              />
              <span>
                Evaluate <code className="font-mono text-[11px]">when</code>{" "}
                condition
              </span>
            </label>

            {/* Missing reference warning */}
            {missingKeys.length > 0 && (
              <div
                role="alert"
                data-testid="seed-missing-keys-warning"
                className="flex items-start gap-2 rounded-md border border-el-warning/40 bg-el-warning-soft px-2.5 py-2 text-xs text-el-warning"
              >
                <AlertTriangle
                  aria-hidden="true"
                  className="mt-0.5 size-3.5 flex-none"
                />
                <div className="min-w-0">
                  <div className="font-medium">
                    Missing seed keys referenced by {stepName}:
                  </div>
                  <div className="mt-0.5 font-mono text-[11px] break-all">
                    {missingKeys.join(", ")}
                  </div>
                </div>
              </div>
            )}

            {/* Editable JSON seed payload */}
            {seedMode === "from_run" && hasManualEdit && (
              <div
                data-testid="seed-edited-bar"
                className="flex items-center justify-between rounded-md border border-el-divider bg-el-subtle px-2.5 py-1 text-[11px]"
              >
                <span className="font-medium text-el-muted">Edited</span>
                <button
                  type="button"
                  onClick={() => {
                    if (stepName) {
                      patchStepSeedConfig(stepName, { hasManualEdit: false });
                    }
                  }}
                  className="rounded px-1.5 py-0.5 font-medium text-el-ink transition-colors hover:bg-el-hover focus-ring"
                >
                  Reset to baseline
                </button>
              </div>
            )}
            <textarea
              aria-label="Seed JSON payload"
              value={seedJsonText}
              onChange={(e) => {
                if (stepName) {
                  patchStepSeedConfig(stepName, {
                    seedJsonText: e.target.value,
                    hasManualEdit: true,
                  });
                }
              }}
              spellCheck={false}
              rows={8}
              {...seedFieldError.controlProps}
              className="min-h-[140px] w-full flex-1 resize-y rounded-md border border-el-control-border bg-el-canvas p-2.5 font-mono text-xs leading-relaxed text-el-ink focus-ring aria-invalid:border-el-danger"
            />
            <FieldError
              id={seedFieldError.errorId}
              message={seedErrorMessage}
              className="font-mono text-xs text-el-danger"
            />
          </div>

          {/* Center Pane: Live stream */}
          <div className="flex min-h-0 flex-col gap-2.5 p-3.5">
            <div className="flex items-center justify-between gap-2">
              <span className="font-mono text-[11px] font-semibold uppercase tracking-wider text-el-muted">
                Live stream
              </span>
              <div className="flex items-center gap-2 font-mono text-xs">
                {displayModel && (
                  <span className="truncate rounded bg-el-subtle px-1.5 py-0.5 text-[11px] text-el-ink">
                    {displayModel}
                  </span>
                )}
                {displayDurationMs != null && (
                  <span className="text-el-info">
                    {formatSeconds(displayDurationMs)} total
                  </span>
                )}
              </div>
            </div>

            <LiveStatus atomic srOnly={!displayStatus}>
              {displayStatus && (
                <div className="flex items-center gap-2 text-xs">
                  <span className="text-el-muted">Status:</span>
                  <span
                    data-testid="step-test-status"
                    className={`inline-flex items-center rounded px-1.5 py-0.5 font-mono text-[11px] font-medium ${
                      displayStatus === "success"
                        ? "bg-el-success-soft text-el-success"
                        : displayStatus === "failed"
                          ? "bg-el-danger-soft text-el-danger"
                          : displayStatus === "skipped"
                            ? "bg-el-warning-soft text-el-warning"
                            : "bg-el-info-soft text-el-info"
                    }`}
                  >
                    {displayStatus}
                  </span>
                </div>
              )}
            </LiveStatus>

            <ScrollableRegion
              role="log"
              aria-live="polite"
              aria-relevant="additions"
              aria-label="Step replay stream log"
              data-testid="step-test-stream-log"
              className="flex-1 space-y-2 overflow-y-auto font-mono text-xs"
            >
              {streamLog.length === 0 ? (
                <div className="rounded-md border border-dashed border-el-divider p-3 text-el-muted">
                  {stepName
                    ? `Click Run step to execute ${stepName} with the hydrated seed payload.`
                    : "Select a step node on the graph to test it."}
                </div>
              ) : (
                streamLog.map((item, idx) => {
                  const isActiveInfoRow =
                    item.tone === "info" &&
                    isRunning &&
                    idx === streamLog.length - 1;
                  return (
                    <div
                      key={item.id}
                      className="flex items-start gap-2 rounded-md border border-el-divider bg-el-canvas p-2"
                    >
                      {item.tone === "success" && (
                        <CheckCircle2
                          aria-hidden="true"
                          className="mt-0.5 size-3.5 flex-none text-el-success"
                        />
                      )}
                      {item.tone === "error" && (
                        <AlertCircle
                          aria-hidden="true"
                          className="mt-0.5 size-3.5 flex-none text-el-danger"
                        />
                      )}
                      {item.tone === "warning" && (
                        <SkipForward
                          aria-hidden="true"
                          className="mt-0.5 size-3.5 flex-none text-el-warning"
                        />
                      )}
                      {item.tone === "info" &&
                        (isActiveInfoRow ? (
                          <Loader2
                            aria-hidden="true"
                            data-testid="stream-log-spinner"
                            className="mt-0.5 size-3.5 flex-none animate-spin text-el-info"
                          />
                        ) : (
                          <Circle
                            aria-hidden="true"
                            data-testid="stream-log-settled-icon"
                            className="mt-0.5 size-3.5 flex-none text-el-muted"
                          />
                        ))}
                      <div className="flex min-w-0 flex-1 items-start justify-between gap-2">
                        <span className="break-words text-el-ink">
                          {item.label}
                        </span>
                        {item.elapsedSec != null && (
                          <span className="shrink-0 text-el-muted">
                            {item.elapsedSec.toFixed(2)}s
                          </span>
                        )}
                      </div>
                    </div>
                  );
                })
              )}
            </ScrollableRegion>

            <LiveStatus tone="alert" srOnly={!runError}>
              {runError && (
                <div className="rounded-md border border-el-danger/40 bg-el-danger-soft p-2 font-mono text-xs text-el-danger">
                  {runError}
                </div>
              )}
            </LiveStatus>
          </div>

          {/* Right Pane: Output diff vs baseline */}
          <div className="flex min-h-0 flex-col gap-2.5 p-3.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="font-mono text-[11px] font-semibold uppercase tracking-wider text-el-muted">
                Output diff vs baseline
              </span>
              <div className="flex items-center gap-1.5">
                {currentResult && (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={handlePinCurrentOutput}
                    className={`h-7 px-2 text-xs ${
                      isCurrentStepPinned
                        ? "border-el-info bg-el-info-soft text-el-info"
                        : ""
                    }`}
                  >
                    {isCurrentStepPinned ? (
                      <>
                        <PinOff aria-hidden="true" className="size-3" />
                        Unpin
                      </>
                    ) : (
                      <>
                        <Pin aria-hidden="true" className="size-3" />
                        Pin output
                      </>
                    )}
                  </Button>
                )}
                <div
                  role="group"
                  aria-label="Output view mode"
                  className="inline-flex rounded-md border border-el-divider bg-el-canvas p-0.5"
                >
                  <button
                    type="button"
                    onClick={() => {
                      if (stepName) {
                        patchStepSeedConfig(stepName, { outputView: "diff" });
                      }
                    }}
                    aria-pressed={outputView === "diff"}
                    className={`rounded px-2 py-0.5 text-xs font-medium transition-colors ${
                      outputView === "diff"
                        ? "bg-el-surface text-el-ink shadow-xs"
                        : "text-el-muted hover:text-el-ink"
                    }`}
                  >
                    Diff
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      if (stepName) {
                        patchStepSeedConfig(stepName, {
                          outputView: "raw_json",
                        });
                      }
                    }}
                    aria-pressed={outputView === "raw_json"}
                    className={`rounded px-2 py-0.5 text-xs font-medium transition-colors ${
                      outputView === "raw_json"
                        ? "bg-el-surface text-el-ink shadow-xs"
                        : "text-el-muted hover:text-el-ink"
                    }`}
                  >
                    Raw JSON
                  </button>
                </div>
              </div>
            </div>

            {/* Skipped notice */}
            <LiveStatus atomic srOnly={currentResult?.status !== "skipped"}>
              {currentResult?.status === "skipped" && (
                <div
                  data-testid="step-test-skipped-notice"
                  className="flex items-center gap-2 rounded-md border border-el-warning/40 bg-el-warning-soft px-2.5 py-2 text-xs text-el-warning"
                >
                  <SkipForward aria-hidden="true" className="size-3.5 flex-none" />
                  <span>
                    Step was skipped because its{" "}
                    <code className="font-mono">when</code> expression evaluated
                    to false.
                  </span>
                </div>
              )}
            </LiveStatus>

            {/* Contract diagnostics */}
            <LiveStatus
              atomic
              srOnly={!(currentResult && currentResult.contract_diagnostics.length > 0)}
            >
              {currentResult &&
                currentResult.contract_diagnostics.length > 0 && (
                  <div
                    data-testid="step-test-contract-diagnostics"
                    className="space-y-1 rounded-md border border-el-danger/40 bg-el-danger-soft p-2.5 text-xs text-el-danger"
                  >
                    <div className="font-semibold">Contract diagnostics</div>
                    <ul className="list-disc space-y-0.5 pl-4 font-mono text-[11px]">
                      {currentResult.contract_diagnostics.map((diag, idx) => (
                        <li key={idx}>
                          {diag.artifact ?? diag.field ?? "output"}:{" "}
                          {diag.message ?? diag.code ?? JSON.stringify(diag)}
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
            </LiveStatus>

            {/* Diff or Raw JSON viewer */}
            <ScrollableRegion
              aria-label="Output diff vs baseline"
              data-testid="step-test-output-region"
              className="min-h-[140px] flex-1 overflow-auto rounded-md border border-el-divider bg-el-canvas p-2.5 font-mono text-xs leading-relaxed"
            >
              {!currentResult ? (
                <div className="text-el-muted">
                  Run the selected step to inspect output JSON, contract
                  diagnostics, and diff against the baseline run.
                </div>
              ) : outputView === "diff" && baselineOutput ? (
                <div data-testid="step-test-diff-view" className="space-y-0.5">
                  {diffLines.map((line, idx) => (
                    <div
                      key={idx}
                      className={
                        line.kind === "removed"
                          ? "rounded bg-el-danger-soft px-1.5 text-el-danger"
                          : line.kind === "added"
                            ? "rounded bg-el-success-soft px-1.5 text-el-success"
                            : "px-1.5 text-el-muted"
                      }
                    >
                      {line.kind === "removed"
                        ? `- ${line.text}`
                        : line.kind === "added"
                          ? `+ ${line.text}`
                          : `  ${line.text}`}
                    </div>
                  ))}
                </div>
              ) : (
                <div data-testid="step-test-raw-json-view">
                  {outputView === "diff" && !baselineOutput && (
                    <div className="mb-2 text-[11px] text-el-muted">
                      No baseline output for {stepName} in the selected run —
                      showing raw JSON.
                    </div>
                  )}
                  <pre className="whitespace-pre-wrap text-el-ink">
                    {formatJsonForDiff(currentResult.outputs)}
                  </pre>
                </div>
              )}
            </ScrollableRegion>
          </div>
        </div>
      )}
    </section>
  );
}
