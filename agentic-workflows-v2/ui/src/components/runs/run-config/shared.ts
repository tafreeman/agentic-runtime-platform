import type {
  DatasetSampleSummary,
  ModelPackRef,
  ProbedModel,
  WorkflowInputSchemaItem,
} from "../../../api/types";

export type DatasetSource = "none" | "repository" | "local" | "eval_set";

/** Hairline card shell for each advanced-config group (radius-lg). */
export const CARD_CLASS = "rounded-lg border border-el-divider bg-el-surface";

/**
 * Text-like control (input/select/textarea): raised surface, divider border,
 * radius-md, and the 2px --el-focus ring on keyboard focus (§10.2).
 */
export const CONTROL_CLASS =
  "focus-ring rounded-md border border-el-control-border bg-el-raised px-2 py-1.5 font-mono text-xs text-el-ink placeholder:text-el-muted aria-invalid:border-el-danger disabled:opacity-60";

/** Small uppercase field label (the 11px `label` tier). */
export const FIELD_LABEL_CLASS = "text-xs font-medium text-el-muted";

/** Input schema types that render a file picker instead of a text field. */
export const FILE_INPUT_TYPES = new Set(["image", "audio", "file"]);

/** How many sample rows the selected-sample preview fetches. */
export const SAMPLE_PREVIEW_LIMIT = 20;

/** Max characters of sample summary shown per preview line. */
const SAMPLE_PREVIEW_SUMMARY_CHARS = 60;

/** Per-field bookkeeping for media inputs (the value itself lives in
 * `inputValues` as a data: URL so it submits through the existing record). */
export interface FileFieldState {
  meta: { name: string; size: number } | null;
  error: string | null;
  /** Bumped on clear so the native file input remounts (and resets). */
  resets: number;
}

export const EMPTY_FILE_FIELD: FileFieldState = {
  meta: null,
  error: null,
  resets: 0,
};

export function defaultValue(input: WorkflowInputSchemaItem): string {
  if (input.default == null) return "";
  if (typeof input.default === "string") return input.default;
  if (typeof input.default === "number" || typeof input.default === "boolean") {
    return String(input.default);
  }
  return JSON.stringify(input.default, null, 2);
}

export function buildInitialValues(inputs: WorkflowInputSchemaItem[]) {
  return Object.fromEntries(
    inputs.map((input) => [input.name, defaultValue(input)])
  );
}

/** Native accept filter for a media-typed input ("file" accepts anything). */
export function fileAccept(type: string | undefined): string | undefined {
  if (type === "image") return "image/*";
  if (type === "audio") return "audio/*";
  return undefined;
}

/** Human-readable file size (B / KB / MB). */
export function humanFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  const kb = bytes / 1024;
  if (kb < 1024) return `${kb.toFixed(1)} KB`;
  return `${(kb / 1024).toFixed(1)} MB`;
}

/** Truncate to `max` characters with a trailing ellipsis. */
function truncateText(text: string, max: number): string {
  return text.length > max ? `${text.slice(0, max)}…` : text;
}

/** Order probe models: running DESC, available DESC, tier ASC, id ASC. */
export function compareProbedModels(a: ProbedModel, b: ProbedModel): number {
  const runningDelta = Number(b.running ?? false) - Number(a.running ?? false);
  if (runningDelta !== 0) return runningDelta;
  const availableDelta = Number(b.available) - Number(a.available);
  if (availableDelta !== 0) return availableDelta;
  if (a.tier !== b.tier) return a.tier - b.tier;
  return a.id.localeCompare(b.id);
}

/** Option label with liveness / credential suffixes. */
export function probedModelLabel(model: ProbedModel): string {
  let label = model.id;
  if (model.running) label += " · live";
  if (!model.available) label += " · no keys";
  return label;
}

/** Parse a `packId@version` string into a ModelPackRef, or null. */
export function parseModelPackRef(modelPackKey: string): ModelPackRef | null {
  if (!modelPackKey) return null;
  const separator = modelPackKey.lastIndexOf("@");
  if (separator < 1) return null;
  const version = Number.parseInt(modelPackKey.slice(separator + 1), 10);
  return Number.isInteger(version)
    ? { id: modelPackKey.slice(0, separator), version }
    : null;
}

/** Parse comma-separated non-negative sample indexes, defaulting to [0]. */
export function parseSelectedSamples(sampleText: string): number[] {
  const parsed = sampleText
    .split(",")
    .map((value) => Number.parseInt(value.trim(), 10))
    .filter((value) => Number.isInteger(value) && value >= 0);
  return parsed.length > 0 ? parsed : [0];
}

/** One preview line for a selected sample index against the fetched page. */
export function samplePreviewLine(
  index: number,
  samples: DatasetSampleSummary[]
): string {
  const sample = samples.find((s) => s.sample_index === index);
  if (!sample) return `#${index} · (beyond first ${SAMPLE_PREVIEW_LIMIT})`;
  const label = sample.task_id ?? sample.sample_id ?? sample.title;
  // The API type promises a string, but nothing validates the JSON at
  // runtime — a skewed backend must degrade to an empty preview, not throw.
  return `${index} · ${label} · ${truncateText(
    sample.summary ?? "",
    SAMPLE_PREVIEW_SUMMARY_CHARS
  )}`;
}
