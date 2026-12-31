import { AlertTriangle } from "lucide-react";
import { Button } from "../../components/ui/button";
import type { BulkRunActionResponse } from "../../api/types";

export interface BulkActionBannerState {
  action: "cancel" | "delete";
  result: BulkRunActionResponse;
}

interface BulkResultBannerProps {
  banner: BulkActionBannerState;
  loadedFailedCount: number;
  onSelectFailed: () => void;
  onDismiss: () => void;
}

const FALLBACK_REASON = "No reason provided";

function formatReason(reason: string | null | undefined): string {
  const trimmed = reason?.trim();
  return trimmed ? trimmed : FALLBACK_REASON;
}

function buildSummaryText(
  action: "cancel" | "delete",
  result: BulkRunActionResponse,
): string {
  const prefix =
    action === "cancel" ? "Bulk cancel completed" : "Bulk delete completed";
  const verb = action === "cancel" ? "cancelled" : "deleted";
  const parts: string[] = [];
  if (result.succeeded_count > 0) {
    parts.push(`${result.succeeded_count} ${verb}`);
  }
  if (result.skipped_count > 0) {
    parts.push(`${result.skipped_count} skipped`);
  }
  if (result.failed_count > 0) {
    parts.push(`${result.failed_count} failed`);
  }
  return parts.length > 0
    ? `${prefix}: ${parts.join(", ")}`
    : `${prefix}: no runs affected`;
}

export default function BulkResultBanner({
  banner,
  loadedFailedCount,
  onSelectFailed,
  onDismiss,
}: Readonly<BulkResultBannerProps>) {
  const { action, result } = banner;
  const failedItems = result.failed ?? [];
  const skippedItems = result.skipped ?? [];
  const hasFailures = failedItems.length > 0 || result.failed_count > 0;
  const summaryText = buildSummaryText(action, result);

  const containerTone = hasFailures
    ? "border-el-danger/40 bg-el-danger-soft"
    : "border-el-warning-control-border/40 bg-el-warning-soft";
  const iconTone = hasFailures ? "text-el-danger" : "text-el-warning";
  const dividerTone = hasFailures
    ? "border-el-danger/25"
    : "border-el-warning-control-border/25";

  return (
    <div
      role="region"
      aria-label="Bulk action results"
      aria-live="polite"
      data-testid="bulk-result-banner"
      className="border-t border-el-divider bg-el-canvas px-4 py-2"
    >
      <div
        className={`mx-auto max-w-5xl rounded-lg border px-3.5 py-2.5 ${containerTone}`}
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-2">
            <AlertTriangle
              aria-hidden="true"
              className={`size-4 shrink-0 ${iconTone}`}
            />
            <span className="text-xs font-semibold text-el-ink">
              {summaryText}
            </span>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            {loadedFailedCount > 0 && (
              <Button
                type="button"
                variant="outline"
                size="xs"
                onClick={onSelectFailed}
                className="border-el-control-border bg-el-surface text-el-ink hover:bg-el-hover"
              >
                Select failed
              </Button>
            )}
            <Button
              type="button"
              variant="ghost"
              size="xs"
              onClick={onDismiss}
              className="text-el-secondary hover:bg-el-surface/60 hover:text-el-ink"
            >
              Dismiss
            </Button>
          </div>
        </div>

        {(failedItems.length > 0 || skippedItems.length > 0) && (
          <ul
            aria-label="Skipped and failed runs"
            className={`mt-2 max-h-36 space-y-1 overflow-y-auto border-t pt-2 font-mono text-xs ${dividerTone}`}
          >
            {failedItems.map((item) => (
              <li
                key={`failed-${item.id}`}
                className="break-words text-el-danger"
              >
                {item.id} - Failed: {formatReason(item.reason)}
              </li>
            ))}
            {skippedItems.map((item) => (
              <li
                key={`skipped-${item.id}`}
                className="break-words text-el-warning"
              >
                {item.id} - Skipped: {formatReason(item.reason)}
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
