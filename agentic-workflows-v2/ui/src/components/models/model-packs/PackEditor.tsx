import { useId, type Dispatch } from "react";
import {
  Archive,
  CheckCircle2,
  CircleOff,
  Copy,
  Download,
  Info,
  ShieldCheck,
} from "lucide-react";
import type {
  ModelPack,
  ModelPackValidationResponse,
  TierModelInfo,
} from "../../../api/types";
import { Button } from "../../ui/button";
import { Input } from "../../ui/input";
import { PackBuilder } from "../pack-builder/PackBuilder";
import type {
  DraftAction,
  PackDraft,
} from "../pack-builder/packDraft";
import type { PriceInfo } from "../pack-builder/builderParts";
import type { EditorState } from "./packUtils";
import type { PackAction } from "./useModelPackActions";

interface PackEditorProps {
  selected: ModelPack;
  selectedKey: string;
  selectedIsActive: boolean;
  editor: EditorState;
  onEditorChange: (updater: (value: EditorState) => EditorState) => void;
  draft: PackDraft;
  dispatchDraft: Dispatch<DraftAction>;
  models: TierModelInfo[];
  tiers: string[];
  knownCapabilities: string[];
  priceLabels: Record<string, PriceInfo> | undefined;
  catalogLoading: boolean;
  tierSettingsError: boolean;
  dirty: boolean;
  formError: string | null;
  validation: ModelPackValidationResponse | null;
  archiveConfirm: boolean;
  onArchiveConfirmChange: (open: boolean) => void;
  apiDown: boolean;
  apiDownReason?: string;
  describedBy?: string;
  saveHintId: string;
  actionPending: boolean;
  versionPending: boolean;
  onAction: (action: PackAction) => void;
  onDuplicate: () => void;
  onSaveNewVersion: () => void;
}

export function PackEditor({
  selected,
  selectedKey,
  selectedIsActive,
  editor,
  onEditorChange,
  draft,
  dispatchDraft,
  models,
  tiers,
  knownCapabilities,
  priceLabels,
  catalogLoading,
  tierSettingsError,
  dirty,
  formError,
  validation,
  archiveConfirm,
  onArchiveConfirmChange,
  apiDown,
  apiDownReason,
  describedBy,
  saveHintId,
  actionPending,
  versionPending,
  onAction,
  onDuplicate,
  onSaveNewVersion,
}: PackEditorProps) {
  const dirtyHintId = useId();
  const archivedNoticeId = useId();
  const dirtyActionDescribedBy =
    [describedBy, dirty ? dirtyHintId : undefined]
      .filter(Boolean)
      .join(" ") || undefined;

  return (
    <>
      <div className="flex flex-wrap items-start justify-between gap-4 border-b border-el-divider pb-5">
        <div>
          <div className="text-xs text-el-muted">
            {selected.id}@{selected.version}
          </div>
          <h2 className="mt-1 text-[22px] font-semibold text-el-ink">
            {selected.name}
          </h2>
        </div>
        <div className="flex flex-col items-end gap-1.5">
          <div className="flex flex-wrap justify-end gap-2">
            <Button
              type="button"
              data-testid="validate-pack"
              variant="outline"
              size="sm"
              onClick={() => onAction("validate")}
              disabled={apiDown || dirty}
              aria-describedby={dirtyActionDescribedBy}
            >
              <ShieldCheck aria-hidden="true" /> Validate
            </Button>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => onAction("activate")}
              disabled={selected.archived || selectedIsActive || apiDown || dirty}
              aria-describedby={dirtyActionDescribedBy}
            >
              <CheckCircle2 aria-hidden="true" />{" "}
              {selectedIsActive ? "Active" : "Activate"}
            </Button>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => onAction("deactivate")}
              disabled={!selectedIsActive || apiDown}
              aria-describedby={describedBy}
            >
              <CircleOff aria-hidden="true" /> Deactivate
            </Button>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={onDuplicate}
              disabled={apiDown || dirty}
              aria-describedby={dirtyActionDescribedBy}
            >
              <Copy aria-hidden="true" /> Duplicate
            </Button>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => onAction("export")}
              disabled={apiDown || dirty}
              aria-describedby={dirtyActionDescribedBy}
            >
              <Download aria-hidden="true" /> Export
            </Button>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => onArchiveConfirmChange(true)}
              disabled={selected.archived || apiDown}
              aria-describedby={describedBy}
            >
              <Archive aria-hidden="true" /> Archive
            </Button>
          </div>
          {dirty && (
            <p
              id={dirtyHintId}
              className="text-xs text-el-muted"
            >
              Save as version {selected.version + 1} to validate, activate,
              duplicate, or export unsaved edits.
            </p>
          )}
        </div>
      </div>

      {archiveConfirm && !selected.archived && (
        <div
          className="flex flex-wrap items-center justify-between gap-3 border-l-2 border-el-danger bg-el-surface px-4 py-3"
          role="alert"
        >
          <p className="text-[13px] text-el-secondary">
            Archive{" "}
            <strong className="text-el-ink">
              {selected.name} v{selected.version}
            </strong>
            ? Existing run provenance remains available, but this version can no
            longer be selected.
            {dirty && (
              <>
                {" "}
                <strong className="text-el-ink">
                  Unsaved edits in the editor will be discarded.
                </strong>
              </>
            )}
          </p>
          <div className="flex gap-2">
            <Button
              variant="ghost"
              size="sm"
              onClick={() => onArchiveConfirmChange(false)}
            >
              Cancel
            </Button>
            <Button
              variant="destructive"
              size="sm"
              onClick={() => onAction("archive")}
              disabled={actionPending || apiDown}
              aria-describedby={describedBy}
            >
              Confirm archive
            </Button>
          </div>
        </div>
      )}

      {validation && (
        <div
          className={`border-l-2 px-4 py-3 text-[13px] ${
            validation.valid
              ? "border-el-success bg-el-surface text-el-success"
              : "border-el-danger bg-el-surface text-el-danger"
          }`}
          role="status"
        >
          <strong>
            {validation.valid ? "Validation passed" : "Validation failed"}
          </strong>
          {validation.issues.map((issue) => (
            <div
              key={`${issue.code}-${issue.model ?? ""}`}
              className="mt-1 text-el-secondary"
            >
              {issue.severity}: {issue.message}
            </div>
          ))}
        </div>
      )}

      {selected.archived && (
        <div
          id={archivedNoticeId}
          className="flex items-center gap-2.5 border-l-2 border-el-divider bg-el-surface px-4 py-2.5 text-xs text-el-muted"
        >
          <Info aria-hidden="true" className="h-4 w-4 shrink-0" />
          <p>This version is archived, so it is read-only.</p>
        </div>
      )}

      <div className="grid gap-5 md:grid-cols-2">
        <label className="space-y-2 text-xs font-semibold text-el-secondary">
          Name
          <Input
            aria-label="Pack name"
            value={editor.name}
            disabled={selected.archived}
            aria-describedby={selected.archived ? archivedNoticeId : undefined}
            onChange={(event) =>
              onEditorChange((value) => ({ ...value, name: event.target.value }))
            }
          />
        </label>
        <label className="space-y-2 text-xs font-semibold text-el-secondary">
          Description
          <Input
            aria-label="Pack description"
            value={editor.description}
            disabled={selected.archived}
            aria-describedby={selected.archived ? archivedNoticeId : undefined}
            onChange={(event) =>
              onEditorChange((value) => ({
                ...value,
                description: event.target.value,
              }))
            }
          />
        </label>
      </div>

      {tierSettingsError && (
        <p className="text-micro text-el-muted">
          Tier settings are unavailable, so the model list may be incomplete.
        </p>
      )}
      <PackBuilder
        key={selectedKey}
        draft={draft}
        dispatch={dispatchDraft}
        models={models}
        tiers={tiers}
        knownCapabilities={knownCapabilities}
        priceLabels={priceLabels}
        catalogLoading={catalogLoading}
        disabled={selected.archived}
      />

      {formError && (
        <p role="alert" className="text-[13px] text-el-danger">
          {formError}
        </p>
      )}

      <div className="flex flex-wrap items-center gap-3 border-y border-el-divider py-4">
        <Button
          onClick={onSaveNewVersion}
          disabled={versionPending || selected.archived || apiDown || !dirty}
          aria-describedby={
            apiDown || selected.archived || !dirty ? saveHintId : undefined
          }
        >
          Save as version {selected.version + 1}
        </Button>
        {dirty && (
          <span className="text-xs font-semibold text-el-warning">
            Unsaved changes
          </span>
        )}
        <span id={saveHintId} className="text-xs text-el-muted">
          {apiDown
            ? `Saving is unavailable: ${apiDownReason ?? "the API server is unreachable."}`
            : selected.archived
              ? "This version is archived and cannot be saved. Duplicate it to make changes."
              : !dirty
                ? "No unsaved changes. Existing versions remain immutable."
                : "Existing versions remain immutable."}
        </span>
      </div>
    </>
  );
}
