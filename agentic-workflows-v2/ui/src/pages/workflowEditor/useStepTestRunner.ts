import { useCallback, useEffect, useRef } from "react";
import { replayWorkflowStep, streamRunEvents } from "../../api/client";
import type {
  RunSummary,
  StepReplayStreamEvent,
  StepStatus,
  StepTestResult,
} from "../../api/types";
import type { RawDocument } from "../../components/editor/documentModel";
import type {
  EditorMode,
  SeedMode,
  StepLiveState,
  StepTestStreamLogItem,
} from "./editorState";

export interface RunStepParams {
  workflowName: string;
  targetStep: string;
  mode: EditorMode;
  draftDocument: RawDocument | null;
  draftSource: string;
  seedMode: SeedMode;
  selectedRunSummary: RunSummary | null;
  workflowInputs: Record<string, unknown>;
  stepOutputOverrides: Record<string, Record<string, unknown>>;
  pinnedOutputs: Record<string, Record<string, unknown>>;
  upstreamPinnedNames: string[];
  evaluateWhen: boolean;
}

export interface UseStepTestRunnerOptions {
  updateStepLiveState: (
    stepName: string,
    updater: (prev: StepLiveState) => StepLiveState
  ) => void;
  onRecordResult: (stepName: string, result: StepTestResult) => void;
  /**
   * Abort all active SSE controllers when the owning component unmounts.
   * Enabled for the page-scoped owner (`WorkflowEditorPage`), disabled for
   * standalone drawer fallbacks so drawer unmount never silently aborts streams.
   */
  abortOnUnmount?: boolean;
}

export interface StepTestRunner {
  runStep: (params: RunStepParams) => Promise<void>;
  stopStep: (stepName: string) => void;
  abortAll: () => void;
}

function formatSeconds(ms: number | undefined): string {
  if (ms == null || Number.isNaN(ms)) return "0.00s";
  return `${(ms / 1000).toFixed(2)}s`;
}

export function useStepTestRunner({
  updateStepLiveState,
  onRecordResult,
  abortOnUnmount = true,
}: UseStepTestRunnerOptions): StepTestRunner {
  const abortControllersRef = useRef<Record<string, AbortController>>({});

  const abortAll = useCallback(() => {
    const controllers = abortControllersRef.current;
    for (const key of Object.keys(controllers)) {
      controllers[key]?.abort();
      delete controllers[key];
    }
  }, []);

  useEffect(() => {
    if (!abortOnUnmount) return;
    return () => {
      abortAll();
    };
  }, [abortOnUnmount, abortAll]);

  const stopStep = useCallback(
    (stepName: string) => {
      const controller = abortControllersRef.current[stepName];
      if (!controller) return;
      controller.abort();
      delete abortControllersRef.current[stepName];
      updateStepLiveState(stepName, (prev) => ({
        ...prev,
        isRunning: false,
        liveStatus: prev.liveStatus === "running" ? null : prev.liveStatus,
        streamLog: [
          ...prev.streamLog,
          {
            id: `cancelled-${Date.now()}-${prev.streamLog.length}`,
            label: `Cancelled ${stepName} by user`,
            tone: "warning",
          },
        ],
      }));
    },
    [updateStepLiveState]
  );

  const runStep = useCallback(
    async ({
      workflowName,
      targetStep,
      mode,
      draftDocument,
      draftSource,
      seedMode,
      selectedRunSummary,
      workflowInputs,
      stepOutputOverrides,
      pinnedOutputs,
      upstreamPinnedNames,
      evaluateWhen,
    }: RunStepParams) => {
      abortControllersRef.current[targetStep]?.abort();
      const controller = new AbortController();
      abortControllersRef.current[targetStep] = controller;

      const startedAt = performance.now();

      const initialLogs: StepTestStreamLogItem[] = [];
      if (seedMode === "from_run" && selectedRunSummary) {
        initialLogs.push({
          id: "hydrate-run",
          label: `Hydrated from run ${selectedRunSummary.run_id ?? selectedRunSummary.filename}`,
          tone: "success",
          elapsedSec: 0.01,
        });
      }
      if (upstreamPinnedNames.length > 0) {
        initialLogs.push({
          id: "hydrate-pins",
          label: `Applied pinned outputs (${upstreamPinnedNames.join(", ")})`,
          tone: "success",
          elapsedSec: 0.02,
        });
      }

      updateStepLiveState(targetStep, () => ({
        isRunning: true,
        runError: null,
        streamLog: initialLogs,
        liveStatus: "running",
        liveModel: null,
        liveDurationMs: null,
      }));

      try {
        const response = await replayWorkflowStep(workflowName, targetStep, {
          document: mode === "visual" ? draftDocument : null,
          yaml_text: mode === "yaml" ? draftSource : null,
          source_run_id:
            seedMode === "from_run" && selectedRunSummary
              ? (selectedRunSummary.run_id ?? selectedRunSummary.filename)
              : null,
          workflow_inputs: workflowInputs,
          pinned_steps: pinnedOutputs,
          step_output_overrides: stepOutputOverrides,
          evaluate_when: evaluateWhen,
        });

        if (controller.signal.aborted) return;

        const handleEvent = (ev: StepReplayStreamEvent) => {
          if (controller.signal.aborted) return;
          const elapsedSec = Math.max(0, (performance.now() - startedAt) / 1000);
          if (ev.type === "keepalive") return;

          if (ev.type === "step_start") {
            const inputKeys = ev.input ? Object.keys(ev.input) : [];
            updateStepLiveState(targetStep, (prev) => ({
              ...prev,
              liveStatus: "running",
              streamLog: [
                ...prev.streamLog,
                {
                  id: `start-${prev.streamLog.length}`,
                  label:
                    inputKeys.length > 0
                      ? `Started ${targetStep} (${inputKeys.join(", ")})`
                      : `Started ${targetStep}`,
                  tone: "info",
                  elapsedSec,
                },
              ],
            }));
            return;
          }

          if (ev.type === "step_end") {
            const status = (ev.status ?? "success") as StepStatus;
            const entries: StepTestStreamLogItem[] = [];
            if (status === "skipped") {
              entries.push({
                id: `skip-${Date.now()}`,
                label: `Skipped ${targetStep} (when condition evaluated to false)`,
                tone: "warning",
                elapsedSec,
              });
            } else if (status === "failed") {
              entries.push({
                id: `fail-${Date.now()}`,
                label: ev.error ? `Failed: ${ev.error}` : `${targetStep} failed`,
                tone: "error",
                elapsedSec,
              });
            } else {
              const label = ev.model_used
                ? `Invoked ${ev.model_used} (${formatSeconds(ev.duration_ms)})`
                : `Completed ${targetStep} (${formatSeconds(ev.duration_ms)})`;
              entries.push({
                id: `end-${Date.now()}`,
                label,
                tone: "success",
                elapsedSec,
              });
            }

            if (ev.contract_diagnostics && ev.contract_diagnostics.length > 0) {
              entries.push({
                id: `contract-fail-${Date.now()}`,
                label: `Output contract failed (${ev.contract_diagnostics.length} issue${ev.contract_diagnostics.length === 1 ? "" : "s"})`,
                tone: "error",
                elapsedSec,
              });
            } else if (status === "success") {
              entries.push({
                id: `contract-ok-${Date.now()}`,
                label: "Output contract passed",
                tone: "success",
                elapsedSec,
              });
            }

            updateStepLiveState(targetStep, (prev) => ({
              ...prev,
              liveStatus: status,
              liveModel: ev.model_used ?? prev.liveModel,
              liveDurationMs:
                typeof ev.duration_ms === "number"
                  ? ev.duration_ms
                  : prev.liveDurationMs,
              streamLog: [...prev.streamLog, ...entries],
            }));
            return;
          }

          if (ev.type === "workflow_end") {
            const finalResult: StepTestResult = ev.step_result ?? {
              step_name: targetStep,
              status: (ev.status ?? "success") as StepStatus,
              outputs: (ev.outputs ?? {}) as Record<string, unknown>,
              resolved_inputs: {},
              contract_diagnostics: [],
              duration_ms:
                typeof ev.elapsed_seconds === "number"
                  ? ev.elapsed_seconds * 1000
                  : performance.now() - startedAt,
              error: ev.errors?.[0] ?? null,
            };
            updateStepLiveState(targetStep, (prev) => ({
              ...prev,
              liveStatus: finalResult.status,
              liveModel: finalResult.model_used ?? prev.liveModel,
              liveDurationMs: finalResult.duration_ms,
            }));
            onRecordResult(targetStep, finalResult);
            return;
          }

          if (ev.type === "error") {
            const message = ev.error ?? "Step replay failed";
            updateStepLiveState(targetStep, (prev) => ({
              ...prev,
              liveStatus: "failed",
              runError: message,
              streamLog: [
                ...prev.streamLog,
                {
                  id: `err-${prev.streamLog.length}`,
                  label: ev.error ?? "Step replay error",
                  tone: "error",
                  elapsedSec,
                },
              ],
            }));
          }
        };

        await streamRunEvents(response.run_id, handleEvent, controller.signal);
      } catch (err) {
        if (!controller.signal.aborted && (err as Error).name !== "AbortError") {
          const message =
            err instanceof Error ? err.message : "Failed to replay step";
          updateStepLiveState(targetStep, (prev) => ({
            ...prev,
            runError: message,
            liveStatus: "failed",
            streamLog: [
              ...prev.streamLog,
              {
                id: `catch-${prev.streamLog.length}`,
                label: message,
                tone: "error",
                elapsedSec: (performance.now() - startedAt) / 1000,
              },
            ],
          }));
        }
      } finally {
        if (abortControllersRef.current[targetStep] === controller) {
          delete abortControllersRef.current[targetStep];
          updateStepLiveState(targetStep, (prev) => ({
            ...prev,
            isRunning: false,
          }));
        }
      }
    },
    [updateStepLiveState, onRecordResult]
  );

  return { runStep, stopStep, abortAll };
}
