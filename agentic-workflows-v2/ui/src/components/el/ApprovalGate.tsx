import { useEffect, useRef, type ComponentProps, type ReactNode } from "react";
import { Gavel, TriangleAlert } from "lucide-react";

import { cn } from "@/lib/utils";
import InlineError from "../states/InlineError";
import { ScrollableRegion } from "../ui/scrollable-region";

import { Button } from "./Button";
import { EL_STATUS } from "./status";

export interface ApprovalFile {
  /** A repo-relative path, verbatim. */
  readonly path: string;
  /** Lines added. `null` or missing is unknown and prints "—", never +0. */
  readonly added?: number | null;
  /** Lines removed. `null` or missing is unknown and prints "—", never −0. */
  readonly removed?: number | null;
}

/**
 * - waiting: the run is held here.
 * - approving: an approval decision is in flight; both buttons are disabled.
 * - denying: a denial decision is in flight; both buttons are disabled.
 * - denied: collapsed to a status line.
 * - timed_out: nobody answered; collapsed to a status line. The gate fails closed.
 */
export type ApprovalGateState =
  | "waiting"
  | "approving"
  | "denying"
  | "denied"
  | "timed_out";

const ABSENT = "—";
const DEFAULT_DETAIL =
  "Arguments masked for secrets. The run waits here until you decide.";

function plural(count: number, noun: string): string {
  return `${count} ${noun}${count === 1 ? "" : "s"}`;
}

function signed(sign: "+" | "−", count: number | null | undefined): string {
  return count == null ? ABSENT : `${sign}${count}`;
}

function formatExpiry(expiresAt: string | null | undefined): string | null {
  if (!expiresAt) return null;
  const targetMs = Date.parse(expiresAt);
  if (Number.isNaN(targetMs)) return null;
  const diffSec = Math.max(0, Math.round((targetMs - Date.now()) / 1000));
  if (diffSec < 60) return `Expires in ${diffSec}s`;
  const diffMin = Math.ceil(diffSec / 60);
  if (diffMin < 60) return `Expires in ${diffMin}m`;
  const hours = Math.floor(diffMin / 60);
  const mins = diffMin % 60;
  return mins > 0 ? `Expires in ${hours}h ${mins}m` : `Expires in ${hours}h`;
}

function formatArgValue(value: unknown): string {
  if (typeof value === "string") return value;
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}

export interface ApprovalGateProps
  extends Omit<ComponentProps<"section">, "children" | "aria-label" | "ref"> {
  /** `tool_name` of the pending `approval_required` event. */
  toolName: string;
  /**
   * What the tool will touch. The wire event omits tool arguments on purpose,
   * so this is usually absent: the gate then prints "—" and does not claim a
   * file count.
   */
  files?: readonly ApprovalFile[] | null;
  /** Masked tool arguments fetched from GET /api/runs/{run_id}/approvals. */
  maskedArguments?: Record<string, unknown> | null;
  /** True when the server had to truncate one or more argument values. */
  argumentsTruncated?: boolean;
  /** Specific argument keys that were truncated on the server. */
  truncatedKeys?: readonly string[];
  /** Total pending approvals for this run; renders a "1 of N pending" badge when > 1. */
  pendingCount?: number;
  /** ISO-8601 UTC deadline when the approval times out. */
  expiresAt?: string | null;
  /** Step name that requested this tool call, if known. */
  stepName?: string | null;
  state?: ApprovalGateState;
  /** "Approve tool call" or "Review and approve". */
  onApprove: () => void;
  onDeny: () => void;
  /** Error from the most recent failed decision submission, if any. */
  error?: unknown;
  /** Optional contextual message displayed ahead of the error summary. */
  errorMessage?: string;
  /** Retry callback for the failed decision submission. */
  onRetry?: () => void;
  /** Rename the approve button when the page has already shown the diff. */
  approveLabel?: string;
  /** The one plain sentence about what happens next. */
  detail?: ReactNode;
  /** Move focus to the gate when it appears. On by default. */
  autoFocus?: boolean;
  /** The heading level; `h3` by default, `h2` when no section heading precedes it. */
  as?: "h2" | "h3" | "h4";
}

/**
 * How a run asks before a high-impact tool runs. Fails closed: with no answer
 * the tool is denied. Both buttons are outlined; the gate never takes the
 * page's one primary button.
 */
export function ApprovalGate({
  toolName,
  files,
  maskedArguments,
  argumentsTruncated = false,
  truncatedKeys,
  pendingCount = 1,
  expiresAt,
  stepName,
  state = "waiting",
  onApprove,
  onDeny,
  error,
  errorMessage,
  onRetry,
  approveLabel = "Approve tool call",
  detail = DEFAULT_DETAIL,
  autoFocus = true,
  as: Heading = "h3",
  className,
  ...rest
}: Readonly<ApprovalGateProps>) {
  const ref = useRef<HTMLElement>(null);
  useEffect(() => {
    if (autoFocus) ref.current?.focus();
  }, [autoFocus]);

  const fileList = files && files.length > 0 ? files : null;
  const argEntries =
    maskedArguments && Object.keys(maskedArguments).length > 0
      ? Object.entries(maskedArguments)
      : null;
  const resolved = state === "denied" || state === "timed_out";
  const submitting = state === "approving" || state === "denying";
  const headline = fileList
    ? `wants to change ${plural(fileList.length, "file")}`
    : "is waiting for approval";

  const expiryText = formatExpiry(expiresAt);
  const badgeParts: string[] = [];
  if (pendingCount > 1) {
    badgeParts.push(`1 of ${pendingCount} pending`);
  }
  if (expiryText) {
    badgeParts.push(expiryText);
  }
  const badgeText = badgeParts.join(" · ");

  return (
    <section
      ref={ref}
      role="region"
      aria-label="Approval required"
      tabIndex={-1}
      data-testid="approval-gate"
      data-state={state}
      className={cn(
        "rounded-lg border px-5 py-4",
        resolved
          ? "border-el-divider bg-el-surface"
          : "border-el-warning bg-el-warning-soft",
        className,
      )}
      {...rest}
    >
      <p role="status" aria-live="polite" className="sr-only">
        {state === "waiting" ? `Approval required: ${toolName} ${headline}` : null}
        {state === "approving" ? `Approving ${toolName}` : null}
        {state === "denying" ? `Denying ${toolName}` : null}
        {state === "denied" ? `Denied. ${toolName} did not run.` : null}
        {state === "timed_out" ? `Timed out. ${toolName} did not run.` : null}
      </p>
      {resolved ? (
        <ResolvedLine toolName={toolName} state={state} />
      ) : (
        <div className="flex flex-col gap-3">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="flex min-w-0 items-center gap-2.5">
              <span
                aria-hidden="true"
                className="inline-flex size-7 flex-none items-center justify-center rounded-md border border-el-warning/35 bg-el-surface text-el-warning"
              >
                <Gavel className="size-3.5" />
              </span>
              <Heading className="m-0 font-display text-[17px] leading-[24px] font-semibold text-el-ink [&_code]:font-mono [&_code]:text-[0.95em]">
                <code>{toolName}</code> {headline}
              </Heading>
            </div>
            {(badgeText || stepName) && (
              <div className="flex flex-wrap items-center gap-2">
                {stepName && (
                  <span className="inline-flex items-center rounded-md border border-el-divider bg-el-surface px-2 py-0.5 font-mono text-micro text-el-secondary">
                    {stepName}
                  </span>
                )}
                {badgeText && (
                  <span
                    data-testid="approval-badge"
                    title={expiresAt ?? undefined}
                    className="inline-flex items-center rounded-full border border-el-divider bg-el-surface px-2.5 py-0.5 text-micro font-medium tabular-nums text-el-secondary"
                  >
                    {badgeText}
                  </span>
                )}
              </div>
            )}
          </div>

          {fileList ? (
            <FileList files={fileList} />
          ) : argEntries ? (
            <ArgumentsList entries={argEntries} />
          ) : (
            <FileList files={null} />
          )}

          {argumentsTruncated && (
            <div
              role="note"
              data-testid="approval-truncation-warning"
              className="flex items-start gap-2 rounded-md border border-el-warning/50 bg-el-surface px-3 py-2 text-xs text-el-warning"
            >
              <TriangleAlert aria-hidden="true" className="mt-0.5 size-3.5 flex-none" />
              <span>
                The full argument value is not shown (truncated
                {truncatedKeys && truncatedKeys.length > 0
                  ? `: ${truncatedKeys.join(", ")}`
                  : ""}
                ). Review carefully before approving.
              </span>
            </div>
          )}

          {error != null && (
            <InlineError
              data-testid="approval-error"
              message={errorMessage ?? "Couldn't submit decision."}
              error={error}
              onRetry={onRetry}
            />
          )}

          <div className="flex flex-wrap items-center justify-between gap-3">
            <p className="m-0 text-xs leading-[18px] text-el-secondary">{detail}</p>
            <div className="flex items-center gap-2">
              <Button
                variant="secondary"
                data-testid="approval-deny-btn"
                onClick={onDeny}
                disabled={submitting}
                className="text-el-danger hover:border-el-danger/50"
              >
                {state === "denying" ? "Denying…" : "Deny"}
              </Button>
              <Button
                variant="secondary"
                data-testid="approval-approve-btn"
                onClick={onApprove}
                disabled={submitting}
                className="border-el-info text-el-info hover:bg-el-info-soft"
              >
                {state === "approving" ? "Approving…" : approveLabel}
              </Button>
            </div>
          </div>
        </div>
      )}
    </section>
  );
}

function ArgumentsList({
  entries,
}: Readonly<{ entries: readonly [string, unknown][] }>) {
  return (
    <dl
      data-testid="approval-arguments"
      className="m-0 divide-y divide-el-divider rounded-md border border-el-divider bg-el-surface font-mono text-xs"
    >
      {entries.map(([key, value]) => (
        <div
          key={key}
          className="grid grid-cols-[minmax(88px,max-content)_minmax(0,1fr)] gap-x-4 px-3.5 py-2"
        >
          <dt className="font-medium text-el-muted">{key}</dt>
          <ScrollableRegion
            as="dd"
            aria-label={`${key} argument value`}
            className="m-0 max-h-36 overflow-auto whitespace-pre-wrap break-all text-el-ink"
          >
            {formatArgValue(value)}
          </ScrollableRegion>
        </div>
      ))}
    </dl>
  );
}

function FileList({ files }: Readonly<{ files: readonly ApprovalFile[] | null }>) {
  if (!files) {
    return (
      <p className="m-0 text-[13px] leading-5 text-el-muted">
        Files affected: <span className="text-el-ink">{ABSENT}</span>
        <span className="sr-only">, not reported</span>
      </p>
    );
  }
  return (
    <ul className="m-0 divide-y divide-el-divider rounded-md border border-el-divider bg-el-surface list-none p-0 text-[13px] leading-5">
      {files.map((file) => (
        <li
          key={file.path}
          className="flex items-center justify-between gap-4 px-3.5 py-2"
        >
          <span className="font-mono break-all text-el-ink">{file.path}</span>
          <span className="flex shrink-0 items-center gap-3 font-mono tabular-nums">
            <span className="text-el-success">
              {signed("+", file.added)}
              <span className="sr-only"> lines added</span>
            </span>
            <span className="text-el-danger">
              {signed("−", file.removed)}
              <span className="sr-only"> lines removed</span>
            </span>
          </span>
        </li>
      ))}
    </ul>
  );
}

function ResolvedLine({
  toolName,
  state,
}: Readonly<{ toolName: string; state: ApprovalGateState }>) {
  const denied = state === "denied";
  return (
    <p className="m-0 flex flex-wrap items-baseline gap-x-2 text-sm leading-[22px] text-el-secondary [&_code]:font-mono [&_code]:text-[0.9em]">
      <span className={cn("font-medium", denied ? "text-el-danger" : "text-el-warning")}>
        <span aria-hidden="true">
          {denied ? EL_STATUS.failed.glyph : EL_STATUS.warn.glyph}
        </span>{" "}
        {denied ? "Denied" : "Timed out"}
      </span>
      <span>
        <code>{toolName}</code> did not run.
      </span>
    </p>
  );
}
