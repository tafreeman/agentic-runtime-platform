import { useId, type RefObject } from "react";
import { ArrowLeftRight } from "lucide-react";
import { Button } from "../../components/ui/button";
import type { RunSummary } from "../../api/types";

interface BulkActionToolbarProps {
  selectedRuns: readonly RunSummary[];
  activeSelectedCount: number;
  deletableSelectedCount: number;
  selectionBreakdown: string;
  apiDown: boolean;
  isBulkMutating: boolean;
  isCancelling: boolean;
  isDeleting: boolean;
  compareButtonRef: RefObject<HTMLButtonElement | null>;
  onClear: () => void;
  onSwap: () => void;
  onCompare: () => void;
  onRequestBulkCancel: () => void;
  onRequestBulkDelete: () => void;
}

interface DisabledTooltipWrapperProps {
  reason: string | undefined;
  tooltipId: string;
  align?: "center" | "right";
  children: React.ReactNode;
}

function DisabledTooltipWrapper({
  reason,
  tooltipId,
  align = "center",
  children,
}: Readonly<DisabledTooltipWrapperProps>) {
  const positionClass =
    align === "right"
      ? "right-0"
      : "left-1/2 -translate-x-1/2";
  const arrowClass =
    align === "right"
      ? "right-6"
      : "left-1/2 -translate-x-1/2";

  return (
    <span
      className={
        reason ? "group relative inline-flex cursor-not-allowed" : "relative inline-flex"
      }
      title={reason}
    >
      {children}
      {reason && (
        <span
          id={tooltipId}
          role="tooltip"
          className={`pointer-events-none absolute bottom-full z-20 mb-2 whitespace-nowrap rounded-md bg-el-action px-2.5 py-1 text-xs font-medium text-el-action-ink opacity-0 shadow-sm transition-opacity duration-150 group-hover:opacity-100 group-focus-within:opacity-100 ${positionClass}`}
        >
          {reason}
          <span
            aria-hidden="true"
            className={`absolute -bottom-1 size-2 rotate-45 bg-el-action ${arrowClass}`}
          />
        </span>
      )}
    </span>
  );
}

export default function BulkActionToolbar({
  selectedRuns,
  activeSelectedCount,
  deletableSelectedCount,
  selectionBreakdown,
  apiDown,
  isBulkMutating,
  isCancelling,
  isDeleting,
  compareButtonRef,
  onClear,
  onSwap,
  onCompare,
  onRequestBulkCancel,
  onRequestBulkDelete,
}: Readonly<BulkActionToolbarProps>) {
  const compareHintId = useId();
  const cancelHintId = useId();
  const deleteHintId = useId();

  const compareDisabled = selectedRuns.length !== 2 || isBulkMutating;
  const compareDisabledReason = isBulkMutating
    ? "Wait for the current bulk action to finish"
    : selectedRuns.length < 2
      ? "Select 2 runs to compare"
      : selectedRuns.length > 2
        ? "Select exactly 2 runs to compare"
        : undefined;

  const cancelDisabled = activeSelectedCount === 0 || apiDown || isBulkMutating;
  const cancelDisabledReason = isBulkMutating
    ? "Wait for the current bulk action to finish"
    : apiDown
      ? "Bulk cancel is unavailable while the API is unreachable"
      : activeSelectedCount === 0
        ? "Select at least 1 active run to cancel"
        : undefined;

  const deleteDisabled =
    deletableSelectedCount === 0 || apiDown || isBulkMutating;
  const deleteDisabledReason = isBulkMutating
    ? "Wait for the current bulk action to finish"
    : apiDown
      ? "Bulk delete is unavailable while the API is unreachable"
      : deletableSelectedCount === 0
        ? "Cancel active runs before deleting"
        : undefined;

  return (
    <div
      role="region"
      aria-label="Selected runs actions"
      data-testid="runs-compare-bar"
      className="flex flex-wrap items-center justify-between gap-2 border-t border-el-divider bg-el-surface px-4 py-2.5"
    >
      <div className="min-w-0 text-xs text-el-ink">
        <span className="font-mono font-medium tabular-nums">
          {selectedRuns.length === 1
            ? "1 run selected"
            : `${selectedRuns.length} runs selected`}
        </span>
        {selectedRuns.length === 2 ? (
          <span className="ml-2 truncate font-mono text-micro text-el-muted">
            A: {selectedRuns[0]!.run_id ?? selectedRuns[0]!.filename}
            {" · "}B: {selectedRuns[1]!.run_id ?? selectedRuns[1]!.filename}
            {selectionBreakdown ? ` · ${selectionBreakdown}` : ""}
          </span>
        ) : selectionBreakdown ? (
          <span className="ml-2 truncate font-mono text-micro text-el-muted">
            · {selectionBreakdown}
          </span>
        ) : null}
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={isBulkMutating}
          onClick={onClear}
          className="h-8"
        >
          Clear
        </Button>

        {selectedRuns.length === 2 && (
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={isBulkMutating}
            onClick={onSwap}
            className="h-8"
          >
            <ArrowLeftRight aria-hidden="true" className="size-3.5" />
            <span>Swap A/B</span>
          </Button>
        )}

        <DisabledTooltipWrapper
          reason={compareDisabledReason}
          tooltipId={compareHintId}
        >
          <Button
            ref={compareButtonRef}
            type="button"
            variant={selectedRuns.length === 2 ? "default" : "outline"}
            size="sm"
            disabled={compareDisabled}
            title={compareDisabledReason}
            aria-describedby={compareDisabledReason ? compareHintId : undefined}
            onClick={onCompare}
            className="h-8"
          >
            Compare 2 runs
          </Button>
        </DisabledTooltipWrapper>

        <DisabledTooltipWrapper
          reason={cancelDisabledReason}
          tooltipId={cancelHintId}
        >
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={cancelDisabled}
            title={cancelDisabledReason}
            aria-describedby={cancelDisabledReason ? cancelHintId : undefined}
            onClick={onRequestBulkCancel}
            className="h-8 border-el-accent-strong/50 text-el-accent-strong tabular-nums hover:bg-el-accent-soft disabled:border-el-control-border disabled:bg-transparent disabled:text-el-muted"
          >
            {isCancelling
              ? "Cancelling…"
              : activeSelectedCount > 0
                ? `Cancel selected (${activeSelectedCount})`
                : "Cancel selected"}
          </Button>
        </DisabledTooltipWrapper>

        <DisabledTooltipWrapper
          reason={deleteDisabledReason}
          tooltipId={deleteHintId}
          align="right"
        >
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={deleteDisabled}
            title={deleteDisabledReason}
            aria-describedby={deleteDisabledReason ? deleteHintId : undefined}
            onClick={onRequestBulkDelete}
            className="h-8 border-el-danger-control-border bg-el-danger-soft text-el-danger tabular-nums hover:bg-el-danger-soft/80 disabled:border-el-control-border disabled:bg-el-subtle disabled:text-el-muted"
          >
            {isDeleting
              ? "Deleting…"
              : deletableSelectedCount > 0
                ? `Delete selected (${deletableSelectedCount})`
                : "Delete selected"}
          </Button>
        </DisabledTooltipWrapper>
      </div>
    </div>
  );
}
