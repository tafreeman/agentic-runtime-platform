import { useId } from "react";
import type {
  DatasetSampleSummary,
  EvaluationDatasetOption,
  EvaluationDatasetsResponse,
  EvaluationSetOption,
} from "../../../api/types";
import InlineError from "../../states/InlineError";
import {
  CARD_CLASS,
  CONTROL_CLASS,
  FIELD_LABEL_CLASS,
  samplePreviewLine,
  type DatasetSource,
} from "./shared";

interface DatasetSelectorProps {
  id: string;
  datasetSource: DatasetSource;
  datasetId: string;
  evalSetId: string;
  datasetOptions: EvaluationDatasetOption[];
  evalSetOptions: EvaluationSetOption[];
  datasetsLoading: boolean;
  onDatasetIdChange: (id: string) => void;
  onEvalSetIdChange: (id: string) => void;
}

function DatasetSelector({
  id,
  datasetSource,
  datasetId,
  evalSetId,
  datasetOptions,
  evalSetOptions,
  datasetsLoading,
  onDatasetIdChange,
  onEvalSetIdChange,
}: Readonly<DatasetSelectorProps>) {
  if (datasetSource === "repository" || datasetSource === "local") {
    return (
      <div>
        <label htmlFor={id} className={`mb-1 block ${FIELD_LABEL_CLASS}`}>
          Dataset
        </label>
        <select
          id={id}
          value={datasetId}
          onChange={(event) => onDatasetIdChange(event.target.value)}
          className={`w-full ${CONTROL_CLASS}`}
          disabled={datasetsLoading}
        >
          <option value="">
            {datasetsLoading ? "loading datasets..." : "select dataset"}
          </option>
          {datasetOptions.map((dataset) => (
            <option key={dataset.id} value={dataset.id}>
              {dataset.name} ({dataset.sample_count ?? "?"})
            </option>
          ))}
        </select>
      </div>
    );
  }
  if (datasetSource === "eval_set") {
    return (
      <div>
        <label htmlFor={id} className={`mb-1 block ${FIELD_LABEL_CLASS}`}>
          Evaluation set
        </label>
        <select
          id={id}
          value={evalSetId}
          onChange={(event) => onEvalSetIdChange(event.target.value)}
          className={`w-full ${CONTROL_CLASS}`}
          disabled={datasetsLoading}
        >
          <option value="">
            {datasetsLoading ? "loading eval sets..." : "select eval set"}
          </option>
          {evalSetOptions.map((evalSet) => (
            <option key={evalSet.id} value={evalSet.id}>
              {evalSet.name} ({evalSet.datasets.length})
            </option>
          ))}
        </select>
      </div>
    );
  }
  return (
    <div>
      <span className={`mb-1 block ${FIELD_LABEL_CLASS}`}>Dataset</span>
      <div className="flex items-center rounded-md border border-el-divider bg-el-canvas px-2 py-1.5 text-xs text-el-muted">
        no dataset
      </div>
    </div>
  );
}

interface SamplePreviewProps {
  isLoading: boolean;
  isError: boolean;
  error: unknown;
  samples: DatasetSampleSummary[] | undefined;
  selectedSamples: number[];
  onRetry: () => void;
}

function SamplePreview({
  isLoading,
  isError,
  error,
  samples,
  selectedSamples,
  onRetry,
}: Readonly<SamplePreviewProps>) {
  if (isLoading) {
    return <div className="text-xs text-el-muted">loading samples…</div>;
  }
  if (isError) {
    return (
      <InlineError
        message="Couldn't load the sample preview."
        error={error}
        onRetry={onRetry}
      />
    );
  }
  if (!samples) return null;
  return (
    <>
      {selectedSamples.map((index) => (
        <div
          key={index}
          data-testid={`sample-preview-line-${index}`}
          className="truncate text-xs text-el-muted"
        >
          {samplePreviewLine(index, samples)}
        </div>
      ))}
    </>
  );
}

interface EvaluationConfigSectionProps {
  evaluationEnabled: boolean;
  onEvaluationEnabledChange: (enabled: boolean) => void;
  datasetSource: DatasetSource;
  onDatasetSourceChange: (source: DatasetSource) => void;
  datasetId: string;
  onDatasetIdChange: (id: string) => void;
  evalSetId: string;
  onEvalSetIdChange: (id: string) => void;
  datasetOptions: EvaluationDatasetOption[];
  evalSetOptions: EvaluationSetOption[];
  datasets: EvaluationDatasetsResponse | null;
  datasetsLoading: boolean;
  datasetsError: unknown;
  datasetsIsError: boolean;
  onRetryDatasets: () => void;
  sampleText: string;
  onSampleTextChange: (text: string) => void;
  runsPerRecord: number;
  onRunsPerRecordChange: (runs: number) => void;
  showPreview: boolean;
  previewLoading: boolean;
  previewIsError: boolean;
  previewError: unknown;
  previewSamples: DatasetSampleSummary[] | undefined;
  selectedSamples: number[];
  onRetryPreview: () => void;
}

export function EvaluationConfigSection({
  evaluationEnabled,
  onEvaluationEnabledChange,
  datasetSource,
  onDatasetSourceChange,
  datasetId,
  onDatasetIdChange,
  evalSetId,
  onEvalSetIdChange,
  datasetOptions,
  evalSetOptions,
  datasets,
  datasetsLoading,
  datasetsError,
  datasetsIsError,
  onRetryDatasets,
  sampleText,
  onSampleTextChange,
  runsPerRecord,
  onRunsPerRecordChange,
  showPreview,
  previewLoading,
  previewIsError,
  previewError,
  previewSamples,
  selectedSamples,
  onRetryPreview,
}: Readonly<EvaluationConfigSectionProps>) {
  const datasetSourceId = useId();
  const datasetIdField = useId();
  const sampleIndexesId = useId();
  const runsPerRecordId = useId();

  return (
    <div data-testid="evaluation-config" className={`p-3 ${CARD_CLASS}`}>
      <label className="flex min-h-9 cursor-pointer items-center gap-2 text-xs font-semibold text-el-ink">
        <input
          type="checkbox"
          checked={evaluationEnabled}
          onChange={(event) => onEvaluationEnabledChange(event.target.checked)}
          className="focus-ring size-4 accent-el-action"
        />
        Enable evaluation
      </label>
      <div className="mt-2.5 space-y-2.5">
        <div>
          <label
            htmlFor={datasetSourceId}
            className={`mb-1 block ${FIELD_LABEL_CLASS}`}
          >
            Dataset source
          </label>
          <select
            id={datasetSourceId}
            value={datasetSource}
            onChange={(event) =>
              onDatasetSourceChange(event.target.value as DatasetSource)
            }
            className={`w-full ${CONTROL_CLASS}`}
          >
            <option value="none">none</option>
            <option value="repository">repository</option>
            <option value="local">local</option>
            <option value="eval_set">eval set</option>
          </select>
        </div>

        <DatasetSelector
          id={datasetIdField}
          datasetSource={datasetSource}
          datasetId={datasetId}
          evalSetId={evalSetId}
          datasetOptions={datasetOptions}
          evalSetOptions={evalSetOptions}
          datasetsLoading={datasetsLoading}
          onDatasetIdChange={onDatasetIdChange}
          onEvalSetIdChange={onEvalSetIdChange}
        />

        <div className="grid grid-cols-2 gap-2">
          <div className="min-w-0">
            <label
              htmlFor={sampleIndexesId}
              className={`mb-1 block ${FIELD_LABEL_CLASS}`}
            >
              Sample indexes
            </label>
            <input
              id={sampleIndexesId}
              value={sampleText}
              onChange={(event) => onSampleTextChange(event.target.value)}
              placeholder="0,1,2"
              className={`w-full min-w-0 ${CONTROL_CLASS}`}
            />
          </div>
          <div className="min-w-0">
            <label
              htmlFor={runsPerRecordId}
              className={`mb-1 block ${FIELD_LABEL_CLASS}`}
            >
              Runs per record
            </label>
            <input
              id={runsPerRecordId}
              type="number"
              min={1}
              value={runsPerRecord}
              onChange={(event) =>
                onRunsPerRecordChange(
                  Math.max(1, Number.parseInt(event.target.value, 10) || 1)
                )
              }
              className={`w-full min-w-0 ${CONTROL_CLASS}`}
            />
          </div>
        </div>
      </div>
      {showPreview ? (
        <div data-testid="sample-preview" className="mt-2 space-y-0.5">
          <SamplePreview
            isLoading={previewLoading}
            isError={previewIsError}
            error={previewError}
            samples={previewSamples}
            selectedSamples={selectedSamples}
            onRetry={onRetryPreview}
          />
        </div>
      ) : null}
      {datasetsIsError ? (
        <InlineError
          className="mt-2"
          message="Couldn't load datasets."
          error={datasetsError}
          onRetry={onRetryDatasets}
        />
      ) : datasets ? (
        <div className="mt-2 text-xs text-el-muted">
          {datasets.repository.length} repository · {datasets.local.length} local ·{" "}
          {datasets.eval_sets.length} eval sets
        </div>
      ) : null}
    </div>
  );
}
