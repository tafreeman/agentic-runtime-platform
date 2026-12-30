import { useEffect, useId, useMemo, useState } from "react";
import type { ExecutionEvent } from "../../api/types";
import { ChevronDown, ChevronRight, Search, X } from "lucide-react";
import { LiveStatus } from "../el/LiveStatus";
import { ScrollableRegion } from "../ui/scrollable-region";

export type LogSeverity = "error" | "warning" | "info";
export type SeverityFilter = "all" | LogSeverity;

export interface FormattedEvent {
  severity: LogSeverity;
  message: string;
  color: string;
  step: string | null;
}

interface Props {
  events: ExecutionEvent[];
  selectedStep?: string | null;
  className?: string;
}

export function formatEvent(event: ExecutionEvent): FormattedEvent {
  switch (event.type) {
    case "workflow_start":
      return {
        severity: "info",
        color: "text-el-info",
        message: `Workflow "${event.workflow_name}" started`,
        step: null,
      };
    case "step_start":
      return {
        severity: "info",
        color: "text-el-info",
        message: `Step "${event.step}" started`,
        step: event.step,
      };
    case "step_end":
    case "step_complete":
    case "step_error": {
      const status =
        event.type === "step_error" ? "failed" : event.status ?? "failed";
      const isSuccess = status === "success";
      const duration =
        event.duration_ms < 1000
          ? `${Math.round(event.duration_ms)}ms`
          : `${(event.duration_ms / 1000).toFixed(1)}s`;
      const errorDetail =
        !isSuccess && typeof event.error === "string" ? event.error.trim() : "";
      return {
        severity: isSuccess ? "info" : "error",
        color: isSuccess ? "text-el-success" : "text-el-danger",
        message: `Step "${event.step}" ${status} (${duration})${
          errorDetail ? `: ${errorDetail}` : ""
        }`,
        step: event.step,
      };
    }
    case "workflow_end": {
      const isSuccess = event.status === "success";
      return {
        severity: isSuccess ? "info" : "error",
        color: isSuccess ? "text-el-success" : "text-el-danger",
        message: `Workflow ${event.status}`,
        step: null,
      };
    }
    case "evaluation_start":
      return {
        severity: "warning",
        color: "text-el-warning",
        message: "Evaluation started",
        step: null,
      };
    case "evaluation_complete":
      return {
        severity: event.passed ? "info" : "warning",
        color: event.passed ? "text-el-success" : "text-el-warning",
        message: `Evaluation complete: ${event.weighted_score.toFixed(1)} (${event.grade})`,
        step: null,
      };
    case "error":
      return {
        severity: "error",
        color: "text-el-danger",
        message: `Error: ${event.error}`,
        step: null,
      };
    case "approval_required":
      return {
        severity: "warning",
        color: "text-el-warning",
        message: `Approval required: ${event.tool_name}${
          event.agent_or_step ? ` (${event.agent_or_step})` : ""
        }`,
        step: event.agent_or_step ?? null,
      };
    case "approval_decision":
      return {
        severity: "info",
        color: "text-el-muted",
        message: `Approval ${event.decision}: ${event.tool_name}`,
        step: event.agent_or_step ?? null,
      };
    default:
      // Readable fallback for event types this view doesn't know yet —
      // never a raw JSON dump as the default experience (§18).
      return {
        severity: "info",
        color: "text-el-muted",
        message: `Event: ${event.type ?? "unknown"}`,
        step: null,
      };
  }
}

const SEVERITY_OPTIONS: readonly {
  value: SeverityFilter;
  label: string;
  activeClass: string;
}[] = [
  {
    value: "all",
    label: "All",
    activeClass: "border-el-select bg-el-select-soft text-el-select",
  },
  {
    value: "error",
    label: "Errors",
    activeClass:
      "border-el-danger-control-border bg-el-danger-soft text-el-danger",
  },
  {
    value: "warning",
    label: "Warnings",
    activeClass:
      "border-el-warning-control-border bg-el-warning-soft text-el-warning",
  },
  {
    value: "info",
    label: "Info",
    activeClass: "border-el-info bg-el-info-soft text-el-info",
  },
];

const INACTIVE_CHIP_CLASS =
  "border-el-control-border bg-el-raised text-el-secondary hover:bg-el-hover hover:text-el-ink";

export default function StepLogPanel({
  events,
  selectedStep = null,
  className = "",
}: Readonly<Props>) {
  const [expanded, setExpanded] = useState(true);
  const [query, setQuery] = useState("");
  const [severity, setSeverity] = useState<SeverityFilter>("all");
  const [scopeToStep, setScopeToStep] = useState(false);
  const panelId = useId();

  useEffect(() => {
    if (!selectedStep) {
      setScopeToStep(false);
    }
  }, [selectedStep]);

  // Token deltas are per-chunk stream noise: logging (and announcing) each
  // one would flood the polite live region (§16), so the log lists lifecycle
  // events only.
  const formattedEvents = useMemo(
    () =>
      events
        .filter(
          (e) =>
            e.type !== "keepalive" &&
            e.type !== "connection_established" &&
            e.type !== "token_delta"
        )
        .map((event, index) => ({
          event,
          index,
          formatted: formatEvent(event),
        })),
    [events]
  );

  const severityCounts = useMemo(() => {
    const counts: Record<LogSeverity, number> = {
      error: 0,
      warning: 0,
      info: 0,
    };
    for (const item of formattedEvents) {
      counts[item.formatted.severity] += 1;
    }
    return counts;
  }, [formattedEvents]);

  const effectiveStepScope = scopeToStep && selectedStep ? selectedStep : null;
  const normalizedQuery = query.trim().toLowerCase();
  const hasActiveFilters =
    normalizedQuery.length > 0 ||
    severity !== "all" ||
    effectiveStepScope !== null;

  const filteredEvents = useMemo(() => {
    if (!hasActiveFilters) return formattedEvents;
    return formattedEvents.filter(({ formatted }) => {
      if (severity !== "all" && formatted.severity !== severity) return false;
      if (effectiveStepScope !== null && formatted.step !== effectiveStepScope) {
        return false;
      }
      if (normalizedQuery.length > 0) {
        const matchesMessage = formatted.message
          .toLowerCase()
          .includes(normalizedQuery);
        const matchesStep =
          formatted.step?.toLowerCase().includes(normalizedQuery) ?? false;
        if (!matchesMessage && !matchesStep) return false;
      }
      return true;
    });
  }, [
    effectiveStepScope,
    formattedEvents,
    hasActiveFilters,
    normalizedQuery,
    severity,
  ]);

  const totalCount = formattedEvents.length;
  const countLabel = hasActiveFilters
    ? `${filteredEvents.length} of ${totalCount} event${totalCount === 1 ? "" : "s"}`
    : `${totalCount} event${totalCount === 1 ? "" : "s"}`;

  function handleClearFilters() {
    setQuery("");
    setSeverity("all");
    setScopeToStep(false);
  }

  return (
    <div className={`flex min-h-0 flex-1 flex-col ${className}`}>
      <div className="mb-[10px] flex items-center justify-between gap-2">
        <button
          type="button"
          aria-expanded={expanded}
          aria-controls={expanded ? panelId : undefined}
          className="focus-ring relative flex items-center gap-1.5 rounded-sm font-sans text-xs font-semibold text-el-ink transition-colors after:absolute after:-inset-x-1 after:-inset-y-3 hover:text-el-secondary"
          onClick={() => setExpanded(!expanded)}
        >
          {expanded ? (
            <ChevronDown aria-hidden="true" className="h-3 w-3" />
          ) : (
            <ChevronRight aria-hidden="true" className="h-3 w-3" />
          )}
          Event log
        </button>
        {/* A count, not a liveness claim: the run's own status marker says
            whether it is still streaming. */}
        <span className="text-micro tabular-nums text-el-muted">
          {countLabel}
        </span>
      </div>

      <LiveStatus as="span" tone="status" atomic srOnly>
        {hasActiveFilters ? countLabel : ""}
      </LiveStatus>

      {expanded && (
        <>
          <div className="mb-2 space-y-2 border-b border-el-divider-soft pb-2">
            <div className="flex items-center gap-1.5 rounded-md border border-el-control-border bg-el-raised px-2 py-1 focus-within:ring-2 focus-within:ring-el-focus focus-within:ring-offset-1 focus-within:ring-offset-el-surface">
              <Search
                aria-hidden="true"
                className="size-3.5 flex-none text-el-muted"
              />
              <input
                type="text"
                aria-label="Filter events"
                placeholder="Filter events…"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                className="min-h-0 flex-1 bg-transparent text-xs text-el-ink outline-none placeholder:text-el-muted"
              />
              {query.length > 0 && (
                <button
                  type="button"
                  aria-label="Clear search"
                  onClick={() => setQuery("")}
                  className="focus-ring inline-flex size-4 flex-none items-center justify-center rounded-sm text-el-muted transition-colors hover:text-el-ink"
                >
                  <X aria-hidden="true" className="size-3" />
                </button>
              )}
            </div>

            <div className="flex flex-wrap items-center justify-between gap-1.5">
              <div
                role="group"
                aria-label="Filter by severity"
                className="flex flex-wrap items-center gap-1"
              >
                {SEVERITY_OPTIONS.map((opt) => {
                  const active = severity === opt.value;
                  const count =
                    opt.value === "all" ? null : severityCounts[opt.value];
                  return (
                    <button
                      key={opt.value}
                      type="button"
                      aria-pressed={active}
                      onClick={() => setSeverity(opt.value)}
                      className={`focus-ring rounded border px-2 py-0.5 text-micro font-medium tabular-nums transition-colors ${
                        active ? opt.activeClass : INACTIVE_CHIP_CLASS
                      }`}
                    >
                      {count === null ? opt.label : `${opt.label} ${count}`}
                    </button>
                  );
                })}
              </div>

              {selectedStep && (
                <button
                  type="button"
                  aria-pressed={Boolean(effectiveStepScope)}
                  onClick={() => setScopeToStep((prev) => !prev)}
                  className={`focus-ring inline-flex max-w-[160px] items-center gap-1 rounded border px-2 py-0.5 font-mono text-micro font-medium transition-colors ${
                    effectiveStepScope
                      ? "border-el-select bg-el-select-soft text-el-select"
                      : INACTIVE_CHIP_CLASS
                  }`}
                >
                  <span className="truncate">Step: {selectedStep}</span>
                  {effectiveStepScope && (
                    <X aria-hidden="true" className="size-3 flex-none" />
                  )}
                </button>
              )}
            </div>
          </div>

          <ScrollableRegion
            id={panelId}
            role="log"
            className="flex-1 overflow-y-auto font-mono text-micro"
            aria-live="polite"
            aria-relevant="additions"
            aria-label="Event log"
          >
            {totalCount === 0 ? (
              <div className="px-2 py-4 text-center text-el-muted">
                Waiting for events...
              </div>
            ) : filteredEvents.length === 0 ? (
              <div className="flex flex-col items-center gap-2 px-2 py-5 text-center font-sans text-xs text-el-muted">
                <span>No matching events</span>
                <button
                  type="button"
                  onClick={handleClearFilters}
                  className="focus-ring rounded-md border border-el-control-border bg-el-raised px-2.5 py-1 text-micro font-medium text-el-ink transition-colors hover:bg-el-hover"
                >
                  Clear filters
                </button>
              </div>
            ) : (
              filteredEvents.map(({ event, index, formatted }) => (
                <EventLine
                  key={`${event.type ?? "event"}-${"timestamp" in event && event.timestamp ? event.timestamp : index}-${index}`}
                  event={event}
                  formatted={formatted}
                />
              ))
            )}
          </ScrollableRegion>
        </>
      )}
    </div>
  );
}

function EventLine({
  event,
  formatted,
}: Readonly<{ event: ExecutionEvent; formatted: FormattedEvent }>) {
  const timestamp =
    "timestamp" in event && event.timestamp
      ? new Date(event.timestamp).toLocaleTimeString()
      : "";

  return (
    <div className="flex items-start gap-[9px] border-b border-el-divider-soft py-[4px] leading-[1.4] last:border-b-0">
      {timestamp && (
        <span className="flex-none tabular-nums text-el-muted">{timestamp}</span>
      )}
      <span className={formatted.color}>{formatted.message}</span>
    </div>
  );
}
