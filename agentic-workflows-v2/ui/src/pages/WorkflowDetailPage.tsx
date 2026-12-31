import { useCallback, useId, useMemo, useRef, useState } from "react";
import { Link, useParams, useNavigate, useSearchParams } from "react-router-dom";
import {
  Play,
  ArrowLeft,
  Loader2,
  Pencil,
  CircleAlert,
  AlertTriangle,
  ArrowUpRight,
} from "lucide-react";
import { useMutation } from "@tanstack/react-query";
import { toast } from "sonner";
import { useWorkflowDAG } from "../hooks/useWorkflows";
import { useRuns } from "../hooks/useRuns";
import { runWorkflow } from "../api/client";
import { useApiAvailability } from "../hooks/useApiAvailability";
import { useCli } from "../hooks/useCli";
import { describeApiError } from "../lib/apiErrors";
import InlineError from "../components/states/InlineError";
import WorkflowDAG from "../components/dag/WorkflowDAG";
import RunList from "../components/runs/RunList";
import RunConfigForm, {
  type InitialEvaluationConfig,
  type RunConfigValues,
} from "../components/runs/RunConfigForm";
import { isWorkflowBuilderEnabled } from "../config/featureFlags";
import BTopBar from "../components/layout/BTopBar";
import TierMark from "../components/common/TierMark";

function defaultInputValue(value: unknown): string {
  if (value == null) return "";
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  return JSON.stringify(value);
}

/** Parse object/array-typed inputs from JSON, falling back to the raw string. */
function coerceInputValue(
  type: string | undefined,
  val: string,
): unknown {
  if (type === "object" || type === "array") {
    try {
      return JSON.parse(val);
    } catch {
      return val;
    }
  }
  return val;
}

/** Thrown before any request when required run inputs are empty. */
class RunInputError extends Error {
  readonly missingFields: readonly string[];

  constructor(message: string, missingFields: readonly string[] = []) {
    super(message);
    this.missingFields = missingFields;
  }
}

/** Summary + remedy for a failed run start (client validation or API). */
function describeRunError(error: unknown): { summary: string; remedy: string } {
  if (error instanceof RunInputError) {
    return {
      summary: error.message,
      remedy: "Fill in the required inputs, then run again.",
    };
  }
  const { summary, remedy } = describeApiError(error);
  return { summary, remedy };
}

/**
 * Top-bar action chrome: visually compact (28px) to sit in the 36px bar, with
 * the hit area expanded to 36px by an invisible ::after. Sentence-case sans
 * labels (§6.3), like every other button.
 */
const BAR_ACTION_CLASS =
  "focus-ring relative inline-flex h-7 items-center gap-1.5 rounded-md px-3 text-xs transition-colors after:absolute after:-inset-1 disabled:cursor-not-allowed disabled:opacity-45";
const BAR_GHOST_CLASS = `${BAR_ACTION_CLASS} border border-el-control-border text-el-secondary hover:bg-el-hover hover:text-el-ink`;
const BAR_PRIMARY_CLASS = `${BAR_ACTION_CLASS} bg-el-action font-semibold text-el-action-ink hover:bg-el-action/90`;

/** Panel section heading: sans, sentence case. */
const PANEL_HEADING_CLASS = "m-0 font-sans text-xs font-semibold text-el-ink";

/** Distinct, ordered tier hints present across the DAG nodes. */
function collectTiers(nodes: { tier?: string | null }[] | undefined): string[] {
  const seen = new Set<string>();
  for (const node of nodes ?? []) {
    if (node.tier) seen.add(node.tier);
  }
  return [...seen];
}

/** Label for the primary run button across batch/pending/eval/idle states. */
function runButtonLabel(
  batchProgress: { done: number; total: number } | null,
  isPending: boolean,
  evaluationEnabled: boolean,
): string {
  if (batchProgress) return `Running ${batchProgress.done}/${batchProgress.total}`;
  if (isPending) return "Starting…";
  if (evaluationEnabled) return "Run with evaluation";
  return "Run";
}

/**
 * Build the per-sample evaluation request payload, resolving which dataset
 * source (eval-set repository, dataset repository/local, or none) applies.
 */
function buildEvalRequest(
  evaluation: RunConfigValues["evaluation"],
  rubricId: string,
  sampleIndex: number,
) {
  if (!evaluation.enabled) return undefined;
  if (evaluation.datasetSource === "eval_set" && evaluation.evalSetId) {
    return {
      enabled: true as const,
      dataset_source: "repository" as const,
      dataset_id: evaluation.evalSetId,
      sample_index: sampleIndex,
      rubric_id: rubricId || undefined,
    };
  }
  if (evaluation.datasetSource !== "none" && evaluation.datasetId) {
    return {
      enabled: true as const,
      dataset_source: evaluation.datasetSource as "repository" | "local",
      dataset_id: evaluation.datasetId,
      sample_index: sampleIndex,
      rubric_id: rubricId || undefined,
    };
  }
  return {
    enabled: true as const,
    dataset_source: "none" as const,
    sample_index: sampleIndex,
    rubric_id: rubricId || undefined,
  };
}

/** Dataset sources accepted from the `eval_source` deep-link param. */
const DEEP_LINK_SOURCES = ["repository", "local", "eval_set"] as const;

type DeepLinkSource = (typeof DEEP_LINK_SOURCES)[number];

/**
 * Parse the run-prefill deep link (`?eval_source=&eval_dataset=&samples=&runs=`)
 * into RunConfigForm seed values, or undefined when absent/invalid.
 */
function parseEvalDeepLink(
  params: URLSearchParams,
): InitialEvaluationConfig | undefined {
  const source = params.get("eval_source");
  const dataset = params.get("eval_dataset");
  if (!dataset || !DEEP_LINK_SOURCES.includes(source as DeepLinkSource)) {
    return undefined;
  }
  const typedSource = source as DeepLinkSource;
  const runsRaw = params.get("runs");
  const runs = runsRaw ? Number.parseInt(runsRaw, 10) : Number.NaN;
  return {
    datasetSource: typedSource,
    datasetId: typedSource === "eval_set" ? "" : dataset,
    evalSetId: typedSource === "eval_set" ? dataset : undefined,
    sampleText: params.get("samples") ?? "0",
    runsPerRecord: Number.isInteger(runs) && runs > 0 ? runs : undefined,
  };
}

/** A single scheduled job in a batch run (1-based repeat index). */
interface BatchJob {
  sampleIndex: number;
  repeatIndex: number;
}

/** A batch job that was accepted by POST /api/run. */
interface StartedBatchRun {
  sampleIndex: number;
  repeatIndex: number;
  runId: string;
}

/** Immutable request configuration captured when a batch starts. */
interface BatchConfigSnapshot {
  workflow: string;
  inputData: Record<string, unknown>;
  executionProfile: RunConfigValues["executionProfile"];
  rubricId: string;
  modelOverride: string;
  modelPack?: RunConfigValues["modelPack"];
  evaluation: RunConfigValues["evaluation"];
}

/** Recovery state retained when a batch fails after starting >= 1 run. */
interface PartialBatchFailure {
  totalJobs: number;
  evaluationEnabled: boolean;
  startedRuns: StartedBatchRun[];
  failedJob: BatchJob;
  error: { summary: string; remedy: string };
  remainingJobs: BatchJob[];
  configSnapshot: BatchConfigSnapshot;
}

/** Thrown when a batch fails after at least one run has already started. */
class PartialBatchError extends Error {
  readonly partial: PartialBatchFailure;
  readonly startedInAttempt: number;

  constructor(partial: PartialBatchFailure, startedInAttempt: number) {
    super(partial.error.summary);
    this.partial = partial;
    this.startedInAttempt = startedInAttempt;
  }
}

/** Value-equality check for RunConfigValues so harmless re-renders keep state. */
function areRunConfigsEqual(a: RunConfigValues, b: RunConfigValues): boolean {
  if (
    a.rubricId !== b.rubricId ||
    a.modelOverride !== b.modelOverride ||
    a.executionProfile.runtime !== b.executionProfile.runtime
  ) {
    return false;
  }
  const packA = a.modelPack ?? null;
  const packB = b.modelPack ?? null;
  if (
    (packA === null) !== (packB === null) ||
    (packA && packB && (packA.id !== packB.id || packA.version !== packB.version))
  ) {
    return false;
  }
  const evalA = a.evaluation;
  const evalB = b.evaluation;
  if (
    evalA.enabled !== evalB.enabled ||
    evalA.datasetSource !== evalB.datasetSource ||
    evalA.datasetId !== evalB.datasetId ||
    evalA.evalSetId !== evalB.evalSetId ||
    evalA.runsPerRecord !== evalB.runsPerRecord ||
    evalA.selectedSamples.length !== evalB.selectedSamples.length ||
    evalA.selectedSamples.some((s, idx) => s !== evalB.selectedSamples[idx])
  ) {
    return false;
  }
  const keysA = Object.keys(a.inputValues);
  const keysB = Object.keys(b.inputValues);
  if (keysA.length !== keysB.length) return false;
  for (const key of keysA) {
    if (a.inputValues[key] !== b.inputValues[key]) return false;
  }
  return true;
}

/** Expand selected samples × runs-per-record into a flat job list. */
function buildJobList(
  evaluation: RunConfigValues["evaluation"],
): BatchJob[] {
  const samples =
    evaluation.enabled && evaluation.selectedSamples.length > 0
      ? evaluation.selectedSamples
      : [0];
  const runsPerRecord = evaluation.enabled ? (evaluation.runsPerRecord ?? 1) : 1;

  const jobs: BatchJob[] = [];
  for (const s of samples) {
    for (let r = 0; r < runsPerRecord; r++) {
      jobs.push({ sampleIndex: s, repeatIndex: r + 1 });
    }
  }
  return jobs;
}

export default function WorkflowDetailPage() {
  const { name } = useParams<{ name: string }>();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const initialEvaluation = useMemo(
    () => parseEvalDeepLink(searchParams),
    [searchParams],
  );
  const workflowBuilderEnabled = isWorkflowBuilderEnabled();
  const {
    data: dag,
    isLoading: dagLoading,
    isError: dagError,
    error: dagQueryError,
    refetch: refetchDag,
  } = useWorkflowDAG(name);
  const {
    data: runs,
    isLoading: runsLoading,
    isError: runsError,
    error: runsQueryError,
    refetch: refetchRuns,
  } = useRuns(name);
  const dagFailure = dagError ? describeApiError(dagQueryError) : null;
  const runsFailure = runsError ? describeApiError(runsQueryError) : null;
  const { apiDown, reason: apiDownReason } = useApiAvailability();
  const runDisabledReasonId = useId();
  const { setCli } = useCli();
  const hasWorkflowSteps = (dag?.nodes.length ?? 0) > 0;
  const tiers = collectTiers(dag?.nodes);
  const supportsDeterministicDemo =
    name === "test_deterministic" ||
    (!!dag &&
      dag.nodes.length > 0 &&
      dag.nodes.every((node) => node.tier?.toLowerCase().startsWith("tier0")));

  const [evaluationEnabled, setEvaluationEnabled] = useState(
    initialEvaluation != null,
  );
  const [inputFieldErrors, setInputFieldErrors] = useState<
    Record<string, string>
  >({});
  const configRef = useRef<RunConfigValues>({
    inputValues: {},
    executionProfile: { runtime: "subprocess" },
    rubricId: "",
    modelOverride: "",
    modelPack: null,
    evaluation: {
      enabled: initialEvaluation != null,
      datasetSource: "none",
      datasetId: "",
      evalSetId: "",
      selectedSamples: [0],
      runsPerRecord: 1,
    },
  });

  const [partialBatchFailure, setPartialBatchFailure] =
    useState<PartialBatchFailure | null>(null);

  const handleConfigChange = useCallback((values: RunConfigValues) => {
    const prevConfig = configRef.current;
    const prevInputs = prevConfig.inputValues;
    const configChanged = !areRunConfigsEqual(prevConfig, values);
    configRef.current = values;
    if (configChanged) {
      setPartialBatchFailure((prev) => (prev ? null : prev));
    }
    setEvaluationEnabled((prev) =>
      prev === values.evaluation.enabled ? prev : values.evaluation.enabled,
    );
    setInputFieldErrors((prev) => {
      const keys = Object.keys(prev);
      if (keys.length === 0) return prev;
      let changed = false;
      const next: Record<string, string> = {};
      for (const key of keys) {
        if (prevInputs[key] !== values.inputValues[key]) {
          changed = true;
        } else {
          next[key] = prev[key]!;
        }
      }
      return changed ? next : prev;
    });
  }, []);

  const buildInputData = (): Record<string, unknown> => {
    const data: Record<string, unknown> = {};
    if (!dag?.inputs) return data;
    const vals = configRef.current.inputValues;
    for (const inp of dag.inputs) {
      const val = vals[inp.name] ?? defaultInputValue(inp.default);
      if (!val && !inp.required) continue;
      data[inp.name] = coerceInputValue(inp.type, val);
    }
    return data;
  };

  /** Required inputs that would be sent empty — mirrors buildInputData. */
  const missingRequiredInputs = (): string[] => {
    if (!dag?.inputs) return [];
    const vals = configRef.current.inputValues;
    return dag.inputs
      .filter((inp) => {
        if (!inp.required) return false;
        const val = vals[inp.name] ?? defaultInputValue(inp.default);
        return !val.trim();
      })
      .map((inp) => inp.name);
  };

  const buildDemoInputData = (): Record<string, unknown> => {
    const data: Record<string, unknown> = {};
    for (const input of dag?.inputs ?? []) {
      const configured = configRef.current.inputValues[input.name];
      const declared = defaultInputValue(input.default);
      let value = configured || declared || input.enum?.[0] || "";
      if (!value && input.required) {
        if (input.type === "number") value = "1";
        else if (input.type === "boolean") value = "true";
        else if (input.type === "object") value = "{}";
        else if (input.type === "array") value = "[]";
        else value = "hello";
      }
      if (value || input.required) {
        data[input.name] = coerceInputValue(input.type, value);
      }
    }
    return data;
  };

  const [batchProgress, setBatchProgress] = useState<{ done: number; total: number } | null>(null);

  const runMutation = useMutation({
    mutationFn: async (retryState?: PartialBatchFailure) => {
      if (retryState) {
        const snapshot = retryState.configSnapshot;
        const overrideField = snapshot.modelOverride
          ? { model_override: snapshot.modelOverride }
          : {};
        const packField = snapshot.modelPack
          ? { model_pack: snapshot.modelPack }
          : {};
        const startedRuns: StartedBatchRun[] = [...retryState.startedRuns];
        let startedInAttempt = 0;

        setBatchProgress({
          done: startedRuns.length,
          total: retryState.totalJobs,
        });

        for (let i = 0; i < retryState.remainingJobs.length; i++) {
          const job = retryState.remainingJobs[i]!;
          try {
            const started = await runWorkflow({
              workflow: snapshot.workflow,
              input_data: snapshot.inputData,
              evaluation: buildEvalRequest(
                snapshot.evaluation,
                snapshot.rubricId,
                job.sampleIndex,
              ),
              execution_profile: snapshot.executionProfile,
              ...packField,
              ...overrideField,
            });
            startedRuns.push({
              sampleIndex: job.sampleIndex,
              repeatIndex: job.repeatIndex,
              runId: started.run_id,
            });
            startedInAttempt += 1;
            setBatchProgress({
              done: startedRuns.length,
              total: retryState.totalJobs,
            });
          } catch (err) {
            throw new PartialBatchError(
              {
                totalJobs: retryState.totalJobs,
                evaluationEnabled: retryState.evaluationEnabled,
                startedRuns,
                failedJob: job,
                error: describeRunError(err),
                remainingJobs: retryState.remainingJobs.slice(i),
                configSnapshot: snapshot,
              },
              startedInAttempt,
            );
          }
        }

        return {
          kind: "batch" as const,
          count: retryState.totalJobs,
          evaluationEnabled: retryState.evaluationEnabled,
          lastRunId: startedRuns.at(-1)?.runId,
        };
      }

      const { executionProfile, rubricId, evaluation, modelOverride, modelPack } =
        configRef.current;
      // Dataset-backed evaluation fills inputs from the dataset sample
      // server-side, so only enforce form inputs for plain runs.
      const probeEval = buildEvalRequest(evaluation, rubricId, 0);
      const datasetBacked =
        probeEval != null && probeEval.dataset_source !== "none";
      if (!datasetBacked) {
        const missing = missingRequiredInputs();
        if (missing.length > 0) {
          const nextFieldErrors: Record<string, string> = {};
          for (const field of missing) {
            nextFieldErrors[field] = `Required input '${field}' must not be empty.`;
          }
          setInputFieldErrors(nextFieldErrors);
          throw new RunInputError(
            `required input${missing.length > 1 ? "s" : ""} ${missing
              .map((m) => `'${m}'`)
              .join(", ")} must not be empty`,
            missing,
          );
        }
      }
      setInputFieldErrors({});
      // Only serialize model_override when a concrete override is selected —
      // "" means "tier default" and must stay off the wire.
      const overrideField = modelOverride
        ? { model_override: modelOverride }
        : {};
      const packField = modelPack ? { model_pack: modelPack } : {};

      const jobs = buildJobList(evaluation);
      const isBatch = jobs.length > 1;
      const inputData = buildInputData();

      if (!isBatch) {
        const run = await runWorkflow({
          workflow: name!,
          input_data: inputData,
          evaluation: buildEvalRequest(
            evaluation,
            rubricId,
            jobs[0] ? jobs[0].sampleIndex : 0,
          ),
          execution_profile: executionProfile,
          ...packField,
          ...overrideField,
        });
        return { kind: "single" as const, run };
      }

      const configSnapshot: BatchConfigSnapshot = {
        workflow: name!,
        inputData,
        executionProfile: { ...executionProfile },
        rubricId,
        modelOverride,
        modelPack: modelPack ? { ...modelPack } : null,
        evaluation: {
          ...evaluation,
          selectedSamples: [...evaluation.selectedSamples],
        },
      };

      setBatchProgress({ done: 0, total: jobs.length });
      const startedRuns: StartedBatchRun[] = [];
      for (let i = 0; i < jobs.length; i++) {
        const job = jobs[i]!;
        try {
          const started = await runWorkflow({
            workflow: configSnapshot.workflow,
            input_data: configSnapshot.inputData,
            evaluation: buildEvalRequest(
              configSnapshot.evaluation,
              configSnapshot.rubricId,
              job.sampleIndex,
            ),
            execution_profile: configSnapshot.executionProfile,
            ...packField,
            ...overrideField,
          });
          startedRuns.push({
            sampleIndex: job.sampleIndex,
            repeatIndex: job.repeatIndex,
            runId: started.run_id,
          });
          setBatchProgress({ done: startedRuns.length, total: jobs.length });
        } catch (err) {
          if (startedRuns.length > 0) {
            throw new PartialBatchError(
              {
                totalJobs: jobs.length,
                evaluationEnabled: evaluation.enabled,
                startedRuns,
                failedJob: job,
                error: describeRunError(err),
                remainingJobs: jobs.slice(i),
                configSnapshot,
              },
              startedRuns.length,
            );
          }
          throw err;
        }
      }
      return {
        kind: "batch" as const,
        count: jobs.length,
        evaluationEnabled: evaluation.enabled,
        lastRunId: startedRuns.at(-1)?.runId,
      };
    },
    onSuccess: (result) => {
      setBatchProgress(null);
      setPartialBatchFailure(null);
      if (result.kind === "single") {
        navigate(`/live/${result.run.run_id}`);
      } else {
        const label = result.evaluationEnabled
          ? `Started ${result.count} evaluation runs`
          : `Started ${result.count} runs`;
        toast.success(
          label,
          result.lastRunId
            ? {
                action: {
                  label: "View latest",
                  onClick: () => navigate(`/live/${result.lastRunId}`),
                },
              }
            : undefined,
        );
      }
    },
    onError: (error) => {
      setBatchProgress(null);
      if (error instanceof PartialBatchError) {
        setPartialBatchFailure(error.partial);
      }
    },
    // Settled, not success: a batch that fails partway through still started
    // earlier runs on the server, so refresh Run history whenever >= 1 started.
    onSettled: (data, error) => {
      const startedAnyBatchRun =
        data?.kind === "batch" ||
        (error instanceof PartialBatchError && error.startedInAttempt > 0);
      if (startedAnyBatchRun) {
        void refetchRuns?.();
      }
    },
  });

  const demoMutation = useMutation({
    mutationFn: () =>
      runWorkflow({
        workflow: name!,
        input_data: buildDemoInputData(),
        evaluation: undefined,
        execution_profile: { runtime: "subprocess" },
      }),
    onSuccess: (data) => navigate(`/live/${data.run_id}`),
  });

  const dagUnavailable = dagLoading || dagError || !dag;
  const runUnavailable = apiDown || dagUnavailable;
  const runLabel = runButtonLabel(
    batchProgress,
    runMutation.isPending,
    evaluationEnabled,
  );
  const activePartialFailure =
    partialBatchFailure && partialBatchFailure.configSnapshot.workflow === name
      ? partialBatchFailure
      : null;
  const runFailure = demoMutation.isError
    ? describeRunError(demoMutation.error)
    : runMutation.isError && !(runMutation.error instanceof PartialBatchError)
      ? describeRunError(runMutation.error)
      : null;

  let runDisabledReason: string | null = null;
  let runStatus: { label: string; text: string; dot: string };
  if (apiDown) {
    runStatus = { label: "API offline", text: "text-el-danger", dot: "bg-el-danger" };
    runDisabledReason = `Runs are disabled: ${apiDownReason}`;
  } else if (dagLoading) {
    runStatus = {
      label: "Loading graph",
      text: "text-el-info",
      dot: "animate-pulse bg-el-info motion-reduce:animate-none",
    };
    runDisabledReason = "Runs are disabled while the workflow graph is loading.";
  } else if (dagError || !dag) {
    runStatus = { label: "Graph unavailable", text: "text-el-danger", dot: "bg-el-danger" };
    runDisabledReason = "Runs are disabled because the workflow graph is unavailable.";
  } else if (runMutation.isPending) {
    runStatus = {
      label: "Starting",
      text: "text-el-info",
      dot: "animate-pulse bg-el-info motion-reduce:animate-none",
    };
  } else {
    runStatus = { label: "Ready", text: "text-el-success", dot: "bg-el-success" };
  }

  return (
    <div className="flex h-full flex-col">
      <BTopBar path={`workflows/${name ?? ""}`}>
        <button
          type="button"
          aria-label="Go back"
          onClick={() => navigate("/workflows")}
          className={BAR_GHOST_CLASS}
        >
          <ArrowLeft aria-hidden="true" className="h-3 w-3" />
          <span>Back</span>
        </button>
        {workflowBuilderEnabled && name && (
          <Link
            to={`/workflows/${encodeURIComponent(name)}/edit`}
            className={BAR_GHOST_CLASS}
          >
            <Pencil aria-hidden="true" className="h-3 w-3" />
            <span>Edit</span>
          </Link>
        )}
        {supportsDeterministicDemo && (
          <button
            type="button"
            onClick={() => {
              if (demoMutation.isPending) return;
              // The alert shows one failure: drop a previous run's error so it
              // cannot outlive the attempt that replaced it. Only an error is
              // cleared; a pending run keeps its state.
              if (runMutation.isError) runMutation.reset();
              setPartialBatchFailure(null);
              demoMutation.mutate();
            }}
            disabled={demoMutation.isPending || runUnavailable}
            aria-describedby={runDisabledReason ? runDisabledReasonId : undefined}
            className={BAR_GHOST_CLASS}
          >
            <Play aria-hidden="true" className="h-3 w-3" />
            <span>{demoMutation.isPending ? "Starting demo…" : "Demo run"}</span>
          </button>
        )}
        <button
          type="button"
          onClick={() => {
            if (runMutation.isPending) return;
            // CLI equivalent of a plain run (inputs go in a JSON file). The
            // CLI has no evaluation flags, so an evaluated run has none.
            const hasInputs = (dag?.inputs?.length ?? 0) > 0;
            setCli(
              evaluationEnabled || !name
                ? null
                : `agentic run ${name}${hasInputs ? " --input <inputs.json>" : ""}`,
            );
            if (demoMutation.isError) demoMutation.reset();
            setPartialBatchFailure(null);
            runMutation.mutate(undefined);
          }}
          disabled={runMutation.isPending || runUnavailable}
          aria-describedby={runDisabledReason ? runDisabledReasonId : undefined}
          className={BAR_PRIMARY_CLASS}
          data-testid="run-button"
        >
          {runMutation.isPending ? (
            <Loader2
              aria-hidden="true"
              className="h-3 w-3 animate-spin motion-reduce:animate-none"
            />
          ) : (
            <Play aria-hidden="true" className="h-3 w-3" />
          )}
          <span>{runLabel}</span>
        </button>
      </BTopBar>

      {/* Body: [DAG center] [run config right]. Below md the two stack in
          one scrolling column — the graph keeps a real 360px canvas instead
          of collapsing to zero width beside a full-width config panel. */}
      <div className="flex flex-1 flex-col overflow-y-auto md:flex-row md:overflow-hidden">

        {/* ── Center: DAG ── */}
        <div className="flex h-[360px] min-w-0 flex-none flex-col overflow-hidden border-b border-el-divider md:h-auto md:flex-1 md:border-r md:border-b-0">
          {/* DAG header — serif workflow name, hairline meta, tier badges */}
          <div className="border-b border-el-divider bg-el-surface px-4 py-[10px]">
            <div className="flex min-w-0 items-baseline gap-3">
              {name && (
                <h1 className="m-0 truncate font-display text-[17px] font-semibold tracking-[-0.4px] text-el-ink">
                  {name}
                </h1>
              )}
              {dag && hasWorkflowSteps && (
                <span className="flex-none text-micro tabular-nums text-el-muted">
                  {dag.nodes.length} step{dag.nodes.length === 1 ? "" : "s"} ·{" "}
                  {dag.edges.length} edge{dag.edges.length === 1 ? "" : "s"}
                </span>
              )}
              {dag?.description && (
                <span className="ml-auto hidden max-w-xs truncate text-micro text-el-muted xl:block">
                  {dag.description}
                </span>
              )}
            </div>
            {tiers.length > 0 && (
              <div className="mt-2 flex flex-wrap items-center gap-1.5">
                <span className="text-micro text-el-muted">Capability tiers</span>
                {tiers.map((tier) => (
                  <TierMark key={tier} tier={tier} />
                ))}
              </div>
            )}
          </div>

          {/* DAG canvas fills remaining height */}
          {dagLoading && (
            <div className="flex flex-1 items-center justify-center text-xs text-el-muted">
              Loading workflow graph…
            </div>
          )}
          {!dagLoading && dagFailure && (
            <div className="flex flex-1 items-center justify-center px-4">
              <InlineError
                message="Couldn't load the workflow graph."
                error={dagQueryError}
                onRetry={() => void refetchDag()}
                className="max-w-lg"
              />
            </div>
          )}
          {!dagLoading && !dagError && dag && hasWorkflowSteps && (
            <div className="flex-1 overflow-hidden">
              <WorkflowDAG dagNodes={dag.nodes} dagEdges={dag.edges} />
            </div>
          )}
          {!dagLoading && !dagError && dag && !hasWorkflowSteps && (
            <div className="flex flex-1 items-center justify-center text-xs text-el-muted">
              No workflow steps defined
            </div>
          )}
          {!dagLoading && !dagError && !dag && (
            <div className="flex flex-1 items-center justify-center text-xs text-el-danger">
              Couldn't load the workflow graph.
            </div>
          )}
        </div>

        {/* ── Right panel: Run config + Run history ── */}
        <div className="flex w-full flex-none flex-col bg-el-canvas md:w-[340px] md:overflow-y-auto">
          {/* Run configuration header — readiness dot + word */}
          <div className="flex items-center justify-between border-b border-el-divider bg-el-surface px-4 py-2">
            <h2 className={PANEL_HEADING_CLASS}>Run configuration</h2>
            <span
              className={`flex items-center gap-1.5 text-micro ${runStatus.text}`}
            >
              <span
                aria-hidden="true"
                className={`h-[5px] w-[5px] rounded-full ${runStatus.dot}`}
              />
              {runStatus.label}
            </span>
          </div>
          {runDisabledReason && (
            <p
              id={runDisabledReasonId}
              className="border-b border-el-divider bg-el-surface px-4 py-2 text-micro text-el-muted"
            >
              {runDisabledReason}
            </p>
          )}

          <div className="flex-1">
            {dag && (
              <div className="p-3">
                <RunConfigForm
                  inputs={dag.inputs ?? []}
                  workflowName={name!}
                  initialEvaluation={initialEvaluation}
                  fieldErrors={inputFieldErrors}
                  onChange={handleConfigChange}
                />
              </div>
            )}
            {!dag && dagLoading && (
              <div className="p-4 text-xs text-el-muted">
                Loading…
              </div>
            )}

            {/* Run history */}
            <div className="border-t border-el-divider">
              <div className="flex items-center gap-2 bg-el-surface px-4 py-2">
                <h2 className={PANEL_HEADING_CLASS}>Run history</h2>
              </div>
              <div className="p-2">
                {runsFailure && !runs ? (
                  runsFailure.unreachable ? (
                    <p className="px-2 py-3 text-xs text-el-muted">
                      Run history unavailable while the API is unreachable.
                    </p>
                  ) : (
                    <InlineError
                      message={`failed to load run history: ${runsFailure.summary} ${runsFailure.remedy}`}
                      onRetry={() => void refetchRuns()}
                    />
                  )
                ) : (
                  <RunList runs={runs} isLoading={runsLoading} />
                )}
              </div>
            </div>
          </div>
        </div>
      </div>

      {activePartialFailure ? (
        <div
          role="alert"
          data-testid="partial-batch-banner"
          className="flex flex-wrap items-center justify-between gap-3 border-t-2 border-el-danger bg-el-danger-soft px-4 py-2.5 text-xs text-el-danger"
        >
          <div className="flex min-w-0 items-start gap-2.5">
            <AlertTriangle
              aria-hidden="true"
              className="mt-0.5 size-4 flex-none text-el-danger"
            />
            <div className="min-w-0 space-y-1.5">
              <p className="m-0 font-semibold text-el-danger">
                {activePartialFailure.startedRuns.length} of{" "}
                {activePartialFailure.totalJobs}{" "}
                {activePartialFailure.evaluationEnabled
                  ? "evaluation runs"
                  : "runs"}{" "}
                started. Stopped at sample{" "}
                {activePartialFailure.failedJob.sampleIndex} (run{" "}
                {activePartialFailure.failedJob.repeatIndex}):{" "}
                {activePartialFailure.error.summary}
              </p>
              <p className="m-0 text-el-ink">
                {activePartialFailure.error.remedy}
              </p>
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="font-medium text-el-danger">
                  Started runs:
                </span>
                {activePartialFailure.startedRuns.map((started) => (
                  <Link
                    key={`${started.runId}-${started.sampleIndex}-${started.repeatIndex}`}
                    to={`/live/${started.runId}`}
                    className="focus-ring inline-flex items-center gap-1 rounded border border-el-control-border bg-el-surface px-2 py-0.5 font-mono text-micro text-el-ink transition-colors hover:bg-el-hover"
                  >
                    <span>{started.runId}</span>
                    <ArrowUpRight
                      aria-hidden="true"
                      className="size-3 flex-none"
                    />
                  </Link>
                ))}
              </div>
            </div>
          </div>
          <div className="flex flex-none items-center gap-2">
            <button
              type="button"
              onClick={() => {
                if (runMutation.isPending) return;
                if (demoMutation.isError) demoMutation.reset();
                runMutation.mutate(activePartialFailure);
              }}
              disabled={runMutation.isPending || runUnavailable}
              className="focus-ring inline-flex h-8 items-center gap-1.5 rounded-md bg-el-action px-3 text-xs font-medium text-el-action-ink transition-colors hover:bg-el-action/90 disabled:cursor-not-allowed disabled:opacity-45"
            >
              {runMutation.isPending ? (
                <>
                  <Loader2
                    aria-hidden="true"
                    className="size-3 animate-spin motion-reduce:animate-none"
                  />
                  <span>Retrying…</span>
                </>
              ) : (
                <span>
                  Retry remaining {activePartialFailure.remainingJobs.length}{" "}
                  {activePartialFailure.remainingJobs.length === 1
                    ? "job"
                    : "jobs"}
                </span>
              )}
            </button>
            <button
              type="button"
              onClick={() => setPartialBatchFailure(null)}
              disabled={runMutation.isPending}
              className="focus-ring inline-flex h-8 items-center rounded-md border border-el-danger-control-border bg-el-surface px-3 text-xs font-medium text-el-ink transition-colors hover:bg-el-hover disabled:cursor-not-allowed disabled:opacity-45"
            >
              Dismiss
            </button>
          </div>
        </div>
      ) : (
        runFailure && (
          <div
            role="alert"
            className="border-t border-el-danger bg-el-danger-soft px-4 py-2 text-xs text-el-danger"
          >
            <span className="flex items-start gap-1.5">
              <CircleAlert aria-hidden="true" className="mt-0.5 size-3.5 flex-none" />
              <span>{runFailure.summary}</span>
            </span>
            <span className="block pl-5 text-el-ink">{runFailure.remedy}</span>
          </div>
        )
      )}
    </div>
  );
}
