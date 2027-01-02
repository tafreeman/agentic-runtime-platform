import {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useReducer,
  useRef,
  useState,
  type RefObject,
} from "react";
import { useQuery } from "@tanstack/react-query";
import { Plus, Upload } from "lucide-react";
import { getTierSettings, listModelPacks } from "../../api/client";
import type {
  ModelPack,
  ModelPackCreateRequest,
  ModelPackValidationResponse,
} from "../../api/types";
import { useApiAvailability } from "../../hooks/useApiAvailability";
import { useModelProbeQuery } from "../../hooks/useModelProbeQuery";
import { RouteLeaveGuard } from "../common/RouteLeaveGuard";
import { UnsavedChangesDialog } from "../common/UnsavedChangesDialog";
import InlineError from "../states/InlineError";
import { Button } from "../ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "../ui/dialog";
import { Input } from "../ui/input";
import {
  draftFromPack,
  draftReducer,
  isDraftDirty,
} from "./pack-builder/packDraft";
import { mergeModelCatalog, type PriceInfo } from "./pack-builder/builderParts";
import { CreatePackForm, type CreatePackDraft } from "./model-packs/CreatePackForm";
import { PackBindings } from "./model-packs/PackBindings";
import { PackEditor } from "./model-packs/PackEditor";
import { PackList } from "./model-packs/PackList";
import {
  DEFAULT_TIERS,
  EMPTY_DRAFT,
  EMPTY_EDITOR,
  editorFor,
  refKey,
  sortedTiers,
  type EditorState,
} from "./model-packs/packUtils";
import { useModelPackActions } from "./model-packs/useModelPackActions";

const INITIAL_CREATE_DRAFT: CreatePackDraft = {
  id: "",
  name: "",
  description: "",
  source: "effective",
};

type PendingDiscardAction =
  | { kind: "switch"; pack: ModelPack }
  | { kind: "create"; request: ModelPackCreateRequest }
  | { kind: "import"; file: File };

const PENDING_DISCARD_COPY: Record<
  PendingDiscardAction["kind"],
  { description: string; confirmLabel: string }
> = {
  switch: {
    description:
      "You have unsaved changes to this model pack. Switching to another pack will discard them.",
    confirmLabel: "Discard and switch",
  },
  create: {
    description:
      "You have unsaved changes to this model pack. Creating a new pack will discard them.",
    confirmLabel: "Discard and create",
  },
  import: {
    description:
      "You have unsaved changes to this model pack. Importing a pack will discard them.",
    confirmLabel: "Discard and import",
  },
};

export interface ModelPacksPanelProps {
  onDirtyChange?: (dirty: boolean) => void;
  /**
   * Optional ref set to `true` by a parent container right before an
   * already-confirmed in-page tab transition so the router blocker does not
   * double-prompt.
   */
  allowNextNavigationRef?: RefObject<boolean>;
}

export default function ModelPacksPanel({
  onDirtyChange,
  allowNextNavigationRef,
}: Readonly<ModelPacksPanelProps> = {}) {
  // Every pack action reads or writes the API; while it is unreachable they
  // are disabled and point at a visible reason (aria-describedby).
  const { apiDown, reason: apiDownReason } = useApiAvailability();
  const apiHintId = useId();
  const saveHintId = useId();
  const duplicateIdInputId = useId();
  const duplicateNameInputId = useId();
  const duplicateErrorId = useId();
  const describedBy = apiDown ? apiHintId : undefined;
  const importRef = useRef<HTMLInputElement | null>(null);

  const [selectedKey, setSelectedKey] = useState("");
  const [editor, setEditor] = useState<EditorState>(EMPTY_EDITOR);
  const [draft, dispatchDraft] = useReducer(draftReducer, EMPTY_DRAFT);
  const [createOpen, setCreateOpen] = useState(false);
  const [createDraft, setCreateDraft] = useState<CreatePackDraft>(INITIAL_CREATE_DRAFT);
  const [duplicateOpen, setDuplicateOpen] = useState(false);
  const [duplicateId, setDuplicateId] = useState("");
  const [duplicateName, setDuplicateName] = useState("");
  const [duplicateError, setDuplicateError] = useState<string | null>(null);
  const [workflow, setWorkflow] = useState("");
  const [validation, setValidation] = useState<ModelPackValidationResponse | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [archiveConfirm, setArchiveConfirm] = useState(false);
  const [pendingDiscard, setPendingDiscard] =
    useState<PendingDiscardAction | null>(null);

  // Loading a pack replaces both the metadata fields and the builder draft.
  const loadPack = useCallback((pack: ModelPack) => {
    setEditor(editorFor(pack));
    dispatchDraft({ type: "reset", draft: draftFromPack(pack) });
  }, []);

  const selectPack = useCallback(
    (pack: ModelPack) => {
      setSelectedKey(refKey(pack));
      loadPack(pack);
      setValidation(null);
    },
    [loadPack],
  );

  const packsQuery = useQuery({
    queryKey: ["model-packs"],
    queryFn: listModelPacks,
  });
  const tierSettingsQuery = useQuery({
    queryKey: ["tier-settings"],
    queryFn: getTierSettings,
  });
  const probeQuery = useModelProbeQuery();

  const packs = packsQuery.data?.packs ?? [];
  const selected = useMemo(
    () => packs.find((pack) => refKey(pack) === selectedKey) ?? null,
    [packs, selectedKey],
  );
  const activeRef = packsQuery.data?.active ?? null;
  const selectedIsActive =
    selected !== null && activeRef !== null && refKey(activeRef) === refKey(selected);

  useEffect(() => {
    if (packs.length === 0) return;
    if (packs.some((pack) => refKey(pack) === selectedKey)) return;
    const next =
      (activeRef && packs.find((pack) => refKey(pack) === refKey(activeRef))) ??
      packs[0];
    if (next) selectPack(next);
  }, [packs, activeRef, selectedKey, selectPack]);

  const baseline = useMemo(
    () => (selected ? draftFromPack(selected) : EMPTY_DRAFT),
    [selected],
  );
  const dirty =
    selected !== null &&
    !selected.archived &&
    (isDraftDirty(draft, baseline) ||
      editor.name.trim() !== selected.name ||
      editor.description.trim() !== selected.description);

  useEffect(() => {
    onDirtyChange?.(dirty);
  }, [dirty, onDirtyChange]);

  useEffect(() => {
    if (dirty) {
      setValidation(null);
    }
  }, [dirty]);

  useEffect(() => {
    return () => {
      onDirtyChange?.(false);
    };
  }, [onDirtyChange]);

  // Curated tier-settings models first, then everything the shared probe found.
  const models = useMemo(
    () =>
      mergeModelCatalog(
        tierSettingsQuery.data?.models ?? [],
        probeQuery.data?.models ?? [],
      ),
    [tierSettingsQuery.data, probeQuery.data],
  );
  // Reflect initial probe loading while catalog prices and probed models arrive.
  const catalogLoading = probeQuery.isFetching && !probeQuery.data;
  const tiers = useMemo(
    () =>
      sortedTiers(
        DEFAULT_TIERS,
        (tierSettingsQuery.data?.tiers ?? []).map((tier) => String(tier.tier)),
        Object.keys(draft.tierChains),
      ),
    [tierSettingsQuery.data, draft.tierChains],
  );
  const priceLabels = useMemo(() => {
    const labels: Record<string, PriceInfo> = {};
    for (const model of probeQuery.data?.models ?? []) {
      if (model.price_label) {
        labels[model.id] = { label: model.price_label, reason: model.price_reason };
      }
    }
    return Object.keys(labels).length > 0 ? labels : undefined;
  }, [probeQuery.data]);

  const actions = useModelPackActions({
    selected,
    editor,
    draft,
    workflow,
    importRef,
    onSelectPack: selectPack,
    onCreateSuccess: () => {
      setCreateOpen(false);
      setCreateDraft(INITIAL_CREATE_DRAFT);
    },
    onDuplicateSuccess: () => {
      setDuplicateOpen(false);
      setDuplicateError(null);
    },
    onWorkflowBound: () => setWorkflow(""),
    onValidation: setValidation,
    onFormError: setFormError,
    onArchiveDone: () => setArchiveConfirm(false),
  });

  const commitSelectPack = (pack: ModelPack) => {
    selectPack(pack);
    setValidation(null);
    setFormError(null);
    setArchiveConfirm(false);
    setDuplicateOpen(false);
    setDuplicateError(null);
  };

  const openDuplicateDialog = () => {
    if (!selected) return;
    setDuplicateId(`${selected.id}-copy`);
    setDuplicateName(`${selected.name} copy`);
    setDuplicateError(null);
    setDuplicateOpen(true);
  };

  const handleDuplicateSubmit = (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const trimmedId = duplicateId.trim();
    if (!trimmedId) {
      setDuplicateError("Pack ID is required.");
      return;
    }
    setDuplicateError(null);
    actions.duplicateMutation.mutate({
      newId: trimmedId,
      name: duplicateName.trim() || undefined,
    });
  };

  const handleSelectFromList = (pack: ModelPack) => {
    if (refKey(pack) === selectedKey) return;
    if (dirty) {
      setPendingDiscard({ kind: "switch", pack });
      return;
    }
    commitSelectPack(pack);
  };

  const handleCreateSubmit = (request: ModelPackCreateRequest) => {
    if (dirty) {
      setPendingDiscard({ kind: "create", request });
      return;
    }
    actions.createMutation.mutate(request);
  };

  const handleImportFileChange = (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (!file) return;
    if (dirty) {
      setPendingDiscard({ kind: "import", file });
      return;
    }
    void actions.handleImport(file);
  };

  const cancelPendingDiscard = () => {
    if (pendingDiscard?.kind === "import" && importRef.current) {
      importRef.current.value = "";
    }
    setPendingDiscard(null);
  };

  const confirmPendingDiscard = () => {
    if (!pendingDiscard) return;
    const action = pendingDiscard;
    setPendingDiscard(null);
    if (action.kind === "switch") {
      commitSelectPack(action.pack);
    } else if (action.kind === "create") {
      actions.createMutation.mutate(action.request);
    } else {
      void actions.handleImport(action.file);
    }
  };

  const pendingCopy = pendingDiscard
    ? PENDING_DISCARD_COPY[pendingDiscard.kind]
    : PENDING_DISCARD_COPY.switch;

  return (
    <div className="mx-auto w-full max-w-7xl space-y-8">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div className="max-w-3xl">
          <h1 className="font-display text-[36px] font-medium leading-tight text-el-ink">
            Model packs
          </h1>
          {/* Scope line (§8.2): what this tab controls, in product terms. */}
          <p className="mt-3 max-w-[70ch] text-[14px] leading-6 text-el-muted">
            A pack is a versioned set of tier chains. Activate one as the
            default for every run or bind one to a workflow; each run records
            the pack version it used, so editing a pack never changes past runs.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <input
            ref={importRef}
            type="file"
            accept="application/json,.json"
            hidden
            tabIndex={-1}
            aria-hidden="true"
            aria-label="Import model pack"
            onChange={handleImportFileChange}
          />
          <Button
            variant="outline"
            onClick={() => importRef.current?.click()}
            disabled={apiDown}
            aria-describedby={describedBy}
          >
            <Upload aria-hidden="true" /> Import
          </Button>
          <Button onClick={() => setCreateOpen((open) => !open)}>
            <Plus aria-hidden="true" /> New pack
          </Button>
        </div>
      </div>

      {apiDown && (
        <p id={apiHintId} className="-mt-4 text-micro text-el-muted">
          Pack actions are unavailable: {apiDownReason}
        </p>
      )}

      {createOpen && (
        <CreatePackForm
          draft={createDraft}
          onChange={setCreateDraft}
          onSubmit={handleCreateSubmit}
          onCancel={() => setCreateOpen(false)}
          isPending={actions.createMutation.isPending}
          apiDown={apiDown}
          describedBy={describedBy}
        />
      )}

      {packsQuery.isError && (
        <InlineError
          message="Couldn't load model packs."
          error={packsQuery.error}
          onRetry={() => void packsQuery.refetch()}
        />
      )}

      <div className="grid min-h-[520px] gap-8 lg:grid-cols-[300px_minmax(0,1fr)]">
        <PackList
          packs={packs}
          activeRef={activeRef}
          selectedKey={selectedKey}
          isLoading={packsQuery.isLoading}
          onSelect={handleSelectFromList}
        />

        <section aria-label="Selected model pack">
          {!selected ? (
            <div className="grid h-full place-items-center border border-dashed border-el-divider text-sm text-el-muted">
              Select or create a model pack.
            </div>
          ) : (
            <div className="space-y-7">
              <PackEditor
                selected={selected}
                selectedKey={selectedKey}
                selectedIsActive={selectedIsActive}
                editor={editor}
                onEditorChange={setEditor}
                draft={draft}
                dispatchDraft={dispatchDraft}
                models={models}
                tiers={tiers}
                knownCapabilities={tierSettingsQuery.data?.known_capabilities ?? []}
                priceLabels={priceLabels}
                catalogLoading={catalogLoading}
                tierSettingsError={tierSettingsQuery.isError}
                dirty={dirty}
                formError={formError}
                validation={validation}
                archiveConfirm={archiveConfirm}
                onArchiveConfirmChange={setArchiveConfirm}
                apiDown={apiDown}
                apiDownReason={apiDownReason}
                describedBy={describedBy}
                saveHintId={saveHintId}
                actionPending={actions.actionMutation.isPending}
                versionPending={actions.versionMutation.isPending}
                onAction={(action) => actions.actionMutation.mutate(action)}
                onDuplicate={openDuplicateDialog}
                onSaveNewVersion={actions.saveNewVersion}
              />

              <PackBindings
                workflow={workflow}
                onWorkflowChange={setWorkflow}
                bindings={packsQuery.data?.workflow_bindings}
                selectedArchived={selected.archived}
                dirty={dirty}
                nextVersion={selected.version + 1}
                apiDown={apiDown}
                describedBy={describedBy}
                clearPending={actions.clearBindingMutation.isPending}
                onBind={() => actions.bindMutation.mutate()}
                onClearBinding={(name) => actions.clearBindingMutation.mutate(name)}
              />
            </div>
          )}
        </section>
      </div>

      <Dialog
        open={duplicateOpen}
        onOpenChange={(open) => {
          setDuplicateOpen(open);
          if (!open) setDuplicateError(null);
        }}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Duplicate model pack</DialogTitle>
            <DialogDescription>
              Create a new model pack from{" "}
              {selected ? `${selected.name} v${selected.version}` : "the selected pack"}.
            </DialogDescription>
          </DialogHeader>
          <form noValidate className="space-y-4" onSubmit={handleDuplicateSubmit}>
            <div className="space-y-1.5">
              <label
                htmlFor={duplicateIdInputId}
                className="block text-xs font-semibold text-el-secondary"
              >
                New pack ID
              </label>
              <Input
                id={duplicateIdInputId}
                value={duplicateId}
                onChange={(event) => {
                  setDuplicateId(event.target.value);
                  if (duplicateError) setDuplicateError(null);
                }}
                aria-invalid={duplicateError ? "true" : undefined}
                aria-describedby={duplicateError ? duplicateErrorId : undefined}
              />
              {duplicateError && (
                <p
                  id={duplicateErrorId}
                  role="alert"
                  className="text-xs text-el-danger"
                >
                  {duplicateError}
                </p>
              )}
            </div>
            <div className="space-y-1.5">
              <label
                htmlFor={duplicateNameInputId}
                className="block text-xs font-semibold text-el-secondary"
              >
                Pack name (optional)
              </label>
              <Input
                id={duplicateNameInputId}
                value={duplicateName}
                placeholder={selected ? `${selected.name} copy` : ""}
                onChange={(event) => setDuplicateName(event.target.value)}
              />
            </div>
            <DialogFooter>
              <Button
                type="button"
                variant="outline"
                onClick={() => {
                  setDuplicateOpen(false);
                  setDuplicateError(null);
                }}
              >
                Cancel
              </Button>
              <Button
                type="submit"
                disabled={actions.duplicateMutation.isPending || apiDown}
                aria-describedby={describedBy}
              >
                {actions.duplicateMutation.isPending
                  ? "Duplicating…"
                  : "Duplicate pack"}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>

      <RouteLeaveGuard
        isDirty={dirty}
        description="You have unsaved changes to this model pack. Leaving this page will discard them."
        confirmLabel="Discard and leave"
        shouldBlock={() => !allowNextNavigationRef?.current}
      />

      <UnsavedChangesDialog
        open={pendingDiscard !== null}
        onOpenChange={(open) => {
          if (!open) cancelPendingDiscard();
        }}
        description={pendingCopy.description}
        confirmLabel={pendingCopy.confirmLabel}
        onConfirm={confirmPendingDiscard}
      />
    </div>
  );
}
