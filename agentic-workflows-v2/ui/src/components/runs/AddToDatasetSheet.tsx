import { useId, useMemo, useState, type FormEvent } from "react";
import { AlertTriangle, Loader2, X } from "lucide-react";
import { useNavigate } from "react-router-dom";
import { toast } from "sonner";
import type {
  EvaluationDatasetOption,
  LocalDatasetSamplePayload,
  RunDetail,
} from "../../api/types";
import {
  useAppendLocalDatasetSample,
  useCreateLocalDataset,
  useEvaluationDatasets,
} from "../../hooks/useWorkflows";
import { Button } from "../ui/button";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetFooter,
  SheetHeader,
  SheetTitle,
} from "../ui/sheet";
import { FieldError, useFieldError } from "../el/FieldError";
import InlineError from "../states/InlineError";

export interface AddToDatasetSheetProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  run: RunDetail;
}

type DatasetTargetMode = "existing" | "create";

/**
 * Pick the default expected output from a run's final step output: the last
 * step with a non-empty output object. A single string value stands on its own,
 * and anything else keeps its structure and shows as formatted JSON.
 */
export function extractDefaultExpectedOutput(run: RunDetail): {
  text: string;
  value: unknown;
} {
  for (let i = run.steps.length - 1; i >= 0; i -= 1) {
    const output = run.steps[i]?.output;
    if (!output || typeof output !== "object") continue;
    const keys = Object.keys(output);
    if (keys.length === 0) continue;
    if (keys.length === 1) {
      const [onlyKey] = keys;
      const onlyValue = onlyKey !== undefined ? output[onlyKey] : undefined;
      if (typeof onlyValue === "string" && onlyValue.trim().length > 0) {
        return { text: onlyValue, value: onlyValue };
      }
    }
    return { text: JSON.stringify(output, null, 2), value: output };
  }
  return { text: "", value: null };
}

function parseInputsJson(raw: string): {
  value: Record<string, unknown> | null;
  error: string | null;
} {
  const trimmed = raw.trim();
  if (!trimmed) {
    return { value: null, error: "Run inputs must be a valid JSON object." };
  }
  try {
    const parsed: unknown = JSON.parse(trimmed);
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      return { value: null, error: "Run inputs must be a JSON object ({...})." };
    }
    return { value: parsed as Record<string, unknown>, error: null };
  } catch (err) {
    const detail = err instanceof Error ? err.message : "Syntax error";
    return { value: null, error: `Invalid JSON in run inputs: ${detail}` };
  }
}

function parseExpectedOutput(raw: string): {
  value: unknown;
  error: string | null;
} {
  const trimmed = raw.trim();
  if (!trimmed) {
    return { value: null, error: null };
  }
  // If the text looks like a JSON object or array, require valid JSON so broken
  // JSON edits are caught inline instead of saved as malformed text.
  if (trimmed.startsWith("{") || trimmed.startsWith("[")) {
    try {
      return { value: JSON.parse(trimmed), error: null };
    } catch (err) {
      const detail = err instanceof Error ? err.message : "Syntax error";
      return {
        value: null,
        error: `Invalid JSON in expected output: ${detail}`,
      };
    }
  }
  return { value: raw, error: null };
}

function formatDatasetOptionLabel(dataset: EvaluationDatasetOption): string {
  if (typeof dataset.sample_count === "number") {
    const noun = dataset.sample_count === 1 ? "sample" : "samples";
    return `${dataset.name} (${dataset.sample_count} ${noun})`;
  }
  return dataset.name;
}

const INPUT_CLASS =
  "w-full rounded-md border border-el-control-border bg-el-canvas px-3 py-2 text-xs text-el-ink placeholder:text-el-muted focus-ring";

const TEXTAREA_CLASS =
  "w-full rounded-md border border-el-control-border bg-el-subtle px-3 py-2 font-mono text-xs leading-5 text-el-ink placeholder:text-el-muted focus-ring";

export default function AddToDatasetSheet({
  open,
  onOpenChange,
  run,
}: Readonly<AddToDatasetSheetProps>) {
  const navigate = useNavigate();
  const datasetsQuery = useEvaluationDatasets(open);
  const createDataset = useCreateLocalDataset();
  const appendSample = useAppendLocalDatasetSample();

  const writableDatasets = useMemo(
    () => (datasetsQuery.data?.local ?? []).filter((d) => d.writable === true),
    [datasetsQuery.data]
  );

  // A failed refresh keeps the last list, so only a load with no list blocks.
  const catalogFailed = datasetsQuery.isLoadingError;

  const [modeOverride, setModeOverride] = useState<DatasetTargetMode | null>(
    null
  );
  const mode: DatasetTargetMode =
    modeOverride ??
    (datasetsQuery.data !== undefined && writableDatasets.length === 0
      ? "create"
      : "existing");

  const [selectedDatasetId, setSelectedDatasetId] = useState<string>("");
  const effectiveDatasetId =
    selectedDatasetId &&
    writableDatasets.some((d) => d.id === selectedDatasetId)
      ? selectedDatasetId
      : (writableDatasets[0]?.id ?? "");

  const [newDatasetName, setNewDatasetName] = useState("");
  const [newDatasetDescription, setNewDatasetDescription] = useState("");
  const [inputsText, setInputsText] = useState(() =>
    JSON.stringify(run.inputs ?? {}, null, 2)
  );
  const [defaultOutput] = useState(() => extractDefaultExpectedOutput(run));
  const [expectedOutputText, setExpectedOutputText] = useState(
    defaultOutput.text
  );
  const [submittedOnce, setSubmittedOnce] = useState(false);

  const targetSelectId = useId();
  const nameInputId = useId();
  const descriptionInputId = useId();
  const inputsFieldId = useId();
  const outputFieldId = useId();

  const parsedInputs = useMemo(() => parseInputsJson(inputsText), [inputsText]);
  const parsedOutput = useMemo(
    () =>
      // Text output that starts with "[" or "{" is not always JSON, so save what
      // the run recorded as it was unless someone edits it.
      expectedOutputText === defaultOutput.text
        ? { value: defaultOutput.value, error: null }
        : parseExpectedOutput(expectedOutputText),
    [expectedOutputText, defaultOutput]
  );

  const targetError =
    submittedOnce &&
    mode === "existing" &&
    !effectiveDatasetId &&
    !catalogFailed
      ? "Select a local dataset or switch to Create new dataset."
      : null;
  const nameError =
    submittedOnce && mode === "create" && !newDatasetName.trim()
      ? "Enter a dataset name."
      : null;

  const targetFieldError = useFieldError(targetError);
  const nameFieldError = useFieldError(nameError);
  const inputsFieldError = useFieldError(parsedInputs.error);
  const outputFieldError = useFieldError(parsedOutput.error);

  const isSubmitting = createDataset.isPending || appendSample.isPending;
  const mutationError =
    mode === "create"
      ? createDataset.isError
        ? createDataset.error
        : null
      : appendSample.isError
        ? appendSample.error
        : null;

  const hasBlockingErrors = Boolean(
    parsedInputs.error ||
      parsedOutput.error ||
      (mode === "existing" && !effectiveDatasetId)
  );

  function handleModeChange(nextMode: DatasetTargetMode) {
    if (isSubmitting) return;
    setModeOverride(nextMode);
    createDataset.reset();
    appendSample.reset();
  }

  function handleOpenChange(nextOpen: boolean) {
    if (!nextOpen && isSubmitting) return;
    onOpenChange(nextOpen);
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSubmittedOnce(true);

    if (
      parsedInputs.error ||
      !parsedInputs.value ||
      parsedOutput.error ||
      (mode === "existing" && !effectiveDatasetId) ||
      (mode === "create" && !newDatasetName.trim())
    ) {
      return;
    }

    const samplePayload: LocalDatasetSamplePayload = {
      inputs: parsedInputs.value,
      expected_output: parsedOutput.value,
      source_run_id: run.run_id,
      workflow_name: run.workflow_name,
    };

    try {
      const result =
        mode === "create"
          ? await createDataset.mutateAsync({
              name: newDatasetName.trim(),
              description: newDatasetDescription.trim(),
              sample: samplePayload,
            })
          : await appendSample.mutateAsync({
              datasetId: effectiveDatasetId,
              sample: samplePayload,
            });

      onOpenChange(false);
      const targetUrl = `/datasets?source=local&dataset=${encodeURIComponent(
        result.dataset.id
      )}`;
      toast.success(
        mode === "create"
          ? `Created "${result.dataset.name}" with 1 example`
          : `Added example to "${result.dataset.name}"`,
        {
          description: `${run.run_id} · ${run.workflow_name}`,
          action: {
            label: "Open in Datasets",
            onClick: () => navigate(targetUrl),
          },
        }
      );
    } catch {
      // Error surfaced inline via mutationError.
    }
  }

  return (
    <Sheet open={open} onOpenChange={handleOpenChange}>
      <SheetContent
        side="right"
        showCloseButton={false}
        onEscapeKeyDown={(event) => {
          if (isSubmitting) event.preventDefault();
        }}
        onPointerDownOutside={(event) => {
          if (isSubmitting) event.preventDefault();
        }}
        onInteractOutside={(event) => {
          if (isSubmitting) event.preventDefault();
        }}
        className="gap-0 bg-el-raised p-0 sm:data-[side=right]:max-w-[440px]"
      >
        <form
          onSubmit={(e) => void handleSubmit(e)}
          noValidate
          className="flex h-full min-h-0 flex-col"
        >
          {/* Sheet Header */}
          <SheetHeader className="flex-row items-start justify-between gap-2 border-b border-el-divider px-6 py-4">
            <div className="min-w-0">
              <SheetTitle className="text-lg font-semibold text-el-ink">
                Add run to dataset
              </SheetTitle>
              <SheetDescription className="mt-0.5 truncate font-mono text-xs text-el-muted">
                <span className="text-el-ink">{run.run_id}</span> ·{" "}
                <span className="text-el-ink">{run.workflow_name}</span>
              </SheetDescription>
            </div>
            <Button
              type="button"
              variant="ghost"
              size="icon-sm"
              aria-label="Close"
              disabled={isSubmitting}
              onClick={() => handleOpenChange(false)}
              className="flex-none text-el-muted hover:text-el-ink"
            >
              <X aria-hidden="true" />
            </Button>
          </SheetHeader>

          {/* Sheet Body */}
          <div className="flex-1 space-y-4 overflow-y-auto px-6 py-4">
            {/* Segmented Mode Toggle */}
            <div
              role="group"
              aria-label="Dataset destination mode"
              className="grid grid-cols-2 gap-1 rounded-md border border-el-divider bg-el-subtle p-1"
            >
              <button
                type="button"
                aria-pressed={mode === "existing"}
                disabled={isSubmitting}
                onClick={() => handleModeChange("existing")}
                className={`focus-ring rounded px-2.5 py-1.5 text-xs font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${
                  mode === "existing"
                    ? "border border-el-control-border bg-el-raised text-el-ink shadow-xs"
                    : "border border-transparent text-el-muted hover:text-el-ink"
                }`}
              >
                Existing local dataset
              </button>
              <button
                type="button"
                aria-pressed={mode === "create"}
                disabled={isSubmitting}
                onClick={() => handleModeChange("create")}
                className={`focus-ring rounded px-2.5 py-1.5 text-xs font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${
                  mode === "create"
                    ? "border border-el-control-border bg-el-raised text-el-ink shadow-xs"
                    : "border border-transparent text-el-muted hover:text-el-ink"
                }`}
              >
                Create new dataset
              </button>
            </div>

            {mode === "existing" ? (
              <div className="space-y-1.5">
                <label
                  htmlFor={targetSelectId}
                  className="block text-xs font-medium text-el-ink"
                >
                  Target dataset
                </label>
                {datasetsQuery.isLoading ||
                (catalogFailed && datasetsQuery.isFetching) ? (
                  <p className="text-xs text-el-muted">
                    Loading local datasets…
                  </p>
                ) : catalogFailed ? (
                  <InlineError
                    message="Could not load local datasets."
                    error={datasetsQuery.error}
                    onRetry={() => {
                      void datasetsQuery.refetch();
                    }}
                  />
                ) : writableDatasets.length === 0 ? (
                  <div className="rounded-md border border-el-divider bg-el-subtle px-3 py-2 text-xs text-el-muted">
                    No writable local datasets yet. Switch to{" "}
                    <button
                      type="button"
                      disabled={isSubmitting}
                      onClick={() => handleModeChange("create")}
                      className="font-medium text-el-accent underline underline-offset-2"
                    >
                      Create new dataset
                    </button>{" "}
                    to start one.
                  </div>
                ) : (
                  <select
                    id={targetSelectId}
                    value={effectiveDatasetId}
                    onChange={(e) => setSelectedDatasetId(e.target.value)}
                    className={INPUT_CLASS}
                    {...targetFieldError.controlProps}
                  >
                    {writableDatasets.map((dataset) => (
                      <option key={dataset.id} value={dataset.id}>
                        {formatDatasetOptionLabel(dataset)}
                      </option>
                    ))}
                  </select>
                )}
                <FieldError
                  id={targetFieldError.errorId}
                  message={targetError}
                />
              </div>
            ) : (
              <div className="space-y-3">
                {catalogFailed ? (
                  <div
                    role="status"
                    className="flex items-start gap-2 rounded-md border border-el-warning/40 bg-el-warning-soft px-3 py-2 text-xs leading-5 text-el-ink"
                  >
                    <AlertTriangle
                      aria-hidden="true"
                      className="mt-0.5 size-4 flex-none text-el-warning"
                    />
                    <span>
                      Could not load existing local datasets, so existing
                      dataset names could not be verified. You can still create
                      a new dataset.
                    </span>
                  </div>
                ) : null}
                <div className="space-y-1.5">
                  <label
                    htmlFor={nameInputId}
                    className="block text-xs font-medium text-el-ink"
                  >
                    Dataset name
                  </label>
                  <input
                    id={nameInputId}
                    type="text"
                    maxLength={120}
                    value={newDatasetName}
                    onChange={(e) => setNewDatasetName(e.target.value)}
                    placeholder="code_review_regressions"
                    className={INPUT_CLASS}
                    {...nameFieldError.controlProps}
                  />
                  <FieldError
                    id={nameFieldError.errorId}
                    message={nameError}
                  />
                </div>
                <div className="space-y-1.5">
                  <label
                    htmlFor={descriptionInputId}
                    className="block text-xs font-medium text-el-ink"
                  >
                    Description{" "}
                    <span className="font-normal text-el-muted">(optional)</span>
                  </label>
                  <input
                    id={descriptionInputId}
                    type="text"
                    maxLength={500}
                    value={newDatasetDescription}
                    onChange={(e) => setNewDatasetDescription(e.target.value)}
                    placeholder="Short description of this regression set"
                    className={INPUT_CLASS}
                  />
                </div>
              </div>
            )}

            {/* Run Inputs JSON */}
            <div className="space-y-1.5">
              <label
                htmlFor={inputsFieldId}
                className="block text-xs font-medium text-el-ink"
              >
                Run inputs
              </label>
              <textarea
                id={inputsFieldId}
                rows={5}
                spellCheck={false}
                value={inputsText}
                onChange={(e) => setInputsText(e.target.value)}
                className={TEXTAREA_CLASS}
                {...inputsFieldError.controlProps}
              />
              <FieldError
                id={inputsFieldError.errorId}
                message={parsedInputs.error}
              />
            </div>

            {/* Expected Output */}
            <div className="space-y-1.5">
              <label
                htmlFor={outputFieldId}
                className="block text-xs font-medium text-el-ink"
              >
                Expected output
              </label>
              <textarea
                id={outputFieldId}
                rows={5}
                spellCheck={false}
                value={expectedOutputText}
                onChange={(e) => setExpectedOutputText(e.target.value)}
                placeholder="Enter expected output text or JSON"
                className={`${TEXTAREA_CLASS} bg-el-canvas`}
                {...outputFieldError.controlProps}
              />
              <FieldError
                id={outputFieldError.errorId}
                message={parsedOutput.error}
              />
            </div>

            {mutationError ? (
              <InlineError
                message="Could not save example to dataset."
                error={mutationError}
              />
            ) : null}
          </div>

          {/* Sheet Footer */}
          <SheetFooter className="flex-row items-center justify-end gap-2 border-t border-el-divider bg-el-raised px-6 py-4">
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={isSubmitting}
              onClick={() => handleOpenChange(false)}
              className="h-9"
            >
              Cancel
            </Button>
            <Button
              type="submit"
              variant="default"
              size="sm"
              disabled={isSubmitting || hasBlockingErrors}
              className="h-9"
            >
              {isSubmitting ? (
                <>
                  <Loader2 aria-hidden="true" className="animate-spin" />
                  <span>Saving…</span>
                </>
              ) : (
                "Save example"
              )}
            </Button>
          </SheetFooter>
        </form>
      </SheetContent>
    </Sheet>
  );
}
