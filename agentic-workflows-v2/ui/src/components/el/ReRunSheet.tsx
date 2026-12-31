import { useId, type ReactNode } from "react";
import { AlertTriangle, GitBranch, Loader2 } from "lucide-react";

import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@/components/ui/dialog";

import InlineError from "../states/InlineError";
import { Button } from "./Button";
import { FieldError, useFieldError } from "./FieldError";

const ABSENT = "—";
const DEFAULT_LEDE =
  "Review what this re-run reuses and dispatches. Nothing runs until you confirm.";
const DEFAULT_FORK_LEDE =
  "Create a new forked run from this step without mutating the parent run. Nothing runs until you confirm.";

/** A step the re-run will dispatch again. */
export interface ReRunStep {
  readonly stepName: string;
  readonly tier?: number | null;
}

/** A selectable step option in fork mode. */
export interface ReRunStepOption {
  readonly stepName: string;
  readonly status?: string;
  readonly forkable: boolean;
  readonly nonForkableReason?: string | null;
  readonly source?: "live_checkpoint" | "native_checkpoint" | "run_log";
}

/** The route a tier will take on the re-run. */
export interface ReRunRoute {
  readonly tier: number;
  /** The `provider:model` that will answer. `null` is unknown and prints "—". */
  readonly model: string | null;
  /** What to know about it: "no fallback". */
  readonly note?: string | null;
}

/** The suggested fix, pre-selected so the default path is the one that can succeed. */
export interface ReRunFix {
  /** "Use routed models" plus the cause, with identifiers in `<code>`. */
  readonly label: ReactNode;
  readonly checked: boolean;
  readonly onCheckedChange: (checked: boolean) => void;
}

/** Rehydration source badge metadata for fork mode. */
export interface ReRunSourceBadge {
  readonly source: "live_checkpoint" | "native_checkpoint" | "run_log";
  readonly checkpointId?: string | null;
}

function plural(count: number, noun: string): string {
  return `${count} ${noun}${count === 1 ? "" : "s"}`;
}

/** "on T2", or "on T1 to T3" across several tiers; empty when no step names one. */
function tierSpan(steps: readonly ReRunStep[]): string {
  const tiers = steps.flatMap((step) => (step.tier == null ? [] : [step.tier]));
  if (tiers.length === 0) return "";
  const low = Math.min(...tiers);
  const high = Math.max(...tiers);
  return low === high ? ` on T${low}` : ` on T${low} to T${high}`;
}

function sourceBadgeLabel(source: ReRunSourceBadge["source"]): string {
  if (source === "live_checkpoint") return "Live checkpoint";
  if (source === "native_checkpoint") return "Saved checkpoint";
  return "Rehydrated from run log";
}

function formatInputOverridesError(
  error: string | null | undefined
): string | null {
  if (!error) return null;
  if (/input overrides/i.test(error)) return error;
  if (/^invalid json\b/i.test(error)) {
    return error.replace(/^invalid json\b/i, "Invalid JSON in input overrides");
  }
  return `Input overrides: ${error}`;
}

export interface ReRunSheetProps {
  open: boolean;
  /** Called with `false` on Cancel and Esc. */
  onOpenChange: (open: boolean) => void;
  /** Runs only from the primary button. */
  onConfirm: () => void;
  /** The step the re-run or fork starts from. */
  fromStep: string;
  /** "rerun" (default) for failed-step resume; "fork" for arbitrary-step time-travel fork. */
  mode?: "rerun" | "fork";
  /** Rehydration source badge shown in fork mode. */
  sourceBadge?: ReRunSourceBadge;
  /** Optional step selector options for switching fork target inside the sheet. */
  stepOptions?: readonly ReRunStepOption[];
  /** Called when the user selects a different target step in fork mode. */
  onFromStepChange?: (stepName: string) => void;
  /** Tracked files modified on disk since the parent run (ADR-026). */
  changedFiles?: readonly string[];
  /** Plain-text ADR-026 changed-file notice. */
  changedFilesNotice?: string | null;
  /** Raw JSON text for optional step input overrides. */
  inputOverridesText?: string;
  /** Called when the user edits the input overrides JSON textarea. */
  onInputOverridesTextChange?: (next: string) => void;
  /** Inline JSON validation error for input overrides. */
  inputOverridesError?: string | null;
  /** Optional model override value ("" = default routed model). */
  modelOverride?: string;
  /** Called when the user changes the model override dropdown. */
  onModelOverrideChange?: (next: string) => void;
  /** Available model candidates for the model override dropdown. */
  modelOptions?: readonly string[];
  /** Why an unchanged re-run would fail, when the cause is configuration. */
  reason?: ReactNode;
  fix?: ReRunFix;
  /** Artifact names the re-run reuses. `null` is unknown and prints "—". */
  reuses: readonly string[] | null;
  /** Steps the re-run dispatches again, with their tiers. `null` is unknown. */
  dispatches: readonly ReRunStep[] | null;
  routes?: readonly ReRunRoute[];
  /** The dispatch is in flight: the primary shows a spinner and ignores clicks. */
  submitting?: boolean;
  /** The failure, shown inline under the facts. */
  error?: string | null;
  /** True while checkpoint metadata is still loading (disables confirm). */
  loadingCheckpoints?: boolean;
  /** Error from fetching checkpoint metadata (renders InlineError + disables confirm). */
  checkpointsError?: unknown;
  /** Retries the failed checkpoint fetch when checkpointsError is set. */
  onRetryCheckpoints?: () => void;
}

const COMMA_LIST =
  "m-0 inline-flex list-none flex-wrap gap-x-1 p-0 font-mono text-[13px] text-el-ink [&_li]:after:content-[','] [&_li:last-child]:after:content-['']";

function IdList({ items }: Readonly<{ items: readonly string[] }>) {
  return (
    <ul className={COMMA_LIST}>
      {items.map((item) => (
        <li key={item}>{item}</li>
      ))}
    </ul>
  );
}

/**
 * The only way into a re-run or step fork. Says what will be reused and what
 * will be dispatched before anything runs, with one primary that names the
 * count. Esc and Cancel close it; focus returns to whatever opened it.
 */
export function ReRunSheet({
  open,
  onOpenChange,
  onConfirm,
  fromStep,
  mode = "rerun",
  sourceBadge,
  stepOptions,
  onFromStepChange,
  changedFiles,
  changedFilesNotice,
  inputOverridesText,
  onInputOverridesTextChange,
  inputOverridesError,
  modelOverride,
  onModelOverrideChange,
  modelOptions,
  reason,
  fix,
  reuses,
  dispatches,
  routes,
  submitting = false,
  error,
  loadingCheckpoints = false,
  checkpointsError,
  onRetryCheckpoints,
}: Readonly<ReRunSheetProps>) {
  const fixId = useId();
  const stepSelectId = useId();
  const overridesId = useId();
  const modelSelectId = useId();
  const isFork = mode === "fork";
  const hasCheckpointsError = Boolean(checkpointsError);
  const selectedStepOption = stepOptions?.find((opt) => opt.stepName === fromStep);
  const selectedNotForkable = Boolean(
    selectedStepOption && !selectedStepOption.forkable
  );
  const stepErrorMessage =
    selectedNotForkable && selectedStepOption?.nonForkableReason
      ? selectedStepOption.nonForkableReason
      : null;
  const formattedInputOverridesError =
    formatInputOverridesError(inputOverridesError);
  const stepFieldError = useFieldError(stepErrorMessage);
  const overridesFieldError = useFieldError(formattedInputOverridesError);
  const missingOrEmptyDispatches =
    dispatches === null || dispatches.length === 0;
  const confirmDisabled =
    loadingCheckpoints ||
    hasCheckpointsError ||
    missingOrEmptyDispatches ||
    selectedNotForkable ||
    Boolean(inputOverridesError);

  let confirmLabel = isFork ? "Fork & run" : "Re-run";
  if (dispatches && dispatches.length > 0) {
    confirmLabel = isFork
      ? `Fork & run ${plural(dispatches.length, "step")}`
      : `Re-run ${plural(dispatches.length, "step")}`;
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        showCloseButton={false}
        className="max-h-[90vh] gap-4 overflow-y-auto sm:max-w-[560px]"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <DialogTitle className="flex items-center gap-2 text-xl leading-7 font-bold [&_code]:font-mono [&_code]:text-[0.9em]">
            {isFork ? (
              <GitBranch aria-hidden="true" className="size-4 text-el-accent" />
            ) : null}
            <span>
              {isFork
                ? "Fork from"
                : fix
                  ? "Fix & re-run from"
                  : "Re-run from"}{" "}
              <code>{fromStep}</code>
            </span>
          </DialogTitle>
          {sourceBadge ? (
            <span
              data-testid="fork-source-badge"
              className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-micro font-medium ${
                sourceBadge.source === "live_checkpoint"
                  ? "border-el-accent-strong bg-el-accent-soft text-el-ink"
                  : "border-el-divider bg-el-subtle text-el-secondary"
              }`}
              title={
                sourceBadge.checkpointId
                  ? `Checkpoint ${sourceBadge.checkpointId}`
                  : undefined
              }
            >
              <span
                aria-hidden="true"
                className={`size-1.5 rounded-full ${
                  sourceBadge.source === "live_checkpoint"
                    ? "bg-el-success"
                    : "bg-el-accent"
                }`}
              />
              {sourceBadgeLabel(sourceBadge.source)}
            </span>
          ) : null}
        </div>
        <DialogDescription className="text-sm leading-[22px] text-el-secondary [&_code]:font-mono [&_code]:text-[0.9em] [&_code]:text-el-ink">
          {reason ?? (isFork ? DEFAULT_FORK_LEDE : DEFAULT_LEDE)}
        </DialogDescription>

        {loadingCheckpoints ? (
          <div
            role="status"
            data-testid="checkpoints-loading"
            className="flex items-center gap-2 rounded-md border border-el-divider bg-el-subtle px-3 py-2 text-xs text-el-muted"
          >
            <Loader2 aria-hidden="true" className="size-3.5 animate-spin" />
            <span>Loading checkpoint details…</span>
          </div>
        ) : hasCheckpointsError ? (
          <InlineError
            data-testid="checkpoints-error"
            message="Couldn't load checkpoint details."
            error={checkpointsError}
            onRetry={onRetryCheckpoints}
          />
        ) : null}

        {changedFiles && changedFiles.length > 0 ? (
          <div
            role="status"
            data-testid="changed-files-banner"
            className="flex items-start gap-2.5 rounded-md border border-el-warning/40 bg-el-warning-soft px-3.5 py-2.5 text-xs leading-5 text-el-ink"
          >
            <AlertTriangle
              aria-hidden="true"
              className="mt-0.5 size-4 flex-none text-el-warning"
            />
            <div className="min-w-0 space-y-1">
              <div className="font-medium">
                {plural(changedFiles.length, "file")} modified on disk since the
                parent run
              </div>
              <ul className="m-0 list-none space-y-0.5 p-0 font-mono text-micro text-el-secondary">
                {changedFiles.map((filePath) => (
                  <li key={filePath} className="truncate">
                    {filePath}
                  </li>
                ))}
              </ul>
              {changedFilesNotice ? (
                <p className="m-0 text-micro text-el-muted">
                  {changedFilesNotice}
                </p>
              ) : null}
            </div>
          </div>
        ) : null}

        {stepOptions && stepOptions.length > 0 && onFromStepChange ? (
          <div className="space-y-1">
            <label
              htmlFor={stepSelectId}
              className="block text-xs font-medium text-el-secondary"
            >
              Start from step
            </label>
            <select
              id={stepSelectId}
              aria-label="Start from step"
              value={fromStep}
              onChange={(event) => onFromStepChange(event.target.value)}
              {...stepFieldError.controlProps}
              className="focus-ring h-9 w-full rounded-md border border-el-control-border bg-el-surface px-2.5 font-mono text-xs text-el-ink aria-invalid:border-el-danger"
            >
              {stepOptions.map((opt) => (
                <option
                  key={opt.stepName}
                  value={opt.stepName}
                  disabled={!opt.forkable}
                >
                  {opt.stepName}
                  {opt.status ? ` (${opt.status})` : ""}
                  {!opt.forkable ? " — not forkable" : ""}
                </option>
              ))}
            </select>
            <FieldError
              id={stepFieldError.errorId}
              message={stepErrorMessage}
            />
          </div>
        ) : null}

        {fix ? (
          <label
            htmlFor={fixId}
            className="flex cursor-pointer items-start gap-3 rounded-md border border-el-select bg-el-select-soft px-4 py-3 text-sm leading-5 text-el-ink [&_code]:font-mono [&_code]:text-[0.9em]"
          >
            <Checkbox
              id={fixId}
              checked={fix.checked}
              onCheckedChange={(next) => fix.onCheckedChange(next === true)}
              className="mt-0.5 data-[state=checked]:border-el-action data-[state=checked]:bg-el-action data-[state=checked]:text-el-action-ink"
            />
            <span>{fix.label}</span>
          </label>
        ) : null}

        <dl className="m-0 grid grid-cols-[max-content_minmax(0,1fr)] gap-x-6 gap-y-2 text-[13px] leading-5">
          <dt className="text-el-muted">Reuses</dt>
          <dd className="m-0 flex flex-wrap gap-x-1 text-el-secondary">
            {reuses === null ? (
              ABSENT
            ) : reuses.length === 0 ? (
              "Nothing"
            ) : (
              <>
                {plural(reuses.length, "artifact")}: <IdList items={reuses} />
              </>
            )}
          </dd>
          <dt className="text-el-muted">
            {isFork ? "Dispatches" : "Re-dispatches"}
          </dt>
          <dd className="m-0 flex flex-wrap gap-x-1 text-el-secondary">
            {dispatches === null ? (
              ABSENT
            ) : dispatches.length === 0 ? (
              "Nothing"
            ) : (
              <>
                {plural(dispatches.length, "step")}
                {tierSpan(dispatches)}: <IdList items={dispatches.map((s) => s.stepName)} />
              </>
            )}
          </dd>
          {routes?.map((route) => (
            <RouteRow key={route.tier} route={route} />
          ))}
        </dl>

        {onModelOverrideChange ? (
          <div className="space-y-1">
            <label
              htmlFor={modelSelectId}
              className="block text-xs font-medium text-el-secondary"
            >
              Model override <span className="font-normal text-el-muted">(optional)</span>
            </label>
            <select
              id={modelSelectId}
              aria-label="Model override"
              value={modelOverride ?? ""}
              onChange={(event) => onModelOverrideChange(event.target.value)}
              className="focus-ring h-9 w-full rounded-md border border-el-control-border bg-el-surface px-2.5 font-mono text-xs text-el-ink"
            >
              <option value="">Default routed model</option>
              {(modelOptions ?? []).map((model) => (
                <option key={model} value={model}>
                  {model}
                </option>
              ))}
            </select>
          </div>
        ) : null}

        {onInputOverridesTextChange ? (
          <div className="space-y-1">
            <label
              htmlFor={overridesId}
              className="block text-xs font-medium text-el-secondary"
            >
              Input overrides (JSON){" "}
              <span className="font-normal text-el-muted">(optional)</span>
            </label>
            <textarea
              id={overridesId}
              aria-label="Input overrides (JSON)"
              rows={4}
              value={inputOverridesText ?? ""}
              onChange={(event) => onInputOverridesTextChange(event.target.value)}
              placeholder='{"key": "value"}'
              spellCheck={false}
              {...overridesFieldError.controlProps}
              className="focus-ring w-full rounded-md border border-el-control-border bg-el-surface p-2.5 font-mono text-xs leading-5 text-el-ink placeholder:text-el-muted aria-invalid:border-el-danger"
            />
            <FieldError
              id={overridesFieldError.errorId}
              message={formattedInputOverridesError}
            />
          </div>
        ) : null}

        {error ? (
          <p role="alert" className="m-0 text-sm leading-5 text-el-danger">
            {error}
          </p>
        ) : null}
        <div className="flex justify-end gap-2 pt-2">
          <Button variant="secondary" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button
            variant="primary"
            loading={submitting}
            disabled={confirmDisabled}
            onClick={onConfirm}
          >
            {submitting
              ? isFork
                ? "Forking…"
                : "Re-running…"
              : confirmLabel}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}

function RouteRow({ route }: Readonly<{ route: ReRunRoute }>) {
  return (
    <>
      <dt className="text-el-muted">Tier {route.tier} route</dt>
      <dd className="m-0 text-el-secondary">
        {route.model ? (
          <code className="font-mono text-[13px] text-el-ink">{route.model}</code>
        ) : (
          ABSENT
        )}
        {route.note ? `, ${route.note}` : null}
      </dd>
    </>
  );
}
