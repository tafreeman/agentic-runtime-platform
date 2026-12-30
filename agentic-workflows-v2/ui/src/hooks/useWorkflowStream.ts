import { useEffect, useState, useCallback, useRef } from "react";
import { connectExecutionStream } from "../api/websocket";
import {
  ApiRequestError,
  listRunApprovals,
  submitApprovalDecision,
} from "../api/client";
import { toastFailure } from "../components/common/toastError";
import { reconcileCancelledStepStates } from "../pages/live/liveRunModel";
import type {
  ApprovalDecisionKind,
  EvaluationCriterionScore,
  EvaluationResult,
  ExecutionEvent,
  PendingApproval,
  StepStatus,
} from "../api/types";

export interface StepState {
  status: StepStatus;
  startTime?: string;
  durationMs?: number;
  modelUsed?: string;
  tokensUsed?: number;
  tier?: number | null;
  input?: Record<string, unknown>;
  output?: Record<string, unknown>;
  error?: string | null;
  modelInferred?: boolean;
  /** True while a gated tool call in this step is waiting for human approval. */
  needsApproval?: boolean;
}

export interface ResolvedApprovalNotice {
  approvalId: string;
  toolName: string;
  stepName?: string | null;
  state: "denied" | "timed_out";
}

export interface SubmittingApproval {
  id: string;
  decision: ApprovalDecisionKind;
}

export interface ApprovalDecisionError {
  approvalId: string;
  decision: ApprovalDecisionKind;
  error: unknown;
}

export interface WorkflowStreamState {
  stepStates: Map<string, StepState>;
  events: ExecutionEvent[];
  workflowStatus:
    | "connecting"
    | "running"
    | "evaluating"
    | "completed"
    | "failed"
    | "cancelled"
    | "error";
  evaluation: EvaluationResult | null;
  /** Raw failure text (server error event or connection loss). Never show
   *  it as-is: LivePage turns it into human copy via describeStreamError. */
  error: string | null;
  /** What failed: the server reported an error, or the socket gave up. */
  errorKind?: StreamErrorKind | null;
  /** True while the WebSocket is closed and waiting to retry an active run. */
  reconnecting?: boolean;
  /** 1-based current reconnect attempt number (0 when not reconnecting). */
  reconnectAttempt?: number;
  /** Maximum automatic reconnect attempts before giving up. */
  maxReconnectAttempts?: number;
  /** Re-open the stream after the automatic reconnects were exhausted. */
  reconnect?: () => void;
  /** Open approval requests currently waiting on a human decision. */
  pendingApprovals?: PendingApproval[];
  /** Most recent denied or timed-out approval so the gate can show its resolved line. */
  resolvedApproval?: ResolvedApprovalNotice | null;
  /** Approval whose POST decision request is currently in flight, with its decision kind. */
  submittingApproval?: SubmittingApproval | null;
  /** Latest non-409 submission failure for an approval decision. */
  approvalError?: ApprovalDecisionError | null;
  /** Submit an approve or deny decision for a pending approval. */
  decideApproval?: (
    approvalId: string,
    decision: ApprovalDecisionKind,
  ) => Promise<void>;
  /** Re-fetch open approval requests from the server. */
  refreshApprovals?: () => Promise<void>;
}

export type StreamErrorKind = "server" | "connection";

function normaliseWorkflowTerminalStatus(rawStatus: string): WorkflowStreamState["workflowStatus"] {
  const status = rawStatus.trim().toLowerCase();
  if (status === "success" || status === "completed" || status === "ok") {
    return "completed";
  }
  if (status === "cancelled" || status === "canceled") {
    return "cancelled";
  }
  if (status === "failed" || status === "error") {
    return "failed";
  }
  return "error";
}

function syncNeedsApprovalFlags(
  prev: Map<string, StepState>,
  approvals: readonly PendingApproval[],
): Map<string, StepState> {
  const waitingSteps = new Set<string>();
  for (const item of approvals) {
    if (item.step_name) {
      waitingSteps.add(item.step_name);
    }
  }

  let changed = false;
  const next = new Map(prev);
  for (const [stepName, state] of next) {
    const shouldWait = waitingSteps.has(stepName);
    if (Boolean(state.needsApproval) !== shouldWait) {
      next.set(stepName, { ...state, needsApproval: shouldWait });
      changed = true;
    }
  }
  for (const stepName of waitingSteps) {
    if (!next.has(stepName)) {
      next.set(stepName, { status: "running", needsApproval: true });
      changed = true;
    }
  }
  return changed ? next : prev;
}

export function useWorkflowStream(runId: string | null): WorkflowStreamState {
  const [stepStates, setStepStates] = useState<Map<string, StepState>>(
    new Map()
  );
  const [events, setEvents] = useState<ExecutionEvent[]>([]);
  const [workflowStatus, setWorkflowStatus] =
    useState<WorkflowStreamState["workflowStatus"]>("connecting");
  const [evaluation, setEvaluation] = useState<EvaluationResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [errorKind, setErrorKind] = useState<StreamErrorKind | null>(null);
  const [reconnecting, setReconnecting] = useState(false);
  const [reconnectAttempt, setReconnectAttempt] = useState(0);
  const [maxReconnectAttempts, setMaxReconnectAttempts] = useState(5);
  const [pendingApprovals, setPendingApprovals] = useState<PendingApproval[]>([]);
  const [resolvedApproval, setResolvedApproval] =
    useState<ResolvedApprovalNotice | null>(null);
  const [submittingApproval, setSubmittingApproval] =
    useState<SubmittingApproval | null>(null);
  const [approvalError, setApprovalError] =
    useState<ApprovalDecisionError | null>(null);
  // Bumped by reconnect() to re-run the connect effect without resetting the
  // run's accumulated state (the server replays its buffer; duplicates are
  // dropped by seenEventsRef below).
  const [connectAttempt, setConnectAttempt] = useState(0);
  // The in-flight status when the socket gave up, restored on reconnect:
  // replayed events the client already saw are dropped as duplicates, so
  // "workflow_start" would not re-mark a running workflow as running.
  const statusBeforeLossRef = useRef<WorkflowStreamState["workflowStatus"]>("connecting");
  const connectionRef = useRef<{ close: () => void } | null>(null);
  // Reconnects replay the server buffer from the beginning. Ignore exact wire
  // duplicates so terminal events and log rows remain singular while step
  // state is still safely rebuilt from any events the client missed.
  const seenEventsRef = useRef<Set<string>>(new Set());
  // Mirror the latest status so the (long-lived) reconnect callback can read it
  // without capturing a stale closure value.
  const workflowStatusRef = useRef(workflowStatus);
  useEffect(() => {
    workflowStatusRef.current = workflowStatus;
  }, [workflowStatus]);

  const runIdRef = useRef(runId);
  useEffect(() => {
    runIdRef.current = runId;
  }, [runId]);

  const refreshApprovals = useCallback(async () => {
    const activeRunId = runIdRef.current;
    if (!activeRunId) return;
    try {
      const response = await listRunApprovals(activeRunId);
      // Ignore stale responses if runId changed while in flight.
      if (runIdRef.current !== activeRunId) return;
      const items = Array.isArray(response?.approvals) ? response.approvals : [];
      setPendingApprovals(items);
      setStepStates((prev) => syncNeedsApprovalFlags(prev, items));
    } catch {
      // Best-effort sync: runs without the queue enabled or completed runs may
      // return 404 or fail in offline unit tests without breaking the stream.
    }
  }, []);

  const handleEvent = useCallback(
    (event: ExecutionEvent) => {
      const eventIdentity = JSON.stringify(event);
      if (seenEventsRef.current.has(eventIdentity)) return;
      seenEventsRef.current.add(eventIdentity);
      setEvents((prev) => [...prev, event]);

      switch (event.type) {
        case "workflow_start":
          workflowStatusRef.current = "running";
          setWorkflowStatus("running");
          break;

        case "step_start":
          setStepStates((prev) => {
            const next = new Map(prev);
            next.set(event.step, {
              status: "running",
              startTime: event.timestamp,
              input: event.input ?? undefined,
              needsApproval: false,
            });
            return next;
          });
          break;

        case "step_end":
          setStepStates((prev) => {
            const next = new Map(prev);
            next.set(event.step, {
              // Wire schema types `status` as string; the server populates it
              // from the StepStatus enum. Coerce at the boundary.
              status: event.status as StepStatus,
              durationMs: event.duration_ms,
              modelUsed: event.model_used ?? undefined,
              tokensUsed: event.tokens_used ?? undefined,
              tier: event.tier,
              input: event.input ?? undefined,
              output: event.output ?? undefined,
              error: event.error,
              needsApproval: false,
            });
            return next;
          });
          break;

        case "step_complete":
        case "step_error":
          setStepStates((prev) => {
            const next = new Map(prev);
            next.set(event.step, {
              status:
                event.type === "step_error"
                  ? "failed"
                  : ((event.status ?? "success") as StepStatus),
              durationMs: event.duration_ms,
              modelUsed: event.model_used ?? undefined,
              tokensUsed: event.tokens_used ?? undefined,
              tier: event.tier,
              input: event.input ?? undefined,
              output: event.output ?? event.outputs ?? undefined,
              error: event.error ?? null,
              needsApproval: false,
            });
            return next;
          });
          break;

        case "approval_required": {
          const approvalId = event.approval_id ?? event.call_id;
          const stepName = event.agent_or_step ?? null;
          setResolvedApproval(null);
          setPendingApprovals((prev) => {
            if (prev.some((item) => item.approval_id === approvalId)) {
              return prev;
            }
            const placeholder: PendingApproval = {
              approval_id: approvalId,
              run_id: event.run_id,
              tool_name: event.tool_name,
              call_id: event.call_id,
              step_name: stepName,
              arguments: {},
              arguments_truncated: false,
              truncated_keys: [],
              created_at: event.timestamp,
              expires_at: event.expires_at ?? null,
            };
            const next = [...prev, placeholder];
            setStepStates((stepPrev) => syncNeedsApprovalFlags(stepPrev, next));
            return next;
          });
          if (stepName) {
            setStepStates((prev) => {
              const next = new Map(prev);
              const existing = next.get(stepName);
              next.set(stepName, {
                ...(existing ?? { status: "running" as StepStatus }),
                needsApproval: true,
              });
              return next;
            });
          }
          // Fetch full masked arguments and deadline from the authenticated route.
          void refreshApprovals();
          break;
        }

        case "approval_decision": {
          const decidedId = event.approval_id ?? event.call_id;
          setPendingApprovals((prev) => {
            const next = prev.filter(
              (item) =>
                item.approval_id !== decidedId && item.call_id !== event.call_id
            );
            setStepStates((stepPrev) => syncNeedsApprovalFlags(stepPrev, next));
            return next;
          });
          setSubmittingApproval((prev) =>
            prev?.id === decidedId ? null : prev
          );
          setApprovalError((prev) =>
            prev?.approvalId === decidedId ? null : prev
          );
          const normalized = event.decision.trim().toLowerCase();
          if (normalized === "denied" || normalized === "timed_out") {
            setResolvedApproval({
              approvalId: decidedId,
              toolName: event.tool_name,
              stepName: event.agent_or_step ?? null,
              state: normalized === "timed_out" ? "timed_out" : "denied",
            });
          } else {
            setResolvedApproval(null);
          }
          break;
        }

        case "workflow_end": {
          const terminal = normaliseWorkflowTerminalStatus(event.status);
          setPendingApprovals([]);
          setSubmittingApproval(null);
          setApprovalError(null);
          setStepStates((prev) =>
            terminal === "cancelled"
              ? reconcileCancelledStepStates(prev)
              : syncNeedsApprovalFlags(prev, [])
          );
          workflowStatusRef.current = terminal;
          setWorkflowStatus(terminal);
          setReconnecting(false);
          setReconnectAttempt(0);
          break;
        }

        case "evaluation_start":
          workflowStatusRef.current = "evaluating";
          setWorkflowStatus("evaluating");
          break;

        case "evaluation_complete":
          // Wire schema types `criteria` as an array of unknown dicts (Pydantic
          // `list[dict[str, Any]]`) and marks defaulted fields (`passed`,
          // `pass_threshold`) as optional at the JSON Schema level. The server
          // always populates them — coerce/default at the boundary.
          setEvaluation({
            enabled: true,
            rubric: event.rubric,
            criteria: (event.criteria ?? []) as unknown as EvaluationCriterionScore[],
            overall_score: event.overall_score,
            weighted_score: event.weighted_score,
            grade: event.grade,
            passed: event.passed ?? false,
            pass_threshold: event.pass_threshold ?? 70,
            judge_skipped: event.judge_skipped,
            judge_skip_reason: event.judge_skip_reason,
            expected_text_present: event.expected_text_present,
            generated_at: event.timestamp,
          });
          if (workflowStatusRef.current !== "failed") {
            workflowStatusRef.current = "completed";
            setWorkflowStatus("completed");
          }
          setReconnecting(false);
          setReconnectAttempt(0);
          break;

        case "error":
          workflowStatusRef.current = "error";
          setReconnecting(false);
          setReconnectAttempt(0);
          setError(event.error);
          setErrorKind("server");
          setWorkflowStatus("error");
          break;
      }
    },
    [refreshApprovals]
  );

  const decideApproval = useCallback(
    async (approvalId: string, decision: ApprovalDecisionKind) => {
      const activeRunId = runIdRef.current;
      if (!activeRunId) return;

      const target = pendingApprovals.find(
        (item) => item.approval_id === approvalId
      );
      setApprovalError(null);
      setSubmittingApproval({ id: approvalId, decision });
      try {
        await submitApprovalDecision(activeRunId, approvalId, decision);
        if (runIdRef.current !== activeRunId) return;
        setPendingApprovals((prev) => {
          const next = prev.filter((item) => item.approval_id !== approvalId);
          setStepStates((stepPrev) => syncNeedsApprovalFlags(stepPrev, next));
          return next;
        });
        if (decision === "denied") {
          setResolvedApproval({
            approvalId,
            toolName: target?.tool_name ?? "tool",
            stepName: target?.step_name ?? null,
            state: "denied",
          });
        } else {
          setResolvedApproval(null);
        }
      } catch (err) {
        if (runIdRef.current !== activeRunId) return;
        if (err instanceof ApiRequestError && err.status === 409) {
          const detailObj =
            typeof err.detail === "object" && err.detail !== null
              ? (err.detail as { status?: string; tool_name?: string })
              : null;
          const resolvedStatus = detailObj?.status;
          setPendingApprovals((prev) => {
            const next = prev.filter((item) => item.approval_id !== approvalId);
            setStepStates((stepPrev) => syncNeedsApprovalFlags(stepPrev, next));
            return next;
          });
          if (resolvedStatus !== "approved") {
            setResolvedApproval({
              approvalId,
              toolName: detailObj?.tool_name ?? target?.tool_name ?? "tool",
              stepName: target?.step_name ?? null,
              state: resolvedStatus === "timed_out" ? "timed_out" : "denied",
            });
          } else {
            setResolvedApproval(null);
          }
          void refreshApprovals();
        } else {
          setApprovalError({ approvalId, decision, error: err });
          toastFailure(err);
          void refreshApprovals();
        }
      } finally {
        setSubmittingApproval((prev) =>
          prev?.id === approvalId ? null : prev
        );
      }
    },
    [pendingApprovals, refreshApprovals]
  );

  // A new run id starts from a clean slate and fetches any open approvals.
  useEffect(() => {
    if (!runId) return;
    setStepStates(new Map());
    setEvents([]);
    seenEventsRef.current = new Set();
    setEvaluation(null);
    workflowStatusRef.current = "connecting";
    setWorkflowStatus("connecting");
    setError(null);
    setErrorKind(null);
    setReconnecting(false);
    setReconnectAttempt(0);
    setPendingApprovals([]);
    setResolvedApproval(null);
    setSubmittingApproval(null);
    setApprovalError(null);
    void refreshApprovals();
  }, [runId, refreshApprovals]);

  useEffect(() => {
    if (!runId) return;

    connectionRef.current = connectExecutionStream(runId, handleEvent, {
      onConnected: () => {
        setReconnecting(false);
        setReconnectAttempt(0);
        void refreshApprovals();
      },
      onReconnecting: (attempt, maxRetries) => {
        const current = workflowStatusRef.current;
        // A finished or errored run also closes the socket — don't surface a
        // reconnecting banner for a terminal state.
        if (
          current === "completed" ||
          current === "failed" ||
          current === "cancelled" ||
          current === "error"
        ) {
          return;
        }
        setReconnecting(true);
        setReconnectAttempt(attempt);
        setMaxReconnectAttempts(maxRetries);
      },
      onRetriesExhausted: () => {
        setReconnecting(false);
        setReconnectAttempt(0);
        const current = workflowStatusRef.current;
        // A finished run also closes the socket — don't overwrite a terminal
        // state with a spurious error.
        if (
          current === "completed" ||
          current === "failed" ||
          current === "cancelled"
        ) {
          return;
        }
        statusBeforeLossRef.current = current === "error" ? "connecting" : current;
        workflowStatusRef.current = "error";
        setError("connection lost — the live stream stopped responding");
        setErrorKind("connection");
        setWorkflowStatus("error");
      },
    });

    return () => {
      connectionRef.current?.close();
    };
  }, [runId, handleEvent, connectAttempt, refreshApprovals]);

  const reconnect = useCallback(() => {
    setError(null);
    setErrorKind(null);
    setReconnecting(false);
    setReconnectAttempt(0);
    workflowStatusRef.current = statusBeforeLossRef.current;
    setWorkflowStatus(statusBeforeLossRef.current);
    setConnectAttempt((n) => n + 1);
  }, []);

  return {
    stepStates,
    events,
    workflowStatus,
    evaluation,
    error,
    errorKind,
    reconnecting,
    reconnectAttempt,
    maxReconnectAttempts,
    reconnect,
    pendingApprovals,
    resolvedApproval,
    submittingApproval,
    approvalError,
    decideApproval,
    refreshApprovals,
  };
}
