import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useParams, useNavigate } from "react-router-dom";
import {
  ArrowLeft,
  ChevronDown,
  ChevronRight,
  CircleDot,
  RotateCw,
  Square,
  TriangleAlert,
} from "lucide-react";
import { toast } from "sonner";
import { cancelRun } from "../api/client";
import { useWorkflowStream } from "../hooks/useWorkflowStream";
import { useRuns } from "../hooks/useRuns";
import { useSafeBack } from "../hooks/useSafeBack";
import { useWorkflowDAG } from "../hooks/useWorkflows";
import type { StepState } from "../hooks/useWorkflowStream";
import WorkflowDAG from "../components/dag/WorkflowDAG";
import StepLogPanel from "../components/live/StepLogPanel";
import LiveStepDetails from "../components/live/LiveStepDetails";
import TokenCounter from "../components/live/TokenCounter";
import StatusBadge from "../components/common/StatusBadge";
import Scoreline from "../components/common/Scoreline";
import TierMark from "../components/common/TierMark";
import {
  ApprovalGate,
  type ApprovalGateState,
} from "../components/el/ApprovalGate";
import { ScrollableRegion } from "../components/ui/scrollable-region";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "../components/ui/alert-dialog";
import BTopBar from "../components/layout/BTopBar";
import InlineError from "../components/states/InlineError";
import NoData from "../components/states/NoData";
import { describeApiError, describeStreamError } from "../lib/apiErrors";
import type { EvaluationResult } from "../api/types";
import { kickbackEdgeIds } from "../lib/dagEdges";
import {
  countFinishedSteps,
  earliestStartMs,
  findRunningStep,
  formatElapsed,
  inferWorkflowName,
  liveEdgeCounts,
  runMetaParts,
} from "./live/liveRunModel";
import StreamErrorBanner from "./live/StreamErrorBanner";
import {
  useElapsedClock,
  useFollowRunningStep,
  useRecordedRunStatus,
} from "./live/useLiveRunState";

/**
 * Bar fill geometry: a full-width fill scaled on X from the left edge, so a
 * changing value animates `transform` (compositor-only) instead of `width`.
 * Reduced motion drops the transition and jumps straight to the new value.
 */
const BAR_FILL_CLASS =
  "h-full w-full origin-left transition-transform duration-150 ease-out motion-reduce:transition-none";

function barFillStyle(percent: number): { transform: string } {
  const clamped = Math.max(0, Math.min(100, percent));
  return { transform: `scaleX(${clamped / 100})` };
}

/** Panel chrome shared by the editorial live panels: 8px radius, hairline. */
const CARD_CLASS = "rounded-lg border border-el-divider bg-el-surface";

/** Small metadata chip: 4px radius, hairline. */
const CHIP_CLASS = "rounded-md border border-el-divider";

/** Panel heading: sans, sentence case (no tracked mono overlines). */
const PANEL_HEADING_CLASS = "m-0 font-sans text-xs font-semibold text-el-ink";


export default function LivePage() {
  const { runId } = useParams<{ runId: string }>();
  // "/live/latest" is a deep-link alias (sidebar, palette, g-e) — the stream
  // endpoint has no "latest" run id (the server accepts the socket and holds
  // it open forever), so resolve it to a real run before mounting the stream.
  if (runId === "latest") return <LatestRunGate />;
  return <LiveRunView runId={runId} />;
}

/**
 * Resolves the "/live/latest" alias: finds the newest running run from the
 * (polling) runs list and replaces the URL with its real id. While nothing is
 * active it renders an idle card instead of a stream that can never connect.
 */
function LatestRunGate() {
  const navigate = useNavigate();
  const { data: runs, isLoading, isError, error, refetch } = useRuns();

  const activeRun = useMemo(
    () =>
      (runs ?? []).find(
        (r) => r.status === "running" || r.status === "in_progress"
      ),
    [runs]
  );

  useEffect(() => {
    if (!activeRun) return;
    const id = activeRun.run_id ?? activeRun.filename;
    navigate(`/live/${encodeURIComponent(id)}`, { replace: true });
  }, [activeRun, navigate]);

  const resolving = isLoading || Boolean(activeRun);

  return (
    <div className="flex h-full flex-col">
      <BTopBar path="live/latest" />
      <div className="flex flex-1 items-center justify-center bg-el-canvas p-[18px]">
        {!resolving && isError ? (
          <InlineError
            message="Couldn't load runs."
            error={error}
            onRetry={() => void refetch?.()}
            className="max-w-lg"
          />
        ) : (
          <div
            className={`${CARD_CLASS} px-[28px] py-[24px] text-center`}
            data-testid="live-idle-card"
          >
            {resolving ? (
              <div className="text-xs text-el-muted">
                Resolving the latest run…
              </div>
            ) : (
              <>
                <div className="text-xs text-el-muted">
                  No active run — start one from a workflow.
                </div>
                <Link
                  to="/workflows"
                  aria-label="Go to workflows"
                  data-testid="live-idle-workflows-link"
                  className="focus-ring mt-3 inline-flex min-h-9 items-center rounded-md px-2 text-xs font-semibold text-el-ink underline underline-offset-2 hover:text-el-accent-strong"
                >
                  Go to workflows →
                </Link>
              </>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

function LiveRunView({ runId }: Readonly<{ runId: string | undefined }>) {
  const navigate = useNavigate();
  const goBack = useSafeBack("/runs");
  const {
    stepStates: streamStepStates,
    events,
    workflowStatus: streamWorkflowStatus,
    evaluation,
    error,
    errorKind,
    reconnecting,
    reconnectAttempt,
    maxReconnectAttempts,
    reconnect,
    pendingApprovals = [],
    resolvedApproval = null,
    submittingApproval = null,
    approvalError = null,
    decideApproval,
  } = useWorkflowStream(
    runId ?? null
  );
  const activeApproval = pendingApprovals[0] ?? null;
  const activeApprovalState: ApprovalGateState =
    activeApproval && submittingApproval?.id === activeApproval.approval_id
      ? submittingApproval.decision === "denied"
        ? "denying"
        : "approving"
      : "waiting";
  const activeApprovalError =
    activeApproval && approvalError?.approvalId === activeApproval.approval_id
      ? approvalError
      : null;

  const workflowName = events.find((e) => e.type === "workflow_start");
  const inferredName = useMemo(() => inferWorkflowName(runId), [runId]);
  const wfName =
    workflowName?.type === "workflow_start"
      ? workflowName.workflow_name
      : inferredName;
  const {
    data: dag,
    isLoading: dagLoading,
    isError: dagIsError,
    error: dagError,
    refetch: refetchDag,
  } = useWorkflowDAG(wfName);

  const edgeCounts = useMemo(() => liveEdgeCounts(dag, events), [dag, events]);

  const kickbackEdges = useMemo(
    () => (dag ? kickbackEdgeIds(dag.edges) : new Set<string>()),
    [dag]
  );

  const {
    permanentRun,
    workflowStatus,
    isActive,
    stepStates: reconciledStepStates,
    refetchPermanentRuns,
  } = useRecordedRunStatus({
    runId,
    wfName,
    streamWorkflowStatus,
    errorKind,
    stepStates: streamStepStates,
  });
  const stepStates = reconciledStepStates ?? streamStepStates;

  const isTerminalWorkflow =
    workflowStatus === "cancelled" ||
    workflowStatus === "failed" ||
    workflowStatus === "completed";

  // Step progress counter
  const completedCount = useMemo(
    () => countFinishedSteps(stepStates),
    [stepStates]
  );

  const totalSteps = dag?.nodes.length ?? 0;
  const progressPct =
    totalSteps > 0 ? Math.round((completedCount / totalSteps) * 100) : 0;

  const runningStep = useMemo(() => findRunningStep(stepStates), [stepStates]);

  const [selectedStep, setSelectedStep] = useFollowRunningStep(runningStep);

  const canStopRun =
    Boolean(runId) &&
    (isActive ||
      (workflowStatus === "error" && errorKind === "connection"));

  const [isCancelling, setIsCancelling] = useState(false);
  const [stopDialogOpen, setStopDialogOpen] = useState(false);

  useEffect(() => {
    setIsCancelling(false);
    setStopDialogOpen(false);
  }, [runId]);

  useEffect(() => {
    if (!canStopRun) {
      setIsCancelling(false);
      setStopDialogOpen(false);
    }
  }, [canStopRun]);

  const handleStopRun = useCallback(async () => {
    if (!runId || isCancelling || !canStopRun) return;
    setIsCancelling(true);
    try {
      await cancelRun(runId);
      if (workflowStatus === "error" && errorKind === "connection") {
        void refetchPermanentRuns?.();
      }
    } catch (err) {
      const { status, summary } = describeApiError(err);
      // 409 means the run finished just before the click landed; the stream or
      // the recorded-run poll settles it.
      setIsCancelling(false);
      if (status === 409) {
        void refetchPermanentRuns?.();
      } else {
        toast.error(`Couldn't stop the run. ${summary}`);
      }
    }
  }, [
    runId,
    isCancelling,
    canStopRun,
    workflowStatus,
    errorKind,
    refetchPermanentRuns,
  ]);

  // Wall-clock elapsed from the first step start; ticks while the run is live,
  // freezes once a terminal status arrives.
  const startTimeMs = useMemo(() => earliestStartMs(stepStates), [stepStates]);

  const nowMs = useElapsedClock(isActive, startTimeMs);

  // No step has started yet → elapsed is unknown, not 0:00.
  const elapsedFmt =
    startTimeMs === null ? null : formatElapsed(nowMs - startTimeMs);

  // The step driving the ACTIVE STEP card: the selected one, else whatever runs.
  const focusName = selectedStep ?? runningStep;
  const focusStep: StepState | undefined = focusName
    ? stepStates.get(focusName)
    : undefined;

  // Human copy for a stream failure — what failed, whether the data on
  // screen still holds, and how to recover. Never the raw socket/server text.
  const streamError = error
    ? describeStreamError(error, errorKind ?? "server", {
        hasSteps: stepStates.size > 0,
      })
    : null;
  const isConnectionLoss = streamError?.canReconnect ?? false;

  // Run-header subtitle suffix; empty in practice today (see runMetaParts).
  const runMeta = useMemo(() => runMetaParts(dag), [dag]);

  return (
    <div className="flex h-full flex-col">
      <BTopBar path={`live/${runId ?? ""}`}>
        <button
          type="button"
          aria-label="Go back"
          onClick={goBack}
          className="focus-ring inline-flex h-9 items-center gap-1.5 rounded-md px-2 text-xs text-el-secondary transition-colors hover:bg-el-hover hover:text-el-ink"
        >
          <ArrowLeft aria-hidden="true" className="h-3 w-3" />
          <span>Back</span>
        </button>
        {canStopRun && (
          <button
            type="button"
            data-testid="stop-run-button"
            disabled={isCancelling}
            onClick={() => setStopDialogOpen(true)}
            className="focus-ring inline-flex h-8 items-center gap-1.5 rounded-md border border-el-danger bg-el-surface px-2.5 text-xs font-medium text-el-danger transition-colors hover:bg-el-danger-soft disabled:cursor-not-allowed disabled:opacity-60"
          >
            <Square aria-hidden="true" className="h-3 w-3" />
            <span>{isCancelling ? "Stopping…" : "Stop run"}</span>
          </button>
        )}
      </BTopBar>

      {workflowStatus === "evaluating" && (
        <div role="status" className="flex items-center gap-1.5 border-b border-el-info bg-el-info-soft px-4 py-1.5 text-xs text-el-info">
          <CircleDot aria-hidden="true" className="size-3.5 flex-none" />
          Scoring the workflow output…
        </div>
      )}
      {reconnecting && !streamError && isActive && (
        <div
          role="status"
          aria-live="polite"
          data-testid="stream-reconnecting-banner"
          className="flex items-center gap-2 border-b border-el-warning bg-el-warning-soft px-4 py-2 text-xs text-el-warning"
        >
          <RotateCw
            aria-hidden="true"
            className="size-3.5 flex-none animate-spin motion-reduce:animate-none"
          />
          <span>
            Live stream disconnected — reconnecting (attempt {reconnectAttempt ?? 1} of{" "}
            {maxReconnectAttempts ?? 5})…
          </span>
        </div>
      )}
      {streamError && (
        <StreamErrorBanner
          streamError={streamError}
          isConnectionLoss={isConnectionLoss}
          reconnect={reconnect}
        />
      )}

      {/* Content — editorial two-column live layout */}
      <div className="flex-1 overflow-y-auto bg-el-canvas p-[18px]">
        <div className="grid grid-cols-1 gap-[18px] lg:grid-cols-[1.62fr_1fr]">
          {/* Left column: approval gate (when waiting), run header + DAG, then stat tiles */}
          <div className="flex min-w-0 flex-col gap-[14px]">
            {activeApproval ? (
              <ApprovalGate
                as="h2"
                toolName={activeApproval.tool_name}
                maskedArguments={activeApproval.arguments}
                argumentsTruncated={activeApproval.arguments_truncated}
                truncatedKeys={activeApproval.truncated_keys}
                pendingCount={pendingApprovals.length}
                expiresAt={activeApproval.expires_at}
                stepName={activeApproval.step_name}
                state={activeApprovalState}
                error={activeApprovalError?.error}
                errorMessage={
                  activeApprovalError
                    ? activeApprovalError.decision === "denied"
                      ? "Couldn't deny tool call."
                      : "Couldn't approve tool call."
                    : undefined
                }
                onRetry={
                  activeApprovalError
                    ? () => {
                        void decideApproval?.(
                          activeApprovalError.approvalId,
                          activeApprovalError.decision,
                        );
                      }
                    : undefined
                }
                onApprove={() => {
                  void decideApproval?.(activeApproval.approval_id, "approved");
                }}
                onDeny={() => {
                  void decideApproval?.(activeApproval.approval_id, "denied");
                }}
              />
            ) : resolvedApproval ? (
              <ApprovalGate
                as="h2"
                toolName={resolvedApproval.toolName}
                state={resolvedApproval.state}
                autoFocus={false}
                onApprove={() => {}}
                onDeny={() => {}}
              />
            ) : null}

            <div className={`${CARD_CLASS} p-[16px_18px]`}>
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <h1
                    data-testid="run-id"
                    data-run-id={runId ?? ""}
                    className="truncate font-display text-[15px] font-semibold text-el-ink"
                  >
                    {wfName ?? "live execution"}
                  </h1>
                  <div className="mt-[3px] truncate font-mono text-micro text-el-muted">
                    {runId ?? "—"}
                    {runMeta.map((part, i) => (
                      <span key={`${i}-${part}`}> · {part}</span>
                    ))}
                  </div>
                </div>
                <div className="shrink-0 text-right">
                  <div className="font-display text-[20px] font-semibold tabular-nums text-el-ink">
                    {elapsedFmt ?? <NoData />}
                  </div>
                  <div className="text-micro text-el-muted">Elapsed</div>
                </div>
              </div>

              <div className="mt-[14px] flex items-center gap-3">
                <span data-testid="workflow-status">
                  <StatusBadge status={workflowStatus} pulse={isActive} />
                </span>
                {totalSteps > 0 && (
                  <span className="text-micro tabular-nums text-el-muted">
                    {completedCount}/{totalSteps} steps
                  </span>
                )}
                {permanentRun && (
                  <Link
                    to={`/runs/${encodeURIComponent(permanentRun.filename)}`}
                    className="focus-ring relative ml-auto rounded-sm text-xs font-semibold text-el-ink underline-offset-2 after:absolute after:-inset-x-1 after:-inset-y-3 hover:text-el-accent-strong hover:underline"
                  >
                    Open run record →
                  </Link>
                )}
              </div>

              {/* Progress bar — the view's one accent mark. Decorative: the
                  "N/M steps" text beside the status pill carries the value. */}
              <div
                aria-hidden="true"
                className="mt-[12px] h-[4px] overflow-hidden rounded-sm bg-el-hover"
              >
                <div
                  className={`${BAR_FILL_CLASS} bg-el-accent`}
                  style={barFillStyle(progressPct)}
                />
              </div>

              {/* Live DAG — ReactFlow stays the engine */}
              <div className="mt-[16px] h-[330px] min-w-0 lg:h-[440px]">
                {dag ? (
                  <WorkflowDAG
                    dagNodes={dag.nodes}
                    dagEdges={dag.edges}
                    stepStates={stepStates}
                    edgeCounts={edgeCounts}
                    kickbackEdges={kickbackEdges}
                    disconnected={workflowStatus === "error"}
                    workflowTerminal={isTerminalWorkflow}
                    onNodeClick={setSelectedStep}
                  />
                ) : dagLoading && wfName ? (
                  <div className="flex h-full items-center justify-center">
                    <div className="h-32 w-full max-w-sm animate-pulse rounded-none bg-el-subtle motion-reduce:animate-none" />
                  </div>
                ) : dagIsError ? (
                  <div className="flex h-full items-center justify-center px-4">
                    <InlineError
                      message="Couldn't load the workflow graph."
                      error={dagError}
                      onRetry={() => void refetchDag?.()}
                      className="max-w-lg"
                    />
                  </div>
                ) : (
                  <div className="flex h-full items-center justify-center text-xs text-el-muted">
                    {workflowStatus === "connecting"
                      ? "Connecting to the run…"
                      : "Waiting for the workflow graph…"}
                  </div>
                )}
              </div>
            </div>

            {/* Run progress as a ruled scoreline (§11.1), not KPI tiles. */}
            <Scoreline
              label="run progress"
              items={[
                { label: "Tokens", value: <TokenCounter events={events} variant="stat" /> },
                {
                  label: "Steps done",
                  value:
                    totalSteps === 0 && completedCount === 0 ? (
                      <NoData />
                    ) : (
                      <>
                        {completedCount}
                        <span className="text-[20px] text-el-muted">
                          /{totalSteps > 0 ? totalSteps : <NoData />}
                        </span>
                      </>
                    ),
                },
              ]}
            />
          </div>

          {/* Right column: active step, event log, evaluation */}
          <div className="flex min-w-0 flex-col gap-[14px]">
            <ActiveStepCard focusName={focusName} step={focusStep} />

            <div
              className={`flex min-h-[200px] flex-1 flex-col ${CARD_CLASS} p-[14px_16px]`}
            >
              <StepLogPanel events={events} selectedStep={selectedStep} />
            </div>

            {evaluation && (
              <EvaluationCard
                evaluation={evaluation}
                onOpenScorecard={() => {
                  const target = permanentRun?.filename || runId;
                  navigate(
                    target
                      ? `/evaluations?run=${encodeURIComponent(target)}`
                      : "/evaluations"
                  );
                }}
              />
            )}

            {/* Expandable per-step drill-down list, behind the active-step card */}
            <div className={`${CARD_CLASS} p-[14px_16px]`}>
              <h2 className={`mb-[10px] ${PANEL_HEADING_CLASS}`}>Step details</h2>
              <LiveStepDetails
                stepStates={stepStates}
                stepOrder={dag?.nodes.map((n) => n.id)}
                selectedStep={selectedStep}
                onSelectStep={setSelectedStep}
              />
            </div>
          </div>
        </div>
      </div>

      <AlertDialog open={stopDialogOpen} onOpenChange={setStopDialogOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Stop this run?</AlertDialogTitle>
            <AlertDialogDescription>
              This will cancel{" "}
              <span className="font-medium text-el-ink">
                {wfName ?? "this workflow"}
              </span>{" "}
              (<code className="font-mono text-xs">{runId}</code>). Any
              in-progress steps will be stopped and remaining steps will be
              skipped.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Keep running</AlertDialogCancel>
            <AlertDialogAction
              variant="destructive"
              data-testid="confirm-stop-run-button"
              onClick={() => {
                void handleStopRun();
              }}
            >
              Stop run
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}

/**
 * ACTIVE STEP card — focus label, agent/tier/model chips, and the streaming
 * output text with a pulsing cursor while the step is still running.
 */
function ActiveStepCard({
  focusName,
  step,
}: Readonly<{ focusName: string | null; step: StepState | undefined }>) {
  const isRunning = step?.status === "running";

  const streamingText = useMemo(() => {
    if (!step) return "";
    if (step.error) return step.error;
    if (step.output) {
      try {
        return JSON.stringify(step.output, null, 2);
      } catch {
        return String(step.output);
      }
    }
    return "";
  }, [step]);

  return (
    <div className={`${CARD_CLASS} p-[16px_18px]`}>
      <div className="flex items-center justify-between gap-2">
        <h2 className={PANEL_HEADING_CLASS}>Active step</h2>
        {step ? (
          <StatusBadge
            status={step.needsApproval ? "needs_approval" : step.status}
          />
        ) : (
          <span className="text-xs text-el-muted">Idle</span>
        )}
      </div>

      <div className="mt-[8px] truncate font-mono text-[14px] font-semibold text-el-ink">
        {focusName ?? "No active step"}
      </div>

      <div className="mt-[10px] flex flex-wrap items-center gap-[8px]">
        {step?.tier != null && <TierMark tier={step.tier} />}
        {step?.modelUsed && (
          <span
            className={`${CHIP_CLASS} px-[8px] py-[3px] font-mono text-micro text-el-secondary`}
          >
            {step.modelUsed}
            {step.modelInferred && (
              <span className="ml-1 italic text-el-warning">(inferred)</span>
            )}
          </span>
        )}
      </div>

      <ScrollableRegion
        data-testid="active-step-output"
        aria-label="Active step output"
        className="mt-[14px] max-h-[320px] min-h-[96px] overflow-y-auto whitespace-pre-wrap wrap-break-word rounded-md border border-el-divider-soft bg-el-canvas p-[12px_13px] font-mono text-micro leading-[1.6] text-el-secondary"
      >
        {streamingText}
        {isRunning && (
          <span aria-hidden="true" className="animate-pulse text-el-info motion-reduce:animate-none">
            ▍
          </span>
        )}
      </ScrollableRegion>
    </div>
  );
}

function CriterionRow({
  criterion: c,
}: Readonly<{ criterion: EvaluationResult["criteria"][number] }>) {
  const pct = c.max_score > 0 ? (c.score / c.max_score) * 100 : 0;

  let barColor = "bg-el-danger";
  if (pct >= 80) barColor = "bg-el-success";
  else if (pct >= 50) barColor = "bg-el-warning";

  return (
    <div>
      <div className="flex items-center justify-between text-micro">
        <span className="truncate text-el-secondary">{c.criterion}</span>
        <span className="ml-2 shrink-0 tabular-nums text-el-muted">
          {c.score}/{c.max_score}
          {c.weight !== 1 && (
            <span className="ml-0.5 text-el-muted">×{c.weight}</span>
          )}
        </span>
      </div>
      <div aria-hidden="true" className="mt-0.5 h-[3px] w-full overflow-hidden bg-el-hover">
        <div className={`${BAR_FILL_CLASS} ${barColor}`} style={barFillStyle(pct)} />
      </div>
    </div>
  );
}

function EvaluationCard({
  evaluation,
  onOpenScorecard,
}: Readonly<{ evaluation: EvaluationResult; onOpenScorecard: () => void }>) {
  const [expanded, setExpanded] = useState(false);
  const hasCriteria = evaluation.criteria.length > 0;
  const passed = evaluation.passed;

  // One-line per-dimension summary (mockup: "coverage A · agreement S · …").
  // DESIGN-GAP: the live evaluation wire carries no per-criterion letter grade,
  // so we summarise each dimension by its real score/max instead of a letter.
  const dimensionSummary = useMemo(
    () =>
      evaluation.criteria
        .slice(0, 3)
        .map((c) => `${c.criterion} ${c.score}/${c.max_score}`)
        .join(" · "),
    [evaluation.criteria]
  );

  return (
    <div
      className={`rounded-lg border bg-el-surface p-[15px_18px] ${
        passed ? "border-el-success" : "border-el-warning"
      }`}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="flex items-center gap-2">
          <h2 className={PANEL_HEADING_CLASS}>Evaluation</h2>
          <StatusBadge status={passed ? "passed" : "failed"} />
        </span>
        <span
          className={`text-micro ${
            evaluation.judge_skipped ? "text-el-warning" : "text-el-muted"
          }`}
          title={
            evaluation.judge_skipped
              ? (evaluation.judge_skip_reason ??
                "LLM judge did not run; score is objective+advisory only")
              : undefined
          }
        >
          {evaluation.judge_skipped
            ? "objective+advisory · judge skipped"
            : "llm-as-judge"}
        </span>
      </div>

      {evaluation.expected_text_present === false && (
        <div className="mt-[6px] flex items-start gap-1.5 text-micro text-el-warning">
          <TriangleAlert aria-hidden="true" className="mt-0.5 size-3.5 flex-none" />
          <span>no expected/golden text — score is shape-only</span>
        </div>
      )}

      <div className="mt-[10px] flex items-end gap-[14px]">
        <div
          className={`font-display text-[42px] font-bold leading-[0.9] ${
            passed ? "text-el-success" : "text-el-warning"
          }`}
        >
          {evaluation.grade}
        </div>
        <div className="min-w-0 pb-[4px]">
          <div className="text-micro text-el-secondary">
            Overall{" "}
            <span className="font-semibold tabular-nums text-el-ink">
              {evaluation.weighted_score.toFixed(1)}
            </span>
            {hasCriteria && ` · ${evaluation.criteria.length} dimensions`}
          </div>
          {hasCriteria && dimensionSummary && (
            <div className="mt-[3px] truncate font-mono text-micro text-el-muted">
              {dimensionSummary}
            </div>
          )}
          {hasCriteria && (
            <button
              type="button"
              onClick={() => setExpanded((prev) => !prev)}
              aria-expanded={expanded}
              className="focus-ring relative mt-[3px] flex items-center gap-1 rounded-sm text-micro text-el-muted transition-colors after:absolute after:-inset-x-1 after:-inset-y-3 hover:text-el-ink"
            >
              {expanded ? (
                <ChevronDown aria-hidden="true" className="h-3 w-3" />
              ) : (
                <ChevronRight aria-hidden="true" className="h-3 w-3" />
              )}
              {evaluation.criteria.length} criteria
            </button>
          )}
        </div>
        <button
          type="button"
          onClick={onOpenScorecard}
          className="focus-ring ml-auto inline-flex min-h-9 flex-none items-center self-center rounded-md border border-el-control-border bg-transparent px-3 text-xs text-el-ink transition-colors hover:bg-el-hover"
        >
          Open scorecard →
        </button>
      </div>

      {hasCriteria && expanded && (
        <div className="mt-[12px] space-y-1.5 border-t border-el-divider-soft pt-[12px]">
          {evaluation.criteria.map((c) => (
            <CriterionRow key={c.criterion} criterion={c} />
          ))}
        </div>
      )}
    </div>
  );
}
