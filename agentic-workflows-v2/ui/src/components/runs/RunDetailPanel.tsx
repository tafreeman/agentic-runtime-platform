import { useEffect, useId, useMemo, useState } from "react";
import { Play, RotateCcw, X } from "lucide-react";
import { useNavigate } from "react-router-dom";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useRunDetail } from "../../hooks/useRuns";
import { useWorkflowDAG } from "../../hooks/useWorkflows";
import { useCli } from "../../hooks/useCli";
import { useApiAvailability } from "../../hooks/useApiAvailability";
import {
  getRunResumePlan,
  getWorkflowEditor,
  resumeRun,
  runWorkflow,
} from "../../api/client";
import RunDetailSteps from "./RunDetail";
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
  AlertDialogTrigger,
} from "../ui/alert-dialog";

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
  const [applyFix, setApplyFix] = useState(true);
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

  // Reset the suggested-fix checkbox to pre-selected whenever a new plan arrives.
  useEffect(() => {
    setApplyFix(Boolean(resumePlan?.suggested_model_override));
  }, [resumePlan?.run_id, resumePlan?.suggested_model_override]);

  // "Re-run from <step>" — resumes from the active checkpoint and streams on /live/{run_id}.
  const resume = useMutation({
    mutationFn: () =>
      resumeRun(run?.run_id ?? filename, {
        model_override:
          applyFix && resumePlan?.suggested_model_override
            ? resumePlan.suggested_model_override
            : undefined,
      }),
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

  const openResumeSheet = () => {
    resume.reset();
    setResumeSheetOpen(true);
  };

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
          <div className="mt-0.5">
            <CopyId
              text={run.run_id}
              // ::after grows the 16px id line to a 32px hit area, mostly
              // downward into the band's padding (not over the title).
              className="relative text-micro after:absolute after:inset-x-0 after:-top-1 after:-bottom-3"
            />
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
      {/* Action bar — resume + replay + spans/yaml tabs, per the design kit inspector */}
      <div className="border-b border-el-divider bg-el-canvas px-4 py-2">
        <div className="flex flex-wrap items-center gap-2">
          {isFailedRun && resumeStepLabel ? (
            <Button
              type="button"
              variant="default"
              size="sm"
              disabled={!resumeAvailable || resume.isPending}
              title={
                resumeAvailable
                  ? `Resume from ${resumeStepLabel} reusing upstream checkpoints`
                  : (resumeDisabledReason ?? "Checking checkpoint availability…")
              }
              aria-describedby={
                resumeDisabledReason ? resumeReasonId : undefined
              }
              onClick={openResumeSheet}
              className="h-9"
            >
              <RotateCcw aria-hidden="true" />
              <span>
                Re-run from{" "}
                <code className="font-mono">{resumeStepLabel}</code>
              </span>
            </Button>
          ) : null}
          <AlertDialog>
            <AlertDialogTrigger asChild>
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={
                  apiDown || replay.isPending || !run.workflow_name || replayBlocked
                }
                title={replayTitle}
                aria-describedby={replayDisabledReason ? replayReasonId : undefined}
                className="h-9"
              >
                <Play aria-hidden="true" />
                {replay.isPending ? "Replaying…" : "Replay with same inputs"}
              </Button>
            </AlertDialogTrigger>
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
                  ? () => openResumeSheet()
                  : undefined
              }
              resumeAvailable={resumeAvailable}
              resumeDisabledReason={resumeDisabledReason}
            />
          </div>
        </DetailCard>
        </div>
      </TabsContent>
      </Tabs>

      {isFailedRun && resumeStepLabel ? (
        <ReRunSheet
          open={resumeSheetOpen}
          onOpenChange={(open) => {
            setResumeSheetOpen(open);
            if (!open) resume.reset();
          }}
          onConfirm={() => {
            setCli(`agentic resume ${run.run_id}`);
            resume.mutate();
          }}
          fromStep={resumeStepLabel}
          reason={resumeSheetReason}
          fix={
            suggestedModel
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
          reuses={resumePlan ? resumePlan.reused_artifacts : null}
          dispatches={
            resumePlan
              ? resumePlan.downstream_steps.map((step) => ({
                  stepName: step.step_name,
                  tier: step.tier ?? null,
                }))
              : null
          }
          routes={resumePlan?.tier_routes.map((route) => ({
            tier: route.tier,
            model:
              applyFix && suggestedModel ? suggestedModel : route.model,
            note: route.note ?? null,
          }))}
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
    </div>
  );
}
