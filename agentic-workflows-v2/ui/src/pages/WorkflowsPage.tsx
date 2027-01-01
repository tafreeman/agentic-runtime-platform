import { useMemo, useRef, useState, useEffect } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import {
  ChevronRight,
  Copy,
  Download,
  MoreHorizontal,
  Pencil,
  Plus,
  Search,
  Trash2,
} from "lucide-react";
import { toast } from "sonner";
import { exportWorkflow, triggerBlobDownload } from "../api/client";
import { useWorkflows } from "../hooks/useWorkflows";
import { useRuns } from "../hooks/useRuns";
import BTopBar from "../components/layout/BTopBar";
import StatusBadge from "../components/common/StatusBadge";
import InlineError from "../components/states/InlineError";
import NoData from "../components/states/NoData";
import { Button } from "../components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "../components/ui/dropdown-menu";
import CreateWorkflowDialog, {
  type CreateWorkflowDialogCloseReason,
} from "../components/workflows/CreateWorkflowDialog";
import DuplicateWorkflowDialog from "../components/workflows/DuplicateWorkflowDialog";
import DeleteWorkflowDialog from "../components/workflows/DeleteWorkflowDialog";
import { isWorkflowBuilderEnabled } from "../config/featureFlags";
import { describeApiError, formatApiError } from "../lib/apiErrors";
import type { RunSummary } from "../api/types";
import { matchesCharacterShortcut } from "../components/el/keyboardGuards";
import {
  formatAriaKeyShortcuts,
  formatShortcutHint,
  useShortcutMode,
} from "../hooks/useShortcutMode";

function latestRunFor(runs: RunSummary[] | undefined, name: string) {
  if (!runs) return null;
  return runs.find((r) => r.workflow_name === name) ?? null;
}

interface WorkflowsPageProps {
  defaultCreateOpen?: boolean;
}

export default function WorkflowsPage({
  defaultCreateOpen = false,
}: Readonly<WorkflowsPageProps> = {}) {
  const { data: workflows, isLoading, isError, error, refetch } = useWorkflows();
  const { data: runs } = useRuns();
  const workflowBuilderEnabled = isWorkflowBuilderEnabled();
  const location = useLocation();
  const navigate = useNavigate();
  const [createOpen, setCreateOpen] = useState(defaultCreateOpen);
  const [duplicateTarget, setDuplicateTarget] = useState<string | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<string | null>(null);
  const [exportingName, setExportingName] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);
  const newWorkflowButtonRef = useRef<HTMLButtonElement>(null);
  const returnFocusRef = useRef<HTMLElement | null>(null);
  // The "More actions" button last used. Its menu is gone by the time a dialog
  // closes, so the dialog can't find its own way back.
  const rowActionsRef = useRef<HTMLElement | null>(null);
  const [shortcutMode] = useShortcutMode();
  const filterHint = formatShortcutHint("/", shortcutMode);
  const loadFailure = isError ? describeApiError(error) : null;
  // A failed refetch keeps the last good catalog; only an empty-handed
  // failure replaces the list.
  const showLoadError = loadFailure != null && !workflows;

  useEffect(() => {
    if (defaultCreateOpen) {
      returnFocusRef.current = null;
      setCreateOpen(true);
    }
  }, [defaultCreateOpen]);

  useEffect(() => {
    const state = location.state as { focusNewWorkflow?: boolean } | null;
    if (!state?.focusNewWorkflow) return;
    let cancelled = false;
    queueMicrotask(() => {
      if (!cancelled) {
        newWorkflowButtonRef.current?.focus();
      }
    });
    return () => {
      cancelled = true;
    };
  }, [location.key, location.state]);

  const handleCloseCreate = (
    reason: CreateWorkflowDialogCloseReason = "dismiss",
  ) => {
    setCreateOpen(false);
    if (reason !== "created" && location.pathname === "/workflows/new") {
      navigate("/workflows", { state: { focusNewWorkflow: true } });
    }
  };

  const handleExportWorkflow = async (name: string) => {
    setExportingName(name);
    try {
      const { blob, filename } = await exportWorkflow(name);
      triggerBlobDownload(blob, filename);
      toast.success(`Exported ${filename}`);
    } catch (err) {
      toast.error(`Failed to export ${name}: ${formatApiError(err)}`);
    } finally {
      setExportingName((prev) => (prev === name ? null : prev));
    }
  };

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (matchesCharacterShortcut(e, "/")) {
        e.preventDefault();
        inputRef.current?.focus();
      }
    }
    globalThis.addEventListener("keydown", onKey);
    return () => globalThis.removeEventListener("keydown", onKey);
  }, []);

  const filtered = useMemo(() => {
    const q = query.toLowerCase().trim();
    if (!q) return workflows ?? [];
    return (workflows ?? []).filter((name) =>
      name.toLowerCase().includes(q),
    );
  }, [workflows, query]);

  // Unknown (not zero) until the catalog has loaded.
  const definitionCount = workflows?.length;

  return (
    <div className="flex h-full flex-col">
      <BTopBar path="workflows" />

      <div className="h-full overflow-y-auto">
        <div className="mx-auto max-w-3xl space-y-5 p-6">
          {/* Header — editorial serif title + one plain scope line (the count
              lives here once; no second hero numeral). */}
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div>
              <h1 className="font-display text-[30px] font-semibold leading-none tracking-[-0.8px] text-el-ink">
                Workflows
              </h1>
              <p className="mt-2 text-xs text-el-muted">
                <span className="tabular-nums">{definitionCount ?? <NoData />}</span>{" "}
                {definitionCount === 1 ? "definition" : "definitions"} · open one to preview its graph and run it
                {filterHint && (
                  <>
                    {" "}· filter with{" "}
                    <kbd className="rounded-sm border border-el-divider px-1 font-mono text-micro text-el-ink">
                      {filterHint}
                    </kbd>
                  </>
                )}
              </p>
            </div>
            <Button
              ref={newWorkflowButtonRef}
              type="button"
              size="sm"
              data-testid="new-workflow-button"
              onClick={(event) => {
                returnFocusRef.current = event.currentTarget;
                setCreateOpen(true);
              }}
            >
              <Plus aria-hidden="true" className="size-3.5" />
              New workflow
            </Button>
          </div>

          {/* Search — the wrapper draws a full-strength focus-within ring (the
              compliant replacement), so the bare input inside suppresses its
              own outline instead of drawing a second ring. */}
          <div className="flex items-center gap-2 rounded-md border border-el-control-border bg-el-surface h-10 px-3 focus-within:ring-2 focus-within:ring-el-focus focus-within:ring-offset-2 focus-within:ring-offset-el-canvas">
            <Search aria-hidden="true" className="size-3.5 flex-none text-el-muted" />
            <input
              ref={inputRef}
              type="text"
              aria-label="Filter workflows by name"
              aria-keyshortcuts={formatAriaKeyShortcuts("/", shortcutMode)}
              placeholder="Filter by name…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              className="min-h-0 flex-1 self-stretch bg-transparent text-xs text-el-ink outline-none placeholder:text-el-muted"
            />
            {query && (
              <span className="text-micro tabular-nums text-el-muted" aria-live="polite">
                {filtered.length} {filtered.length === 1 ? "match" : "matches"}
              </span>
            )}
          </div>

          {/* Loading */}
          {isLoading && (
            <div className="space-y-[3px]">
              {(["sk-0", "sk-1", "sk-2"] as const).map((skId) => (
                <div
                  key={skId}
                  className="h-[58px] animate-pulse rounded-lg border border-el-divider bg-el-surface motion-reduce:animate-none"
                />
              ))}
            </div>
          )}

          {showLoadError && !isLoading && (
            <InlineError
              message="Couldn't load workflows."
              error={error}
              onRetry={() => void refetch()}
            />
          )}

          {loadFailure && !showLoadError && (
            <p role="status" className="text-xs text-el-muted">
              Showing the last loaded workflows — refresh failed:{" "}
              {loadFailure.unreachable
                ? "the API is unreachable."
                : formatApiError(error)}
            </p>
          )}

          {!showLoadError &&
            !isLoading &&
            definitionCount === 0 &&
            !query && (
              <div className="rounded-lg border border-dashed border-el-divider px-6 py-12 text-center">
                <p className="text-sm font-medium text-el-ink">
                  No workflow definitions found
                </p>
                <p className="mt-1 text-xs text-el-muted">
                  Start from a curated starter template or import an existing YAML file.
                </p>
                <div className="mt-5 flex items-center justify-center">
                  <Button
                    type="button"
                    size="sm"
                    data-testid="empty-create-workflow-button"
                    onClick={(event) => {
                      returnFocusRef.current = event.currentTarget;
                      setCreateOpen(true);
                    }}
                  >
                    <Plus aria-hidden="true" className="size-3.5" />
                    Create workflow
                  </Button>
                </div>
              </div>
            )}

          {/* List — hairline-ruled rows, a quiet hover tint */}
          {!showLoadError && definitionCount != null && definitionCount > 0 && (
            <div>
              <div
                data-testid="workflows-column-header"
                className="flex items-center pb-2 text-micro font-semibold uppercase tracking-[0.8px] text-el-muted"
              >
                <div className="flex min-w-0 flex-1 items-center gap-3 px-3">
                  <span className="flex-1">Workflow</span>
                  <span>Last run</span>
                  <span aria-hidden="true" className="w-4 shrink-0" />
                </div>
                {workflowBuilderEnabled && (
                  <span
                    aria-hidden="true"
                    className="w-[74px] shrink-0 border-l border-transparent"
                  />
                )}
                <span
                  aria-hidden="true"
                  className="w-11 shrink-0 border-l border-transparent"
                />
              </div>
              {/* Hairline-ruled ledger rows (no card per row). */}
              <ul className="divide-y divide-el-divider-soft border-y border-el-divider">
              {filtered.map((name) => {
                const latest = latestRunFor(runs, name);
                return (
                  <li
                    key={name}
                    className="group relative flex min-h-14 items-stretch transition-colors hover:bg-el-hover"
                  >
                    <Link
                      to={`/workflows/${name}`}
                      data-testid={`workflow-link-${name}`}
                      className="focus-ring-inset flex min-w-0 flex-1 items-center gap-3 px-3 py-[14px]"
                    >
                      <span className="min-w-0 flex-1 truncate font-mono text-[14px] font-semibold text-el-ink">
                        {name}
                      </span>
                      {latest && (
                        <span className="flex-none">
                          <span className="sr-only">Last run: </span>
                          <StatusBadge status={latest.status} />
                        </span>
                      )}
                      <ChevronRight
                        aria-hidden="true"
                        className="h-4 w-4 text-el-muted group-hover:text-el-ink"
                      />
                    </Link>
                    {workflowBuilderEnabled && (
                      <Link
                        to={`/workflows/${name}/edit`}
                        aria-label={`Edit ${name} workflow`}
                        data-testid={`workflow-edit-${name}`}
                        className="focus-ring-inset relative z-10 flex w-[74px] shrink-0 items-center justify-center gap-1.5 border-l border-el-divider-soft text-xs text-el-secondary transition-colors hover:bg-el-subtle hover:text-el-ink"
                      >
                        <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
                        Edit
                      </Link>
                    )}
                    <div className="relative z-10 flex shrink-0 items-center border-l border-el-divider-soft">
                      <DropdownMenu>
                        <DropdownMenuTrigger asChild>
                          <button
                            type="button"
                            aria-label={`More actions for ${name}`}
                            data-testid={`workflow-actions-${name}`}
                            onFocus={(event) => {
                              rowActionsRef.current = event.currentTarget;
                            }}
                            className="focus-ring-inset flex h-full w-11 items-center justify-center text-el-muted transition-colors hover:bg-el-subtle hover:text-el-ink"
                          >
                            <MoreHorizontal
                              aria-hidden="true"
                              className="size-4"
                            />
                          </button>
                        </DropdownMenuTrigger>
                        <DropdownMenuContent align="end" className="w-44">
                          <DropdownMenuItem
                            disabled={exportingName === name}
                            onSelect={() => void handleExportWorkflow(name)}
                          >
                            <Download aria-hidden="true" className="size-3.5" />
                            Export YAML
                          </DropdownMenuItem>
                          <DropdownMenuItem
                            onSelect={() => setDuplicateTarget(name)}
                          >
                            <Copy aria-hidden="true" className="size-3.5" />
                            Duplicate
                          </DropdownMenuItem>
                          <DropdownMenuSeparator />
                          <DropdownMenuItem
                            variant="destructive"
                            onSelect={() => setDeleteTarget(name)}
                          >
                            <Trash2 aria-hidden="true" className="size-3.5" />
                            Delete
                          </DropdownMenuItem>
                        </DropdownMenuContent>
                      </DropdownMenu>
                    </div>
                  </li>
                );
              })}
              </ul>

              {filtered.length === 0 && !isLoading && (
                <div className="mt-3 rounded-lg border border-dashed border-el-divider px-6 py-12 text-center">
                  <p className="text-xs text-el-muted">
                    No workflows match &ldquo;
                    <span className="text-el-ink">{query}</span>&rdquo; — clear
                    the filter to see all {definitionCount}.
                  </p>
                  <div className="mt-4 flex items-center justify-center">
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      onClick={() => {
                        setQuery("");
                        inputRef.current?.focus();
                      }}
                    >
                      Clear filter
                    </Button>
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      </div>

      <CreateWorkflowDialog
        open={createOpen}
        onClose={handleCloseCreate}
        existingNames={workflows}
        returnFocusRef={returnFocusRef}
        fallbackFocusRef={newWorkflowButtonRef}
      />

      {duplicateTarget !== null && (
        <DuplicateWorkflowDialog
          sourceName={duplicateTarget}
          onClose={() => setDuplicateTarget(null)}
          existingNames={workflows}
          returnFocusRef={rowActionsRef}
        />
      )}

      {deleteTarget !== null && (
        <DeleteWorkflowDialog
          workflowName={deleteTarget}
          onClose={() => setDeleteTarget(null)}
          onDeleted={(deletedName) => {
            // The row, and the button that opened this, are about to go.
            rowActionsRef.current = newWorkflowButtonRef.current;
            toast.success(`Deleted workflow "${deletedName}"`);
          }}
          returnFocusRef={rowActionsRef}
        />
      )}
    </div>
  );
}
