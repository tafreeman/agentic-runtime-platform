import { useEffect, useId, useMemo, useState } from "react";
import {
  ChevronDown,
  Download,
  GitBranch,
  GitCompareArrows,
  Play,
  RotateCcw,
  X,
} from "lucide-react";
import { useNavigate } from "react-router-dom";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useRunDetail } from "../../hooks/useRuns";
import { useWorkflowDAG } from "../../hooks/useWorkflows";
import { useCli } from "../../hooks/useCli";
import { useApiAvailability } from "../../hooks/useApiAvailability";
import {
  exportRunTrace,
  forkRun,
  getRunCheckpoints,
  getRunResumePlan,
  getWorkflowEditor,
  resumeRun,
  runWorkflow,
  triggerBlobDownload,
  type RunExportFormat,
} from "../../api/client";
import { toastFailure } from "../common/toastError";
import type { RunCheckpointsResponse } from "../../api/types";
import RunDetailSteps, { type StepForkabilityInfo } from "./RunDetail";
import RunTraceDiffDrawer from "./RunTraceDiffDrawer";
import { ReRunSheet } from "../el/ReRunSheet";
import DurationDisplay from "../common/DurationDisplay";
import CopyId from "../common/CopyId";
import StatusBadge from "../common/StatusBadge";
import EvaluationRubricAccordion from "../evaluations/EvaluationRubricAccordion";
import InlineError from "../states/InlineError";
import NoData from "../states/NoData";
import {
  buildStepStates,
  evalPctOf,
  evalToneFor,
  recordedEdgeCounts,
  replayStateOf,
  successPercentOf,
} from "./detail/runDetailModel";
import {
  DagPane,
  DetailCard,
  EVAL_TONE,
  EvaluationSummaryCard,
  RoutingProvenanceCard,
  YamlTabBody,
} from "./detail/RunDetailSections";
import { Button } from "../ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "../ui/dropdown-menu";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "../ui/tabs";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "../ui/alert-dialog";
import { Sheet, SheetContent, SheetTitle } from "../ui/sheet";

export interface RunDetailPanelProps {
  /** The run's storage filename (used to fetch detail + evaluation data). */
  filename: string;
  /**
   * When provided, renders a close [x] button in the header and calls this on
   * click — used by the RunsPage master–detail inspector. Omitted on the
   * standalone deep-link page, where BTopBar's back button covers "close".
   */
  onClose?: () => void;
  /**
   * "aside" (default) keeps the single scrollable column that fits the
   * ~520px master–detail inspector; "page" spreads the same cards across a
   * two-column grid (DAG left, evaluation + steps right) on the standalone
   * `/runs/:filename` route, restoring the pre-redesign full-page layout.
   */
  layout?: "aside" | "page";
  /**
   * Optional handler invoked when the user clicks "Compare with parent" on a
   * forked run (used by RunsPage to open its side-by-side RunTraceDiffDrawer).
   * When omitted (e.g. standalone `/runs/:filename`), RunDetailPanel opens
   * RunTraceDiffDrawer in an overlay drawer itself.
   */
  onCompareWithParent?: (parentRunId: string, currentFilename: string) => void;
}

function snapshotTextForStep(
  checkpoints: RunCheckpointsResponse | undefined,
  stepName: string
): string {
  const cpStep = checkpoints?.steps.find((s) => s.step_name === stepName);
  const snapshot = cpStep?.inputs_snapshot;
  if (snapshot && Object.keys(snapshot).length > 0) {
    return JSON.stringify(snapshot, null, 2);
  }
  return "";
}

/**
 * Full run detail — status header, workflow DAG, step list, and evaluation
 * scorecard. Reused by both the standalone `/runs/:filename` route
 * (RunDetailPage) and the RunsPage master–detail inspector aside, so the
 * layout is a single scrollable column (no fixed side-by-side split) to stay
 * legible at the aside's ~520px width as well as full page width.
 */
export default function RunDetailPanel({
  filename,
  onClose,
  layout = "aside",
  onCompareWithParent,
}: Readonly<RunDetailPanelProps>) {
  const { data: run, isLoading, isError, error, refetch } =
    useRunDetail(filename);
  const {
    data: dag,
    isLoading: dagLoading,
    isError: dagError,
    error: dagErrorValue,
  } = useWorkflowDAG(run?.workflow_name);
  const [selectedStep, setSelectedStep] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<"spans" | "yaml">("spans");
  const [resumeSheetOpen, setResumeSheetOpen] = useState(false);
  const [resumeTargetStep, setResumeTargetStep] = useState<string | null>(null);
  const [applyFix, setApplyFix] = useState(true);
  const [forkSheetOpen, setForkSheetOpen] = useState(false);
  const [forkFromStep, setForkFromStep] = useState<string>("");
  const [inputOverridesText, setInputOverridesText] = useState("");
  const [inputOverridesDirty, setInputOverridesDirty] = useState(false);
  const [modelOverride, setModelOverride] = useState("");
  const [localComparePair, setLocalComparePair] = useState<{
    runA: string;
    runB: string;
  } | null>(null);
  const [replayDialogOpen, setReplayDialogOpen] = useState(false);
  const navigate = useNavigate();
  const { setCli } = useCli();
  const { apiDown, reason: apiDownReason } = useApiAvailability();
  const replayReasonId = useId();
  const resumeReasonId = useId();

  const runSteps = run?.steps ?? [];
  const failedStepName = useMemo(() => {
    const failed = runSteps.find((step) => step.status === "failed");
    return failed?.step_name ?? null;
  }, [runSteps]);
  const isFailedRun =
    run?.status === "failed" ||
    (run?.failed_step_count ?? 0) > 0 ||
    failedStepName !== null;

  // Checkpoint-backed resume plan — fetched when inspecting a failed run.
  const resumePlanQuery = useQuery({
    queryKey: ["run-resume-plan", run?.run_id ?? filename],
    queryFn: () => getRunResumePlan(run?.run_id ?? filename),
    enabled: Boolean(run) && isFailedRun && !apiDown,
    retry: false,
  });
  const resumePlan = resumePlanQuery.data;

  // Lightweight checkpoints & run-log forkability — fetched on run view
  // without step input snapshots or disk file hashing.
  const checkpointRunId = run?.run_id ?? filename;
  const checkpointsQuery = useQuery({
    queryKey: ["run-checkpoints", checkpointRunId, "summary"],
    queryFn: () =>
      getRunCheckpoints(checkpointRunId, {
        includeSnapshots: false,
        checkFiles: false,
      }),
    enabled: Boolean(run) && !apiDown,
    retry: false,
  });
  const checkpoints = checkpointsQuery.data;

  // Full checkpoint details (inputs_snapshot + changed_files) — fetched lazily
  // only when the user opens the fork sheet.
  const forkDetailsQuery = useQuery({
    queryKey: ["run-checkpoints", checkpointRunId, "full"],
    queryFn: () => getRunCheckpoints(checkpointRunId),
    enabled: Boolean(run) && !apiDown && forkSheetOpen,
    retry: false,
  });
  const forkCheckpointsLoading =
    forkDetailsQuery.isLoading ||
    (checkpointsQuery.isLoading && !forkDetailsQuery.data);
  const forkCheckpointsError = forkDetailsQuery.isError
    ? forkDetailsQuery.error
    : !forkDetailsQuery.data && checkpointsQuery.isError
      ? checkpointsQuery.error
      : null;
  const resolvedForkCheckpoints = forkCheckpointsError
    ? undefined
    : (forkDetailsQuery.data ?? checkpoints);

  const stepForkability = useMemo(() => {
    const map = new Map<string, StepForkabilityInfo>();
    for (const step of checkpoints?.steps ?? []) {
      map.set(step.step_name, {
        forkable: step.forkable,
        reason: step.non_forkable_reason ?? null,
        source: step.source,
      });
    }
    return map;
  }, [checkpoints]);

  const parsedInputOverrides = useMemo<{
    value: Record<string, unknown> | null;
    error: string | null;
  }>(() => {
    const trimmed = inputOverridesText.trim();
    if (!trimmed) return { value: null, error: null };
    try {
      const parsed: unknown = JSON.parse(trimmed);
      if (
        typeof parsed !== "object" ||
        parsed === null ||
        Array.isArray(parsed)
      ) {
        return {
          value: null,
          error: "Input overrides must be a JSON object (e.g. {\"key\": \"value\"}).",
        };
      }
      return { value: parsed as Record<string, unknown>, error: null };
    } catch (err) {
      return {
        value: null,
        error:
          err instanceof Error
            ? `Invalid JSON: ${err.message}`
            : "Invalid JSON in input overrides.",
      };
    }
  }, [inputOverridesText]);

  const forkModelOptions = useMemo(() => {
    const seen = new Set<string>();
    const add = (m?: string | null) => {
      if (m && !seen.has(m)) seen.add(m);
    };
    for (const route of resolvedForkCheckpoints?.tier_routes ?? []) {
      add(route.model);
      for (const fb of route.fallback_models ?? []) {
        add(fb);
      }
    }
    for (const step of runSteps) {
      add(step.model_used);
    }
    return Array.from(seen);
  }, [resolvedForkCheckpoints, runSteps]);

  const [isExportingTrace, setIsExportingTrace] = useState(false);

  async function handleExportTrace(format: RunExportFormat): Promise<void> {
    setIsExportingTrace(true);
    try {
      const result = await exportRunTrace(filename, format);
      triggerBlobDownload(result.blob, result.filename);
    } catch (err) {
      toastFailure(err);
    } finally {
      setIsExportingTrace(false);
    }
  }

  // "Fork from <step>" — forks from live checkpoint or persisted run log on a fresh run_id.
  const fork = useMutation({
    mutationFn: () =>
      forkRun(run?.run_id ?? filename, {
        from_step: forkFromStep,
        input_overrides: parsedInputOverrides.value ?? undefined,
        model_override: modelOverride.trim() || undefined,
        use_live_checkpoint: true,
      }),
    onSuccess: (resp) => {
      setForkSheetOpen(false);
      navigate(`/live/${encodeURIComponent(resp.run_id)}`);
    },
  });

  // Reset the suggested-fix checkbox to pre-selected whenever a new plan arrives.
  useEffect(() => {
    setApplyFix(Boolean(resumePlan?.suggested_model_override));
  }, [resumePlan?.run_id, resumePlan?.suggested_model_override]);

  // Hydrate input overrides once full fork snapshots arrive, unless the user
  // has already edited the field.
  useEffect(() => {
    if (
      !forkSheetOpen ||
      !forkFromStep ||
      inputOverridesDirty ||
      !forkDetailsQuery.data
    ) {
      return;
    }
    setInputOverridesText(
      snapshotTextForStep(forkDetailsQuery.data, forkFromStep)
    );
  }, [forkSheetOpen, forkFromStep, inputOverridesDirty, forkDetailsQuery.data]);

  // "Re-run from <step>" — resumes from the active checkpoint for the primary
  // failed step, or forks from the clicked step when targeting another failed step.
  const resume = useMutation({
    mutationFn: async (): Promise<{ run_id: string }> => {
      const target = resumeTargetStep ?? resumePlan?.failed_step ?? failedStepName;
      const isPrimary =
        !target || !resumePlan?.failed_step || target === resumePlan.failed_step;
      if (isPrimary) {
        return resumeRun(run?.run_id ?? filename, {
          model_override:
            applyFix && resumePlan?.suggested_model_override
              ? resumePlan.suggested_model_override
              : undefined,
        });
      }
      return forkRun(run?.run_id ?? filename, {
        from_step: target,
        use_live_checkpoint: true,
      });
    },
    onSuccess: (resp) => {
      setResumeSheetOpen(false);
      navigate(`/live/${encodeURIComponent(resp.run_id)}`);
    },
  });

  // "Replay with same inputs" — starts a NEW run of the same workflow with
  // the inputs captured in this run's log, then jumps to the live view.
  const replay = useMutation({
    mutationFn: () =>
      runWorkflow({
        workflow: run?.workflow_name ?? "",
        input_data: (run?.inputs ?? {}) as Record<string, unknown>,
      }),
    onSuccess: (resp) => navigate(`/live/${encodeURIComponent(resp.run_id)}`),
  });

  // Workflow YAML for the panel's second tab; fetched lazily on first open.
  const yamlQuery = useQuery({
    queryKey: ["workflow-editor", run?.workflow_name],
    queryFn: () => getWorkflowEditor(run?.workflow_name ?? ""),
    enabled: activeTab === "yaml" && Boolean(run?.workflow_name),
  });

  // Build step states from completed run data
  const stepStates = useMemo(() => buildStepStates(runSteps), [runSteps]);

  const edgeCounts = useMemo(
    () => recordedEdgeCounts(dag, runSteps),
    [dag, runSteps]
  );

  const kickbackEdges = useMemo(() => {
    if (!dag) return new Set<string>();
    const isReviewOrTest = (name: string) => /(review|test)/i.test(name);
    const isDevRework = (name: string) => /(rework|developer|generate|fix)/i.test(name);

    return new Set(
      dag.edges
        .filter((edge) => isReviewOrTest(edge.source) && isDevRework(edge.target))
        .map((edge) => `${edge.source}->${edge.target}`)
    );
  }, [dag]);

  if (isLoading) {
    return (
      <div className="flex h-full items-center justify-center text-xs text-el-muted">
        Loading run…
      </div>
    );
  }

  if (isError) {
    return (
      <div className="flex h-full items-center justify-center px-4 py-8">
        <InlineError
          className="w-full max-w-md"
          message="Couldn't load this run."
          error={error}
          onRetry={() => void refetch()}
        />
      </div>
    );
  }

  if (!run) {
    return (
      <div className="flex h-full items-center justify-center text-xs text-el-muted">
        Run not found
      </div>
    );
  }

  const successPercent = successPercentOf(run);
  const {
    blocked: replayBlocked,
    title: replayTitle,
    disabledReason: replayDisabledReason,
  } = replayStateOf(run, dag, apiDown, apiDownReason);

  const evalData = run.extra?.evaluation;
  const routing = run.extra?.routing;
  const evalPct = evalPctOf(evalData?.weighted_score);

  const evalTone = EVAL_TONE[evalToneFor(evalPct)];

  const resumeStepLabel = resumePlan?.failed_step ?? failedStepName;
  const resumeAvailable = Boolean(
    !apiDown && resumePlan?.available && resumeStepLabel
  );
  let resumeDisabledReason: string | null = null;
  if (isFailedRun && resumeStepLabel) {
    if (apiDown) {
      resumeDisabledReason = apiDownReason ?? "Backend API is unavailable.";
    } else if (resumePlanQuery.isError) {
      resumeDisabledReason =
        "Could not check checkpoint availability; use 'Replay with same inputs' to run from step 1.";
    } else if (!resumePlanQuery.isLoading && resumePlan && !resumePlan.available) {
      resumeDisabledReason =
        resumePlan.reason ?? "No active checkpoint is available for this run.";
    }
  }

  const suggestedModel = resumePlan?.suggested_model_override ?? null;
  const resumeSheetReason =
    resumePlan?.failure_reason || resumePlan?.failed_model ? (
      <>
        {resumePlan.failed_model ? (
          <>
            Step failed on <code>{resumePlan.failed_model}</code>
            {resumePlan.failure_reason ? `: ${resumePlan.failure_reason}` : ""}.{" "}
          </>
        ) : (
          <>Step failed: {resumePlan.failure_reason}. </>
        )}
        Review what this re-run reuses and dispatches. Nothing runs until you confirm.
      </>
    ) : undefined;

  const openResumeSheet = (stepName?: string) => {
    resume.reset();
    setResumeTargetStep(stepName ?? resumeStepLabel ?? null);
    setResumeSheetOpen(true);
  };

  const retryForkCheckpoints = () => {
    if (checkpointsQuery.isError) void checkpointsQuery.refetch();
    void forkDetailsQuery.refetch();
  };

  const openForkSheet = (stepName: string) => {
    fork.reset();
    setForkFromStep(stepName);
    setInputOverridesDirty(false);
    setInputOverridesText(snapshotTextForStep(forkDetailsQuery.data, stepName));
    setModelOverride("");
    setForkSheetOpen(true);
  };

  const handleForkStepChange = (stepName: string) => {
    fork.reset();
    setForkFromStep(stepName);
    setInputOverridesDirty(false);
    setInputOverridesText(snapshotTextForStep(forkDetailsQuery.data, stepName));
  };

  const handleInputOverridesChange = (next: string) => {
    setInputOverridesDirty(true);
    setInputOverridesText(next);
  };

  const forkedFromRun =
    (typeof run.extra?.forked_from_run === "string" && run.extra.forked_from_run) ||
    (typeof run.extra?.parent_run_id === "string" && run.extra.parent_run_id) ||
    null;
  const forkedFromStep =
    typeof run.extra?.forked_from_step === "string"
      ? run.extra.forked_from_step
      : null;

  const defaultForkStep =
    selectedStep ??
    checkpoints?.steps.find((s) => s.forkable)?.step_name ??
    runSteps[0]?.step_name ??
    null;
  const activeForkStepInfo =
    resolvedForkCheckpoints?.steps.find((s) => s.step_name === forkFromStep) ??
    null;

  const activeResumeStep = resumeTargetStep ?? resumeStepLabel;
  const isPrimaryResumeStep =
    !activeResumeStep ||
    !resumePlan?.failed_step ||
    activeResumeStep === resumePlan.failed_step;
  const targetResumeCheckpoint =
    !isPrimaryResumeStep && activeResumeStep
      ? (checkpoints?.steps.find((s) => s.step_name === activeResumeStep) ?? null)
      : null;
  const targetResumeRecord =
    !isPrimaryResumeStep && activeResumeStep
      ? (runSteps.find((s) => s.step_name === activeResumeStep) ?? null)
      : null;
  const nonPrimaryResumeReason =
    !isPrimaryResumeStep &&
    (targetResumeRecord?.error || targetResumeRecord?.model_used) ? (
      <>
        {targetResumeRecord.model_used ? (
          <>
            Step failed on <code>{targetResumeRecord.model_used}</code>
            {targetResumeRecord.error ? `: ${targetResumeRecord.error}` : ""}.{" "}
          </>
        ) : (
          <>Step failed: {targetResumeRecord.error}. </>
        )}
        Review what this re-run reuses and dispatches. Nothing runs until you confirm.
      </>
    ) : undefined;

  const showResumePrimary = Boolean(
    isFailedRun && resumeAvailable && resumeStepLabel
  );
  const replayDisabled =
    apiDown || replay.isPending || !run.workflow_name || replayBlocked;
  const showSecondaryMenu = Boolean(showResumePrimary || defaultForkStep);

  return (
    <div className="flex h-full flex-col overflow-hidden">
      {/* Header band (§11.4): identity, then state + key metrics on their own
          wrapping line, so the name never collapses in a narrow inspector;
          the close control stays top-right. */}
      <div className="flex items-start gap-3 border-b border-el-divider bg-el-surface px-4 py-3">
        <div className="min-w-0 flex-1">
          <h1
            className="truncate font-display text-[18px] font-semibold text-el-ink"
            style={{ letterSpacing: "-0.3px" }}
          >
            {run.workflow_name}
          </h1>
          <div className="mt-0.5 flex flex-wrap items-center gap-x-3 gap-y-1">
            <CopyId
              text={run.run_id}
              // ::after grows the 16px id line to a 32px hit area, mostly
              // downward into the band's padding (not over the title).
              className="relative text-micro after:absolute after:inset-x-0 after:-top-1 after:-bottom-3"
            />
            {forkedFromRun ? (
              <button
                type="button"
                data-testid="fork-lineage-link"
                onClick={() =>
                  navigate(`/runs/${encodeURIComponent(forkedFromRun)}`)
                }
                className="focus-ring inline-flex items-center gap-1 rounded-full border border-el-control-border bg-el-subtle px-2 py-0.5 text-micro text-el-secondary transition-colors hover:border-el-accent-strong hover:text-el-ink"
              >
                <GitBranch aria-hidden="true" className="size-3 text-el-accent" />
                <span>
                  Forked from{" "}
                  <code className="font-mono text-el-ink">{forkedFromRun}</code>
                  {forkedFromStep ? (
                    <>
                      {" "}
                      at <code className="font-mono">{forkedFromStep}</code>
                    </>
                  ) : null}
                </span>
              </button>
            ) : null}
          </div>
          <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-micro text-el-secondary">
            <StatusBadge status={run.status} />
            <span className="tabular-nums">
              <span className="text-el-muted">Duration </span>
              {run.total_duration_ms == null ? (
                <NoData />
              ) : (
                <DurationDisplay ms={run.total_duration_ms} />
              )}
            </span>
            <span className="tabular-nums">
              <span className="text-el-muted">Steps </span>
              {run.step_count ?? <NoData />}
              {run.failed_step_count ? (
                <span className="text-el-danger">
                  /{run.failed_step_count}
                  <span className="sr-only"> failed</span>
                </span>
              ) : null}
            </span>
            <span className="tabular-nums">
              <span className="text-el-muted">Step success </span>
              {successPercent === null ? (
                <NoData />
              ) : (
                <span
                  className={
                    successPercent > 85 ? "text-el-success" : "text-el-warning"
                  }
                >
                  {successPercent.toFixed(0)}%
                </span>
              )}
            </span>
          </div>
        </div>
        {onClose && (
          <Button
            type="button"
            variant="ghost"
            size="icon-sm"
            onClick={onClose}
            aria-label="Close inspector"
            title="Close (Esc)"
            className="h-9 w-9 flex-none"
          >
            <X aria-hidden="true" />
          </Button>
        )}
      </div>

      <Tabs
        value={activeTab}
        onValueChange={(value) => setActiveTab(value as "spans" | "yaml")}
        className="min-h-0 flex-1 gap-0 overflow-hidden"
      >
      {/* Action bar — one primary CTA + secondary action menu + spans/yaml tabs */}
      <div className="border-b border-el-divider bg-el-canvas px-4 py-2">
        <div className="flex flex-wrap items-center gap-2">
          {showResumePrimary && resumeStepLabel ? (
            <Button
              type="button"
              variant="default"
              size="sm"
              disabled={resume.isPending}
              title={`Resume from ${resumeStepLabel} reusing upstream checkpoints`}
              onClick={() => openResumeSheet(resumeStepLabel)}
              className="h-9"
            >
              <RotateCcw aria-hidden="true" />
              <span>
                Re-run from{" "}
                <code className="font-mono">{resumeStepLabel}</code>
              </span>
            </Button>
          ) : defaultForkStep ? (
            <Button
              type="button"
              variant="default"
              size="sm"
              disabled={apiDown || fork.isPending}
              title={
                apiDown
                  ? (apiDownReason ?? "Backend API is unavailable.")
                  : `Fork a new run starting from ${defaultForkStep}`
              }
              onClick={() => openForkSheet(defaultForkStep)}
              className="h-9"
            >
              <GitBranch aria-hidden="true" />
              <span>Fork from step</span>
            </Button>
          ) : (
            <Button
              type="button"
              variant="default"
              size="sm"
              disabled={replayDisabled}
              title={replayTitle}
              aria-describedby={replayDisabledReason ? replayReasonId : undefined}
              onClick={() => setReplayDialogOpen(true)}
              className="h-9"
            >
              <Play aria-hidden="true" />
              {replay.isPending ? "Replaying…" : "Replay with same inputs"}
            </Button>
          )}
          {forkedFromRun ? (
            <Button
              type="button"
              variant="outline"
              size="sm"
              data-testid="compare-with-parent-button"
              data-compare-with-parent=""
              disabled={apiDown}
              title={
                apiDown
                  ? (apiDownReason ?? "Backend API is unavailable.")
                  : `Compare trace against parent run ${forkedFromRun}`
              }
              onClick={() => {
                if (onCompareWithParent) {
                  onCompareWithParent(forkedFromRun, filename);
                } else {
                  setLocalComparePair({ runA: forkedFromRun, runB: filename });
                }
              }}
              className="h-9"
            >
              <GitCompareArrows aria-hidden="true" />
              <span>Compare with parent</span>
            </Button>
          ) : null}
          {showSecondaryMenu ? (
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="h-9 gap-1.5"
                >
                  <span>More actions</span>
                  <ChevronDown aria-hidden="true" className="size-3.5" />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="start" className="w-72">
                {showResumePrimary && defaultForkStep ? (
                  <DropdownMenuItem
                    disabled={apiDown || fork.isPending}
                    title={
                      apiDown
                        ? (apiDownReason ?? "Backend API is unavailable.")
                        : `Fork a new run starting from ${defaultForkStep}`
                    }
                    onSelect={() => openForkSheet(defaultForkStep)}
                    className="items-start gap-2.5 py-2"
                  >
                    <GitBranch
                      aria-hidden="true"
                      className="mt-0.5 size-4 text-el-secondary"
                    />
                    <div className="min-w-0">
                      <div className="text-xs font-medium text-el-ink">
                        Fork from step
                      </div>
                      <div className="text-micro text-el-muted">
                        Start a new run from any step with optional overrides.
                      </div>
                    </div>
                  </DropdownMenuItem>
                ) : null}
                {!showResumePrimary && isFailedRun && resumeStepLabel ? (
                  <DropdownMenuItem
                    disabled
                    title={resumeDisabledReason ?? "Checking checkpoint availability…"}
                    aria-describedby={
                      resumeDisabledReason ? resumeReasonId : undefined
                    }
                    className="items-start gap-2.5 py-2"
                  >
                    <RotateCcw
                      aria-hidden="true"
                      className="mt-0.5 size-4 text-el-secondary"
                    />
                    <div className="min-w-0">
                      <div className="text-xs font-medium text-el-ink">
                        Re-run from{" "}
                        <code className="font-mono">{resumeStepLabel}</code>
                      </div>
                      <div className="text-micro text-el-muted">
                        {resumeDisabledReason ?? "Checking checkpoint availability…"}
                      </div>
                    </div>
                  </DropdownMenuItem>
                ) : null}
                <DropdownMenuItem
                  disabled={replayDisabled}
                  title={replayTitle}
                  aria-describedby={
                    replayDisabledReason ? replayReasonId : undefined
                  }
                  onSelect={() => setReplayDialogOpen(true)}
                  className="items-start gap-2.5 py-2"
                >
                  <Play
                    aria-hidden="true"
                    className="mt-0.5 size-4 text-el-secondary"
                  />
                  <div className="min-w-0">
                    <div className="text-xs font-medium text-el-ink">
                      {replay.isPending ? "Replaying…" : "Replay with same inputs"}
                    </div>
                    <div className="text-micro text-el-muted">
                      Run from step 1 using the original captured inputs.
                    </div>
                  </div>
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          ) : null}
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={apiDown || isExportingTrace}
                className="h-9"
              >
                <Download aria-hidden="true" className="size-3.5" />
                <span>{isExportingTrace ? "Exporting…" : "Export"}</span>
                <ChevronDown aria-hidden="true" className="size-3.5" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="start" className="w-40">
              <DropdownMenuItem onSelect={() => void handleExportTrace("json")}>
                Download JSON
              </DropdownMenuItem>
              <DropdownMenuItem onSelect={() => void handleExportTrace("csv")}>
                Download CSV
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
          <TabsList
            aria-label="Run detail views"
            className="ml-auto flex items-center gap-1 border-b-0"
          >
            {(["spans", "yaml"] as const).map((tab) => (
              <TabsTrigger
                key={tab}
                value={tab}
                className="min-h-9 h-auto flex-none px-3 text-xs font-normal text-el-muted hover:text-el-ink data-[state=active]:border-el-accent data-[state=active]:text-el-ink"
              >
                {tab === "spans" ? "Spans" : "YAML"}
              </TabsTrigger>
            ))}
          </TabsList>
        </div>
        {resumeDisabledReason ? (
          <p id={resumeReasonId} className="mt-1 text-micro text-el-muted">
            {resumeDisabledReason}
          </p>
        ) : null}
        {replayDisabledReason ? (
          <p id={replayReasonId} className="mt-1 text-micro text-el-muted">
            {replayDisabledReason}
          </p>
        ) : null}
        {replay.isError && (
          <InlineError
            className="mt-2"
            message="Replay failed; this run is unchanged."
            error={replay.error}
          />
        )}
      </div>

      <TabsContent
        value="yaml"
        className="flex min-h-0 flex-1 flex-col overflow-hidden focus-ring-inset data-[state=inactive]:hidden"
      >
        <YamlTabBody workflowName={run.workflow_name} yamlQuery={yamlQuery} />
      </TabsContent>

      {/* Spans tab — DAG, evaluation, and step detail. "aside" keeps a single
          scrollable column that fits the ~520px inspector; "page" spreads the
          cards across two columns like the pre-redesign full-page route.
          auto-rows-max: below xl the cards stack in one column, and with
          `auto` rows the overflow-hidden DAG card (min-content 0) collapsed to
          its 2px border once the column outgrew the scroll box. items-start
          keeps the DAG card from stretching to the tall right column at xl. */}
      <TabsContent
        value="spans"
        data-testid={`run-detail-${layout}-layout`}
        className={
          layout === "page"
            ? "grid min-h-0 flex-1 auto-rows-max grid-cols-1 content-start items-start gap-3 overflow-y-auto p-3 focus-ring-inset data-[state=inactive]:hidden xl:grid-cols-[minmax(0,1.25fr)_minmax(0,1fr)]"
            : "min-h-0 flex-1 space-y-3 overflow-y-auto p-3 focus-ring-inset data-[state=inactive]:hidden"
        }
      >
        <DetailCard title="Workflow DAG">
          <DagPane
            layout={layout}
            dag={dag}
            dagLoading={dagLoading}
            dagError={dagError}
            dagErrorValue={dagErrorValue}
            stepStates={stepStates}
            edgeCounts={edgeCounts}
            kickbackEdges={kickbackEdges}
            onNodeClick={setSelectedStep}
          />
        </DetailCard>

        <div className={layout === "page" ? "space-y-3" : "contents"}>
        {routing && <RoutingProvenanceCard routing={routing} />}
        {evalData && evalPct !== null && (
          <EvaluationSummaryCard
            evalData={evalData}
            evalPct={evalPct}
            evalTone={evalTone}
          />
        )}

        {evalData && (
          <DetailCard title="Score detail">
            <div className="p-3">
              <EvaluationRubricAccordion filename={filename} />
            </div>
          </DetailCard>
        )}

        <DetailCard title={`Steps · ${run.steps.length}`}>
          <div className="p-2">
            <RunDetailSteps
              steps={run.steps}
              selectedStep={selectedStep}
              onSelectStep={setSelectedStep}
              onResumeFromStep={
                isFailedRun && resumeStepLabel
                  ? (stepName) => openResumeSheet(stepName)
                  : undefined
              }
              resumeAvailable={resumeAvailable}
              resumeDisabledReason={resumeDisabledReason}
              onForkFromStep={!apiDown ? openForkSheet : undefined}
              stepForkability={stepForkability}
            />
          </div>
        </DetailCard>
        </div>
      </TabsContent>
      </Tabs>

      {isFailedRun && activeResumeStep ? (
        <ReRunSheet
          open={resumeSheetOpen}
          onOpenChange={(open) => {
            setResumeSheetOpen(open);
            if (!open) resume.reset();
          }}
          onConfirm={() => resume.mutate()}
          fromStep={activeResumeStep}
          reason={isPrimaryResumeStep ? resumeSheetReason : nonPrimaryResumeReason}
          fix={
            isPrimaryResumeStep && suggestedModel
              ? {
                  label: (
                    <>
                      Use routed fallback model <code>{suggestedModel}</code>{" "}
                      for remaining steps
                    </>
                  ),
                  checked: applyFix,
                  onCheckedChange: setApplyFix,
                }
              : undefined
          }
          reuses={
            isPrimaryResumeStep
              ? resumePlan
                ? resumePlan.reused_artifacts
                : null
              : targetResumeCheckpoint
                ? targetResumeCheckpoint.reused_artifacts
                : null
          }
          dispatches={
            isPrimaryResumeStep
              ? resumePlan
                ? resumePlan.downstream_steps.map((step) => ({
                    stepName: step.step_name,
                    tier: step.tier ?? null,
                  }))
                : null
              : targetResumeCheckpoint
                ? targetResumeCheckpoint.downstream_steps.map((step) => ({
                    stepName: step.step_name,
                    tier: step.tier ?? null,
                  }))
                : [
                    {
                      stepName: activeResumeStep,
                      tier: targetResumeRecord?.tier ?? null,
                    },
                  ]
          }
          routes={
            isPrimaryResumeStep
              ? resumePlan?.tier_routes.map((route) => ({
                  tier: route.tier,
                  model:
                    applyFix && suggestedModel ? suggestedModel : route.model,
                  note: route.note ?? null,
                }))
              : checkpoints?.tier_routes.map((route) => ({
                  tier: route.tier,
                  model: route.model,
                  note: route.note ?? null,
                }))
          }
          submitting={resume.isPending}
          error={
            resume.isError
              ? resume.error instanceof Error
                ? resume.error.message
                : "Failed to dispatch resumed run."
              : null
          }
        />
      ) : null}

      {forkFromStep ? (
        <ReRunSheet
          mode="fork"
          open={forkSheetOpen}
          onOpenChange={(open) => {
            setForkSheetOpen(open);
            if (!open) fork.reset();
          }}
          onConfirm={() => fork.mutate()}
          fromStep={forkFromStep}
          loadingCheckpoints={forkCheckpointsLoading}
          checkpointsError={forkCheckpointsError}
          onRetryCheckpoints={retryForkCheckpoints}
          sourceBadge={
            forkCheckpointsError || !resolvedForkCheckpoints
              ? undefined
              : activeForkStepInfo
                ? {
                    source: activeForkStepInfo.source,
                    checkpointId: activeForkStepInfo.checkpoint_id ?? null,
                  }
                : { source: resolvedForkCheckpoints.default_source }
          }
          stepOptions={
            forkCheckpointsError || !resolvedForkCheckpoints
              ? undefined
              : resolvedForkCheckpoints.steps.map((s) => ({
                  stepName: s.step_name,
                  status: s.status,
                  forkable: s.forkable,
                  nonForkableReason: s.non_forkable_reason ?? null,
                  source: s.source,
                }))
          }
          onFromStepChange={handleForkStepChange}
          changedFiles={
            forkCheckpointsError
              ? []
              : (resolvedForkCheckpoints?.changed_files ?? [])
          }
          changedFilesNotice={
            forkCheckpointsError
              ? null
              : (resolvedForkCheckpoints?.changed_files_notice ?? null)
          }
          inputOverridesText={inputOverridesText}
          onInputOverridesTextChange={handleInputOverridesChange}
          inputOverridesError={parsedInputOverrides.error}
          modelOverride={modelOverride}
          onModelOverrideChange={setModelOverride}
          modelOptions={forkModelOptions}
          reuses={
            forkCheckpointsError || !activeForkStepInfo
              ? null
              : activeForkStepInfo.reused_artifacts
          }
          dispatches={
            forkCheckpointsError || !activeForkStepInfo
              ? null
              : activeForkStepInfo.downstream_steps.map((step) => ({
                  stepName: step.step_name,
                  tier: step.tier ?? null,
                }))
          }
          routes={
            forkCheckpointsError
              ? undefined
              : resolvedForkCheckpoints?.tier_routes.map((route) => ({
                  tier: route.tier,
                  model: modelOverride.trim() || route.model,
                  note: route.note ?? null,
                }))
          }
          submitting={fork.isPending}
          error={
            fork.isError
              ? fork.error instanceof Error
                ? fork.error.message
                : "Failed to dispatch forked run."
              : null
          }
        />
      ) : null}

      <Sheet
        open={localComparePair !== null}
        onOpenChange={(open) => {
          if (!open) setLocalComparePair(null);
        }}
      >
        <SheetContent
          showCloseButton={false}
          aria-describedby={undefined}
          className="gap-0 bg-el-canvas p-0 data-[side=right]:w-full sm:data-[side=right]:max-w-3xl"
        >
          <SheetTitle className="sr-only">Compare run with its parent</SheetTitle>
          {localComparePair ? (
            <RunTraceDiffDrawer
              runA={localComparePair.runA}
              runB={localComparePair.runB}
              onSwap={() =>
                setLocalComparePair((prev) =>
                  prev ? { runA: prev.runB, runB: prev.runA } : prev
                )
              }
              onClose={() => setLocalComparePair(null)}
            />
          ) : null}
        </SheetContent>
      </Sheet>

      <AlertDialog open={replayDialogOpen} onOpenChange={setReplayDialogOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Start a new run?</AlertDialogTitle>
            <AlertDialogDescription>
              This will execute {run.workflow_name} again using the captured
              inputs from {run.run_id}. Provider calls and usage may occur.
              The existing run remains unchanged.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              onClick={() => {
                // CLI equivalent: the same workflow with the captured
                // inputs saved to a JSON file (`agentic run --input`).
                setCli(`agentic run ${run.workflow_name} --input <inputs.json>`);
                replay.mutate();
              }}
            >
              Start replay
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
