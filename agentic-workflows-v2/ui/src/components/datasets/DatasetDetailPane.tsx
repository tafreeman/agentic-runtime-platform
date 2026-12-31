import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { Check, Copy } from "lucide-react";
import { useDatasetSampleDetail } from "../../hooks/useDatasets";
import { useWorkflows } from "../../hooks/useWorkflows";
import StatusBadge from "../common/StatusBadge";
import JsonViewer from "../common/JsonViewer";
import { LiveStatus } from "../el/LiveStatus";
import InlineError from "../states/InlineError";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "../ui/collapsible";
import { ScrollableRegion } from "../ui/scrollable-region";

const STRING_PREVIEW_LIMIT = 200;
const COPY_FEEDBACK_MS = 1200;

interface DatasetDetailPaneProps {
  datasetSource: string;
  datasetId: string;
  sampleIndex: number;
}

interface RunWithSampleProps {
  datasetSource: string;
  datasetId: string;
  sampleIndex: number;
}

/** Workflow picker + deep link that prefills a run with this sample. */
function RunWithSample({
  datasetSource,
  datasetId,
  sampleIndex,
}: Readonly<RunWithSampleProps>) {
  const [workflow, setWorkflow] = useState("");
  const { data: workflows, isLoading } = useWorkflows();
  const effectiveWorkflow = workflow || workflows?.[0] || "";
  const runHref = `/workflows/${encodeURIComponent(effectiveWorkflow)}?eval_source=${datasetSource}&eval_dataset=${encodeURIComponent(datasetId)}&samples=${sampleIndex}`;

  return (
    <div data-testid="run-with-sample">
      <div className="mb-1.5 text-xs font-medium text-el-muted">
        run with this sample
      </div>
      <div className="flex items-center gap-2">
        <select
          aria-label="Workflow to run"
          data-testid="run-with-sample-workflow"
          value={effectiveWorkflow}
          onChange={(event) => setWorkflow(event.target.value)}
          className="focus-ring min-w-0 flex-1 rounded-md border border-el-control-border bg-el-canvas px-2 py-1.5 text-sm text-el-ink"
          disabled={isLoading || !workflows?.length}
        >
          {!workflows?.length ? (
            <option value="">
              {isLoading ? "loading workflows…" : "no workflows"}
            </option>
          ) : (
            workflows.map((wf) => (
              <option key={wf} value={wf}>
                {wf}
              </option>
            ))
          )}
        </select>
        {effectiveWorkflow ? (
          <Link
            to={runHref}
            aria-label="Configure run with this sample"
            data-testid="run-with-sample-link"
            className="focus-ring inline-flex min-h-9 flex-none items-center rounded-md px-1 text-xs font-semibold text-el-ink underline underline-offset-2 hover:text-el-accent-strong"
          >
            configure run →
          </Link>
        ) : null}
      </div>
    </div>
  );
}

function CopyFieldButton({
  fieldKey,
  value,
}: Readonly<{ fieldKey: string; value: string }>) {
  const [copied, setCopied] = useState(false);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      if (timerRef.current !== null) {
        clearTimeout(timerRef.current);
      }
    };
  }, []);

  const handleCopy = async () => {
    try {
      // Undefined on plain http, and the write itself can be refused. Either
      // way nothing was copied, so the button must not say that it was.
      await navigator.clipboard.writeText(value);
    } catch {
      return;
    }
    if (!mountedRef.current) return;
    setCopied(true);
    if (timerRef.current !== null) {
      clearTimeout(timerRef.current);
    }
    timerRef.current = setTimeout(() => {
      setCopied(false);
      timerRef.current = null;
    }, COPY_FEEDBACK_MS);
  };

  return (
    <>
      <button
        type="button"
        onClick={() => void handleCopy()}
        aria-label={copied ? `Copied ${fieldKey}` : `Copy ${fieldKey}`}
        className="focus-ring inline-flex min-h-6 flex-none items-center gap-1 rounded-sm px-1 text-xs font-normal text-el-muted transition-colors hover:text-el-ink"
      >
        {copied ? (
          <Check size={12} aria-hidden="true" className="flex-none text-el-success" />
        ) : (
          <Copy size={12} aria-hidden="true" className="flex-none text-el-muted" />
        )}
        <span>{copied ? "Copied" : "Copy"}</span>
      </button>
      <LiveStatus as="span" tone="status" srOnly>
        {copied ? `Copied ${fieldKey}` : ""}
      </LiveStatus>
    </>
  );
}

function StringFieldValue({
  fieldKey,
  value,
}: Readonly<{ fieldKey: string; value: string }>) {
  const [expanded, setExpanded] = useState(false);

  if (value.length <= STRING_PREVIEW_LIMIT) {
    return (
      // pre-wrap + break-words: diffs and multi-line prompts keep their line
      // breaks and long tokens wrap instead of widening the pane.
      <span className="whitespace-pre-wrap break-words">{value}</span>
    );
  }

  const remainingChars = value.length - STRING_PREVIEW_LIMIT;

  return (
    <div>
      {expanded ? (
        <ScrollableRegion
          aria-label={`${fieldKey} value`}
          className="max-h-96 overflow-y-auto whitespace-pre-wrap break-words rounded-md border border-el-divider-soft bg-el-subtle p-2.5"
        >
          {value}
        </ScrollableRegion>
      ) : (
        <div className="whitespace-pre-wrap break-words rounded-md border border-el-divider-soft bg-el-subtle p-2.5">
          {`${value.slice(0, STRING_PREVIEW_LIMIT)}…`}
        </div>
      )}
      <div className="mt-1.5">
        <button
          type="button"
          aria-expanded={expanded}
          onClick={() => setExpanded((prev) => !prev)}
          className="focus-ring inline-flex min-h-6 items-center rounded-sm text-xs text-el-muted underline underline-offset-4 transition-colors hover:text-el-ink"
        >
          {expanded ? "Show less" : `Show more (${remainingChars} more chars)`}
        </button>
      </div>
    </div>
  );
}

function FieldValue({
  fieldKey,
  value,
}: Readonly<{ fieldKey: string; value: unknown }>) {
  if (typeof value === "string") {
    return <StringFieldValue fieldKey={fieldKey} value={value} />;
  }
  if (typeof value === "object" && value !== null) {
    return <JsonViewer data={value} />;
  }
  return <span>{String(value)}</span>;
}

function WorkflowPreviewBadge({ preview }: Readonly<{ preview: Record<string, unknown> }>) {
  const compatible = Boolean(preview.compatible);
  return (
    <div>
      <div className="mb-1.5 text-xs font-medium text-el-muted">
        workflow preview
      </div>
      <StatusBadge status={compatible ? "passed" : "failed"} label={compatible ? "Compatible" : "Incompatible"} />
      {compatible && preview.adapted_inputs != null && (
        <div className="mt-2">
          <JsonViewer data={preview.adapted_inputs} />
        </div>
      )}
    </div>
  );
}

export default function DatasetDetailPane({
  datasetSource,
  datasetId,
  sampleIndex,
}: Readonly<DatasetDetailPaneProps>) {
  const [metaOpen, setMetaOpen] = useState(false);
  const { data, isLoading, error, refetch } = useDatasetSampleDetail(
    datasetSource,
    datasetId,
    sampleIndex
  );

  if (isLoading) {
    return (
      <div className="flex h-full items-center justify-center text-xs text-el-muted">
        Loading sample…
      </div>
    );
  }

  if (error && !data) {
    return (
      <div className="p-3">
        <InlineError
          message="Couldn't load sample."
          error={error}
          onRetry={() => void refetch()}
        />
      </div>
    );
  }

  if (!data) return null;

  return (
    <div className="h-full space-y-6 overflow-y-auto p-4 lg:p-6">
      {/* Header — stat numeric + identity */}
      <div className="flex items-end gap-3 border-b border-el-divider-soft pb-3">
        <span className="font-display text-[34px] leading-none tracking-[-1px] tabular-nums text-el-ink">
          {data.sample_index}
        </span>
        <div className="min-w-0 pb-0.5">
          <div className="text-xs font-medium text-el-muted">
            sample
          </div>
          <div className="truncate font-mono text-micro text-el-ink">
            {data.dataset_id}
            {data.sample_id && (
              <span className="ml-1 text-el-muted">#{data.sample_id}</span>
            )}
          </div>
        </div>
      </div>

      {data.summary && (
        <div className="text-sm text-el-secondary">
          {data.summary}
        </div>
      )}

      {/* Fields */}
      <div className="space-y-4">
        {Object.entries(data.sample).map(([key, value]) => (
          <div key={`${datasetSource}:${datasetId}:${sampleIndex}:${key}`}>
            <div className="mb-1 flex items-center justify-between gap-2 text-xs font-medium text-el-muted">
              <span className="min-w-0 truncate">{key}</span>
              {typeof value === "string" && (
                <CopyFieldButton fieldKey={key} value={value} />
              )}
            </div>
            <div className="font-mono text-xs leading-relaxed text-el-ink">
              <FieldValue fieldKey={key} value={value} />
            </div>
          </div>
        ))}
      </div>

      {/* Run with this sample — deep link into the run config form */}
      <RunWithSample
        datasetSource={datasetSource}
        datasetId={datasetId}
        sampleIndex={sampleIndex}
      />

      {/* Dataset meta (collapsed by default) */}
      <Collapsible open={metaOpen} onOpenChange={setMetaOpen}>
        <CollapsibleTrigger asChild>
          <button
            type="button"
            className="focus-ring inline-flex min-h-9 items-center rounded-md px-1 text-xs text-el-muted transition-colors hover:text-el-ink"
          >
            {metaOpen ? "Hide dataset metadata" : "Show dataset metadata"}
          </button>
        </CollapsibleTrigger>
        <CollapsibleContent className="mt-1.5 rounded-md border border-el-divider-soft bg-el-subtle p-2.5 data-[state=closed]:hidden">
          <JsonViewer data={data.dataset_meta} />
        </CollapsibleContent>
      </Collapsible>

      {/* Workflow preview */}
      {data.workflow_preview != null && (
        <WorkflowPreviewBadge preview={data.workflow_preview} />
      )}
    </div>
  );
}
