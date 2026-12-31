import type { MouseEvent, RefObject } from "react";
import {
  ArrowLeft,
  CheckCircle2,
  Copy,
  Download,
  Loader2,
  MoreHorizontal,
  Play,
  Save,
} from "lucide-react";
import { Link } from "react-router-dom";
import { Button } from "../../components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "../../components/ui/dropdown-menu";
import type { EditorMode } from "../workflowEditor/editorState";
import type { ValidationBadge } from "./styles";

const API_REASON_ID = "workflow-editor-api-reason";

function ModePill({
  label,
  active,
  onClick,
}: Readonly<{ label: string; active: boolean; onClick: () => void }>) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={active}
      className={`inline-flex min-h-9 items-center rounded-md border px-[11px] font-mono text-micro transition-colors focus-ring ${
        active
          ? "border-el-ink bg-el-subtle text-el-ink"
          : "border-el-control-border bg-el-canvas text-el-muted hover:bg-el-hover hover:text-el-ink"
      }`}
    >
      {label}
    </button>
  );
}

export interface WorkflowEditorHeaderProps {
  name: string | undefined;
  isReadOnly: boolean;
  mode: EditorMode;
  stepCount: number;
  edgeCount: number;
  badge: ValidationBadge;
  lastSavedAt: string | null;
  isDirty: boolean;
  apiDown: boolean;
  apiReason: string | null | undefined;
  isValidating: boolean;
  isSaving: boolean;
  isExporting?: boolean;
  isTestDrawerOpen?: boolean;
  isStepTestRunning?: boolean;
  onToggleTestDrawer?: () => void;
  testStepButtonRef?: RefObject<HTMLButtonElement | null>;
  moreActionsButtonRef?: RefObject<HTMLButtonElement | null>;
  onModeSwitch: (next: EditorMode) => void;
  onValidate: () => void;
  onSave: () => void;
  onExportYaml?: () => void;
  onDuplicate?: () => void;
  onJumpToValidation?: () => void;
  onRequestLeave?: (to: string) => void;
}

export default function WorkflowEditorHeader({
  name,
  isReadOnly,
  mode,
  stepCount,
  edgeCount,
  badge,
  lastSavedAt,
  isDirty,
  apiDown,
  apiReason,
  isValidating,
  isSaving,
  isExporting = false,
  isTestDrawerOpen = false,
  isStepTestRunning = false,
  onToggleTestDrawer,
  testStepButtonRef,
  moreActionsButtonRef,
  onModeSwitch,
  onValidate,
  onSave,
  onExportYaml,
  onDuplicate,
  onJumpToValidation,
  onRequestLeave,
}: Readonly<WorkflowEditorHeaderProps>) {
  const apiActionProps = apiDown
    ? ({ "aria-describedby": API_REASON_ID } as const)
    : {};
  const detailPath = `/workflows/${encodeURIComponent(name ?? "")}`;

  const handleLeaveClick = (event: MouseEvent<HTMLAnchorElement>) => {
    if ((!isDirty && !isStepTestRunning) || !onRequestLeave) return;
    if (
      event.metaKey ||
      event.ctrlKey ||
      event.shiftKey ||
      event.altKey ||
      event.button !== 0
    ) {
      return;
    }
    event.preventDefault();
    onRequestLeave(detailPath);
  };

  return (
    <div className="p-4 pb-0">
      <div className="flex flex-wrap items-center gap-x-5 gap-y-3 rounded-lg border border-el-divider bg-el-surface px-4 py-3.5">
        <Button asChild variant="ghost" size="icon" className="size-9">
          <Link
            to={detailPath}
            aria-label="Back to workflow detail"
            onClick={handleLeaveClick}
          >
            <ArrowLeft aria-hidden="true" />
          </Link>
        </Button>

        <div className="flex items-center gap-2.5">
          <span className="text-xs font-medium text-el-muted">Workflow</span>
          <h1 className="truncate font-display text-xl font-semibold text-el-ink">
            {name}
          </h1>
          {isReadOnly && (
            <span className="inline-flex items-center rounded-md bg-el-warning-soft px-1.5 py-px text-xs font-medium text-el-warning">
              read only
            </span>
          )}
        </div>

        <div className="flex items-center gap-2">
          <span className="text-xs font-medium text-el-muted">Mode</span>
          <ModePill
            label="visual"
            active={mode === "visual"}
            onClick={() => onModeSwitch("visual")}
          />
          <ModePill
            label="yaml"
            active={mode === "yaml"}
            onClick={() => onModeSwitch("yaml")}
          />
        </div>

        <div className="ml-auto flex flex-wrap items-center gap-x-4 gap-y-2">
          <span className="text-xs text-el-muted">
            {stepCount} steps · {edgeCount} edges
          </span>
          {badge.text === "not validated" ? (
            <a
              href="#workflow-editor-validation"
              onClick={(event) => {
                if (!onJumpToValidation) return;
                event.preventDefault();
                onJumpToValidation();
              }}
              title="Jump to validation panel"
              className={`inline-flex min-h-8 items-center gap-1.5 rounded-full px-2.5 py-1 font-mono text-micro transition-colors focus-ring hover:bg-el-hover ${badge.textClass}`}
            >
              <span
                aria-hidden="true"
                className={`inline-block h-1.5 w-1.5 rounded-full ${badge.dotClass}`}
              />
              {badge.text}
            </a>
          ) : (
            <button
              type="button"
              onClick={onJumpToValidation}
              title="Jump to validation panel"
              className={`inline-flex min-h-8 items-center gap-1.5 rounded-full px-2.5 py-1 font-mono text-micro transition-colors focus-ring hover:bg-el-hover ${
                badge.dotClass === "bg-el-danger" ? "bg-el-danger-soft" : ""
              } ${badge.textClass}`}
            >
              <span
                aria-hidden="true"
                className={`inline-block h-1.5 w-1.5 rounded-full ${badge.dotClass}`}
              />
              {badge.text}
            </button>
          )}
          {lastSavedAt && (
            <span className="text-xs text-el-muted">
              Last saved {new Date(lastSavedAt).toLocaleString()}
            </span>
          )}
          {isDirty && (
            <span className="inline-flex items-center rounded-md bg-el-info-soft px-1.5 py-px text-xs font-medium text-el-info">
              Unsaved changes
            </span>
          )}
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={onValidate}
            disabled={apiDown || isValidating || isSaving || isReadOnly}
            aria-busy={isValidating}
            className="h-9"
            {...apiActionProps}
          >
            {isValidating ? (
              <Loader2 aria-hidden="true" className="animate-spin" />
            ) : (
              <CheckCircle2 aria-hidden="true" />
            )}
            {isValidating ? "Validating…" : "Validate"}
          </Button>
          <Button
            type="button"
            size="sm"
            onClick={onSave}
            disabled={apiDown || !isDirty || isSaving || isReadOnly}
            aria-busy={isSaving}
            className="h-9"
            {...apiActionProps}
          >
            {isSaving ? (
              <Loader2 aria-hidden="true" className="animate-spin" />
            ) : (
              <Save aria-hidden="true" />
            )}
            {isSaving ? "Saving…" : "Save"}
          </Button>
          {onToggleTestDrawer && (
            <Button
              ref={testStepButtonRef}
              type="button"
              variant="outline"
              size="sm"
              onClick={onToggleTestDrawer}
              disabled={apiDown}
              aria-pressed={isTestDrawerOpen}
              className={`h-9 ${
                isTestDrawerOpen || isStepTestRunning
                  ? "border-el-info bg-el-info-soft text-el-info hover:bg-el-info-soft"
                  : ""
              }`}
              {...apiActionProps}
            >
              {isStepTestRunning ? (
                <Loader2 aria-hidden="true" className="size-3.5 animate-spin" />
              ) : (
                <Play aria-hidden="true" className="size-3.5" />
              )}
              Test step
              {isStepTestRunning && (
                <span
                  data-testid="header-step-test-running-badge"
                  className="font-mono text-micro"
                >
                  · Running
                </span>
              )}
            </Button>
          )}
          <Button asChild variant="outline" size="sm" className="h-9">
            <Link to={detailPath} onClick={handleLeaveClick}>
              run config →
            </Link>
          </Button>
          {(onExportYaml || onDuplicate) && (
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button
                  ref={moreActionsButtonRef}
                  type="button"
                  variant="outline"
                  size="icon"
                  disabled={!name}
                  aria-label="More workflow actions"
                  data-testid="workflow-editor-more-actions"
                  className="size-9"
                  {...apiActionProps}
                >
                  <MoreHorizontal aria-hidden="true" className="size-4" />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent
                align="end"
                className={isDirty ? "w-60" : "w-44"}
              >
                {onExportYaml && (
                  <DropdownMenuItem
                    disabled={(!isDirty && apiDown) || isExporting || !name}
                    onSelect={() => onExportYaml()}
                    className={isDirty ? "items-start py-2" : undefined}
                  >
                    {isExporting ? (
                      <Loader2
                        aria-hidden="true"
                        className="mt-0.5 size-3.5 animate-spin"
                      />
                    ) : (
                      <Download
                        aria-hidden="true"
                        className={isDirty ? "mt-0.5 size-3.5" : "size-3.5"}
                      />
                    )}
                    <span className="flex flex-col">
                      <span>Export YAML</span>
                      {isDirty && (
                        <span className="text-xs text-el-muted">
                          Includes unsaved edits
                        </span>
                      )}
                    </span>
                  </DropdownMenuItem>
                )}
                {onDuplicate && (
                  <DropdownMenuItem
                    disabled={apiDown || !name}
                    onSelect={() => onDuplicate()}
                    className={isDirty ? "items-start py-2" : undefined}
                  >
                    <Copy
                      aria-hidden="true"
                      className={isDirty ? "mt-0.5 size-3.5" : "size-3.5"}
                    />
                    <span className="flex flex-col">
                      <span>Duplicate</span>
                      {isDirty && (
                        <span className="text-xs text-el-muted">
                          Copy draft or saved version
                        </span>
                      )}
                    </span>
                  </DropdownMenuItem>
                )}
              </DropdownMenuContent>
            </DropdownMenu>
          )}
        </div>
        {apiDown && (
          <p
            id={API_REASON_ID}
            className="w-full text-right text-xs text-el-muted"
          >
            {apiReason}
          </p>
        )}
      </div>
    </div>
  );
}
