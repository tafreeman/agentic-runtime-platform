import { useEffect, useMemo, useState } from "react";
import { useRuns } from "../../hooks/useRuns";
import type {
  StepState,
  StreamErrorKind,
  WorkflowStreamState,
} from "../../hooks/useWorkflowStream";
import {
  isActiveStatus,
  reconcileCancelledStepStates,
  terminalRecordStatus,
} from "./liveRunModel";

type StreamStatus = WorkflowStreamState["workflowStatus"];

/** Selected step id; follows whichever step is running as it changes. */
export function useFollowRunningStep(runningStep: string | null) {
  const [selectedStep, setSelectedStep] = useState<string | null>(null);

  useEffect(() => {
    if (!runningStep) return;
    setSelectedStep((prev) => (prev === runningStep ? prev : runningStep));
  }, [runningStep]);

  return [selectedStep, setSelectedStep] as const;
}

/**
 * Reconciles the socket's status with the persisted run record: a terminal
 * record status wins over a stream that missed its final event, and settles
 * any orphaned running steps when the persisted record is cancelled.
 */
export function useRecordedRunStatus({
  runId,
  wfName,
  streamWorkflowStatus,
  errorKind,
  stepStates,
}: Readonly<{
  runId: string | undefined;
  wfName: string | undefined;
  streamWorkflowStatus: StreamStatus;
  errorKind?: StreamErrorKind | null;
  stepStates?: Map<string, StepState>;
}>) {
  const [recordStatus, setRecordStatus] = useState<StreamStatus | null>(null);

  const streamIsActive =
    isActiveStatus(streamWorkflowStatus) ||
    (streamWorkflowStatus === "error" && errorKind === "connection");
  const { data: permanentRuns, refetch: refetchPermanentRuns } = useRuns(
    wfName,
    { live: streamIsActive && recordStatus === null },
  );
  const permanentRun = useMemo(
    () => (permanentRuns ?? []).find((run) => run.run_id === runId),
    [permanentRuns, runId],
  );
  const currentRecordStatus = terminalRecordStatus(permanentRun?.status);
  const workflowStatus = currentRecordStatus ?? recordStatus ?? streamWorkflowStatus;
  const isActive = isActiveStatus(workflowStatus);

  const reconciledStepStates = useMemo(() => {
    if (!stepStates) return undefined;
    if (workflowStatus !== "cancelled") return stepStates;
    return reconcileCancelledStepStates(stepStates);
  }, [stepStates, workflowStatus]);

  useEffect(() => {
    setRecordStatus(null);
  }, [runId]);

  useEffect(() => {
    if (currentRecordStatus === null) return;
    setRecordStatus(currentRecordStatus);
  }, [currentRecordStatus]);

  useEffect(() => {
    if (isActive) return;
    void refetchPermanentRuns?.();
  }, [isActive, refetchPermanentRuns, workflowStatus]);

  return {
    permanentRun,
    workflowStatus,
    isActive,
    stepStates: reconciledStepStates,
    refetchPermanentRuns,
  };
}

/** Wall-clock `now` that ticks each second only while the run is live. */
export function useElapsedClock(isActive: boolean, startTimeMs: number | null) {
  const [nowMs, setNowMs] = useState(() => Date.now());
  useEffect(() => {
    if (!isActive || startTimeMs === null) return;
    setNowMs(Date.now());
    const id = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [isActive, startTimeMs]);
  return nowMs;
}
