import { useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Minus, Plus } from "lucide-react";
import { useEvaluationDatasets } from "../../hooks/useWorkflows";
import { useDatasetSamples } from "../../hooks/useDatasets";
import { listModelPacks, probeModels } from "../../api/client";
import { Button } from "../ui/button";
import type {
  ExecutionProfileRequest,
  ModelPackRef,
  WorkflowInputSchemaItem,
} from "../../api/types";
import { EvaluationConfigSection } from "./run-config/EvaluationConfigSection";
import { ModelSelectionSection } from "./run-config/ModelSelectionSection";
import { WorkflowInputsSection } from "./run-config/WorkflowInputsSection";
import {
  EMPTY_FILE_FIELD,
  SAMPLE_PREVIEW_LIMIT,
  buildInitialValues,
  compareProbedModels,
  parseModelPackRef,
  parseSelectedSamples,
  type DatasetSource,
  type FileFieldState,
} from "./run-config/shared";

export interface RunConfigValues {
  inputValues: Record<string, string>;
  executionProfile: ExecutionProfileRequest;
  rubricId: string;
  /** Full prefixed model id to force on every step; "" means no override. */
  modelOverride: string;
  /** Exact immutable routing pack selected for this run, or automatic policy. */
  modelPack?: ModelPackRef | null;
  evaluation: {
    enabled: boolean;
    datasetSource: DatasetSource;
    datasetId: string;
    evalSetId: string;
    selectedSamples: number[];
    runsPerRecord: number;
  };
}

/** Seed values for the evaluation panel (deep-link prefill). */
export interface InitialEvaluationConfig {
  datasetSource: DatasetSource;
  datasetId: string;
  evalSetId?: string;
  sampleText: string;
  runsPerRecord?: number;
}

interface RunConfigFormProps {
  inputs: WorkflowInputSchemaItem[];
  workflowName: string;
  onChange: (values: RunConfigValues) => void;
  /** When provided, opens the advanced panel and enables evaluation. */
  initialEvaluation?: InitialEvaluationConfig;
  /** Per-field validation errors keyed by workflow input name. */
  fieldErrors?: Record<string, string>;
}

export default function RunConfigForm({
  inputs,
  workflowName,
  onChange,
  initialEvaluation,
  fieldErrors,
}: RunConfigFormProps) {
  const [inputValues, setInputValues] = useState<Record<string, string>>(() =>
    buildInitialValues(inputs)
  );
  const [fileFields, setFileFields] = useState<Record<string, FileFieldState>>(
    {}
  );
  const seededSource = initialEvaluation?.datasetSource ?? "none";
  const [advancedOpen, setAdvancedOpen] = useState(initialEvaluation != null);
  const [runtime, setRuntime] =
    useState<ExecutionProfileRequest["runtime"]>("subprocess");
  const [rubricId, setRubricId] = useState("");
  const [modelOverride, setModelOverride] = useState("");
  const [modelPackKey, setModelPackKey] = useState("");
  const [evaluationEnabled, setEvaluationEnabled] = useState(
    seededSource !== "none"
  );
  const [datasetSource, setDatasetSource] =
    useState<DatasetSource>(seededSource);
  const [datasetId, setDatasetId] = useState(
    initialEvaluation?.datasetId ?? ""
  );
  const [evalSetId, setEvalSetId] = useState(
    initialEvaluation?.evalSetId ?? ""
  );
  const [sampleText, setSampleText] = useState(
    initialEvaluation?.sampleText ?? "0"
  );
  const [runsPerRecord, setRunsPerRecord] = useState(
    initialEvaluation?.runsPerRecord ?? 1
  );

  // Datasets are fetched lazily — only once the advanced panel is opened — via
  // the shared react-query hook so the result is cached and retried like the
  // rest of the data layer (replaces a hand-rolled fetch + cancellation dance).
  const datasetsQuery = useEvaluationDatasets(advancedOpen);
  const datasets = datasetsQuery.data ?? null;
  const datasetsLoading = datasetsQuery.isLoading;

  useEffect(() => {
    setInputValues(buildInitialValues(inputs));
    setFileFields({});
  }, [inputs]);

  const datasetOptions = useMemo(() => {
    if (!datasets) return [];
    if (datasetSource === "repository") return datasets.repository;
    if (datasetSource === "local") return datasets.local;
    return [];
  }, [datasetSource, datasets]);

  const evalSetOptions = datasets?.eval_sets ?? [];

  // Probe the model catalog lazily — only once the advanced panel is open —
  // sharing the page-level ["model-probe"] cache used elsewhere in the UI.
  const modelProbeQuery = useQuery({
    queryKey: ["model-probe"],
    queryFn: probeModels,
    enabled: advancedOpen,
  });
  const modelOptions = useMemo(
    () => [...(modelProbeQuery.data?.models ?? [])].sort(compareProbedModels),
    [modelProbeQuery.data]
  );
  const modelPacksQuery = useQuery({
    queryKey: ["model-packs"],
    queryFn: listModelPacks,
    enabled: advancedOpen,
  });
  const selectedModelPack = useMemo(
    () => parseModelPackRef(modelPackKey),
    [modelPackKey]
  );
  const selectedSamples = useMemo(
    () => parseSelectedSamples(sampleText),
    [sampleText]
  );

  // Selected-sample preview: fetch the first page of sample rows only when a
  // concrete repository/local dataset is chosen for an enabled evaluation.
  const previewSource =
    evaluationEnabled &&
    (datasetSource === "repository" || datasetSource === "local") &&
    datasetId !== ""
      ? datasetSource
      : null;
  const samplePreviewQuery = useDatasetSamples(
    previewSource,
    previewSource ? datasetId : null,
    0,
    SAMPLE_PREVIEW_LIMIT
  );

  const values = useMemo<RunConfigValues>(
    () => ({
      inputValues,
      executionProfile: { runtime },
      rubricId,
      modelOverride,
      modelPack: selectedModelPack,
      evaluation: {
        enabled: evaluationEnabled,
        datasetSource,
        datasetId,
        evalSetId,
        selectedSamples,
        runsPerRecord,
      },
    }),
    [
      datasetId,
      datasetSource,
      evalSetId,
      evaluationEnabled,
      inputValues,
      modelOverride,
      selectedModelPack,
      rubricId,
      runtime,
      runsPerRecord,
      selectedSamples,
    ]
  );

  useEffect(() => {
    onChange(values);
  }, [onChange, values]);

  const updateInputValue = (name: string, value: string) => {
    setInputValues((current) => ({ ...current, [name]: value }));
  };

  const updateFileField = (
    name: string,
    update: (current: FileFieldState) => FileFieldState
  ) => {
    setFileFields((current) => ({
      ...current,
      [name]: update(current[name] ?? EMPTY_FILE_FIELD),
    }));
  };

  const handleFileSelect = (name: string, file: File | null) => {
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      // readAsDataURL always yields a string; guard for the typed union.
      if (typeof reader.result === "string") {
        updateInputValue(name, reader.result);
        updateFileField(name, (current) => ({
          ...current,
          meta: { name: file.name, size: file.size },
          error: null,
        }));
      }
    };
    reader.onerror = () => {
      updateFileField(name, (current) => ({
        ...current,
        error: `failed to read ${file.name}`,
      }));
    };
    reader.readAsDataURL(file);
  };

  const clearFile = (name: string) => {
    updateInputValue(name, "");
    updateFileField(name, (current) => ({
      meta: null,
      error: null,
      resets: current.resets + 1,
    }));
  };

  const updateDatasetSource = (source: DatasetSource) => {
    setDatasetSource(source);
    setDatasetId("");
    setEvalSetId("");
    setEvaluationEnabled(source !== "none");
  };

  const datasetSelected =
    evaluationEnabled &&
    datasetSource !== "none" &&
    (datasetSource === "eval_set" ? evalSetId !== "" : datasetId !== "");

  const activeDatasetLabel =
    datasetSource === "eval_set" ? evalSetId || null : datasetId || null;

  return (
    <div data-testid="run-config-form" className="space-y-3">
      <WorkflowInputsSection
        inputs={inputs}
        inputValues={inputValues}
        fileFields={fileFields}
        fieldErrors={fieldErrors}
        datasetSelected={datasetSelected}
        activeDatasetLabel={activeDatasetLabel}
        sampleText={sampleText}
        onInputChange={updateInputValue}
        onFileSelect={handleFileSelect}
        onClearFile={clearFile}
      />

      <Button
        type="button"
        variant="ghost"
        size="sm"
        data-testid="advanced-toggle"
        aria-expanded={advancedOpen}
        onClick={() => setAdvancedOpen((open) => !open)}
        className="h-9 font-mono"
      >
        {advancedOpen ? (
          <Minus aria-hidden="true" />
        ) : (
          <Plus aria-hidden="true" />
        )}
        <span>advanced</span>
      </Button>

      {advancedOpen ? (
        <div data-testid="advanced-config-panel" className="space-y-3">
          <ModelSelectionSection
            workflowName={workflowName}
            modelPackKey={modelPackKey}
            onModelPackKeyChange={setModelPackKey}
            modelPacks={modelPacksQuery.data?.packs ?? []}
            activeModelPack={modelPacksQuery.data?.active}
            modelPacksLoading={modelPacksQuery.isLoading}
            modelPacksIsError={modelPacksQuery.isError}
            modelPacksError={modelPacksQuery.error}
            onRetryModelPacks={() => void modelPacksQuery.refetch()}
            modelOverride={modelOverride}
            onModelOverrideChange={setModelOverride}
            modelOptions={modelOptions}
            modelsLoading={modelProbeQuery.isLoading}
            modelsIsError={modelProbeQuery.isError}
            modelsError={modelProbeQuery.error}
            onRetryModels={() => void modelProbeQuery.refetch()}
            runtime={runtime}
            onRuntimeChange={setRuntime}
            rubricId={rubricId}
            onRubricIdChange={setRubricId}
          />
          <EvaluationConfigSection
            evaluationEnabled={evaluationEnabled}
            onEvaluationEnabledChange={setEvaluationEnabled}
            datasetSource={datasetSource}
            onDatasetSourceChange={updateDatasetSource}
            datasetId={datasetId}
            onDatasetIdChange={setDatasetId}
            evalSetId={evalSetId}
            onEvalSetIdChange={setEvalSetId}
            datasetOptions={datasetOptions}
            evalSetOptions={evalSetOptions}
            datasets={datasets}
            datasetsLoading={datasetsLoading}
            datasetsError={datasetsQuery.error}
            datasetsIsError={datasetsQuery.isError}
            onRetryDatasets={() => void datasetsQuery.refetch()}
            sampleText={sampleText}
            onSampleTextChange={setSampleText}
            runsPerRecord={runsPerRecord}
            onRunsPerRecordChange={setRunsPerRecord}
            showPreview={previewSource !== null}
            previewLoading={samplePreviewQuery.isLoading}
            previewIsError={samplePreviewQuery.isError}
            previewError={samplePreviewQuery.error}
            previewSamples={samplePreviewQuery.data?.samples}
            selectedSamples={selectedSamples}
            onRetryPreview={() => void samplePreviewQuery.refetch()}
          />
        </div>
      ) : null}
    </div>
  );
}
