import { useEffect, useId, useRef, useState, type RefObject } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { getProviderSettings, probeProvider, putProviderSettings } from "../../api/client";
import type {
  ProviderEndpointConfig,
  ProviderProbeResponse,
  ProviderSettingsResponse,
  ProviderType,
} from "../../api/types";
import { useApiAvailability } from "../../hooks/useApiAvailability";
import { invalidateModelContext } from "../../hooks/useModelProbeQuery";
import { formatApiError } from "../../lib/apiErrors";
import BPill from "../common/BPill";
import { RouteLeaveGuard } from "../common/RouteLeaveGuard";
import { toastFailure } from "../common/toastError";
import { UnsavedChangesDialog } from "../common/UnsavedChangesDialog";
import { FieldError, useFieldError } from "../el/FieldError";
import InlineError from "../states/InlineError";
import { Button } from "../ui/button";

const CARD_CLASS = "rounded-lg border border-el-divider bg-el-surface";

const FIELD_LABEL_CLASS =
  "mb-1.5 block text-xs font-medium text-el-muted";

const INPUT_CLASS =
  "h-10 w-full rounded-md border border-el-control-border bg-el-canvas px-3 text-[13px] text-el-ink placeholder:text-el-faint focus-ring focus-visible:border-el-focus disabled:opacity-60";

/** Compact card action: mono micro label on the shared outline Button. */
const CARD_ACTION_CLASS = "text-xs font-medium";

/** Valid provider id: lowercase slug, must start alphanumeric. */
const ID_PATTERN = /^[a-z0-9][a-z0-9_-]*$/;

/**
 * A plausible environment-variable NAME (`OLLAMA_API_KEY`), as opposed to a
 * raw secret pasted by mistake (`sk-ant-…`). Values failing this are masked
 * on display and flagged in the form so a real key never sits on screen.
 */
const ENV_NAME_PATTERN = /^[A-Za-z_][A-Za-z0-9_]*$/;

const KEY_WARNING_TEXT = "looks like a raw key — use an env var name";

const CHIP_CLASS =
  "rounded-sm border border-el-divider bg-el-subtle px-1.5 py-px text-micro text-el-secondary";

/** Renders a provider's api_key_env: `$NAME` chip, or a masked raw value. */
function KeyEnvValue({ value }: Readonly<{ value: string | null }>) {
  if (!value) return <span className="text-el-muted">none</span>;
  if (ENV_NAME_PATTERN.test(value)) {
    return <span className={CHIP_CLASS}>${value}</span>;
  }
  return (
    <span className="flex items-center gap-1.5">
      <span className={CHIP_CLASS}>{value.slice(0, 4)}…</span>
      <span className="rounded-sm border border-el-warning/40 bg-el-warning-soft px-1.5 py-px text-micro text-el-warning">
        {KEY_WARNING_TEXT}
      </span>
    </span>
  );
}

interface TypePreset {
  readonly label: string;
  readonly base_url: string;
  readonly api_key_env: string;
}

/** Human labels + per-type sensible defaults for the add-provider form. */
const TYPE_PRESETS: Record<ProviderType, TypePreset> = {
  openai: { label: "OpenAI", base_url: "", api_key_env: "OPENAI_API_KEY" },
  anthropic: { label: "Anthropic", base_url: "", api_key_env: "ANTHROPIC_API_KEY" },
  gh: { label: "GitHub Models", base_url: "", api_key_env: "GITHUB_TOKEN" },
  ollama: { label: "Ollama", base_url: "http://localhost:11434", api_key_env: "" },
  foundry_local: {
    label: "Foundry Local",
    base_url: "http://localhost:5273/v1",
    api_key_env: "",
  },
  custom: { label: "Custom endpoint", base_url: "", api_key_env: "" },
};

const TYPE_ORDER: readonly ProviderType[] = [
  "openai",
  "anthropic",
  "gh",
  "ollama",
  "foundry_local",
  "custom",
];

interface DraftProvider {
  id: string;
  label: string;
  base_url: string;
  api_key_env: string;
  default_model: string;
  enabled: boolean;
}

function isProviderDraftDirty(
  draft: DraftProvider | null,
  initial: DraftProvider | null,
): boolean {
  if (!draft || !initial) return false;
  return (
    draft.id !== initial.id ||
    draft.label !== initial.label ||
    draft.base_url !== initial.base_url ||
    draft.api_key_env !== initial.api_key_env ||
    draft.default_model !== initial.default_model ||
    draft.enabled !== initial.enabled
  );
}

type PendingProviderFormSwitch =
  | { readonly kind: "add"; readonly type: ProviderType }
  | { readonly kind: "edit"; readonly provider: ProviderEndpointConfig };

export interface ProviderPanelProps {
  readonly onDirtyChange?: (dirty: boolean) => void;
  readonly allowNextNavigationRef?: RefObject<boolean>;
}

/** Suggest a unique slug id for a new provider of the given type. */
function suggestId(type: ProviderType, existing: ProviderEndpointConfig[]): string {
  const taken = new Set(existing.map((p) => p.id));
  if (!taken.has(type)) return type;
  let n = 2;
  while (taken.has(`${type}-${n}`)) n += 1;
  return `${type}-${n}`;
}

function draftFor(
  type: ProviderType,
  existing: ProviderEndpointConfig[],
): DraftProvider {
  const preset = TYPE_PRESETS[type];
  return {
    id: suggestId(type, existing),
    label: preset.label,
    base_url: preset.base_url,
    api_key_env: preset.api_key_env,
    default_model: "",
    enabled: true,
  };
}

/** Turn a draft form into the wire-format provider entry. */
function draftToConfig(
  type: ProviderType,
  draft: DraftProvider,
  options: Record<string, unknown> = {},
): ProviderEndpointConfig {
  return {
    id: draft.id.trim(),
    type,
    label: draft.label.trim() || TYPE_PRESETS[type].label,
    base_url: draft.base_url.trim() || null,
    api_key_env: draft.api_key_env.trim() || null,
    default_model: draft.default_model.trim() || null,
    enabled: draft.enabled,
    options,
  };
}

type ProviderSaveAction =
  | { readonly kind: "add"; readonly providerId: string; readonly label: string }
  | { readonly kind: "edit"; readonly providerId: string; readonly label: string }
  | {
      readonly kind: "toggle";
      readonly providerId: string;
      readonly label: string;
      readonly enabled: boolean;
    }
  | { readonly kind: "delete"; readonly providerId: string; readonly label: string };

interface ProviderSaveInput {
  readonly providers: ProviderEndpointConfig[];
  readonly action: ProviderSaveAction;
}

function providerSuccessMessage(action: ProviderSaveAction): string {
  switch (action.kind) {
    case "add":
      return `Added provider ${action.label}.`;
    case "edit":
      return `Saved provider ${action.label}.`;
    case "toggle":
      return `${action.enabled ? "Enabled" : "Disabled"} provider ${action.label}.`;
    case "delete":
      return `Removed provider ${action.label}.`;
  }
}

function providerErrorMessage(action: ProviderSaveAction | undefined): string {
  if (!action) return "Couldn't save provider settings.";
  switch (action.kind) {
    case "add":
      return `Couldn't add provider ${action.label}.`;
    case "edit":
      return `Couldn't save provider ${action.label}.`;
    case "toggle":
      return `Couldn't ${action.enabled ? "enable" : "disable"} provider ${action.label}.`;
    case "delete":
      return `Couldn't remove provider ${action.label}.`;
  }
}

export default function ProviderPanel({
  onDirtyChange,
  allowNextNavigationRef,
}: Readonly<ProviderPanelProps> = {}) {
  const queryClient = useQueryClient();
  const [addType, setAddType] = useState<ProviderType | null>(null);
  const [addDraft, setAddDraft] = useState<DraftProvider | null>(null);
  const [addInitialDraft, setAddInitialDraft] = useState<DraftProvider | null>(null);
  const [addValidationError, setAddValidationError] = useState<string | null>(null);
  const [editId, setEditId] = useState<string | null>(null);
  const [editDraft, setEditDraft] = useState<DraftProvider | null>(null);
  const [editInitialDraft, setEditInitialDraft] = useState<DraftProvider | null>(null);
  const [editValidationError, setEditValidationError] = useState<string | null>(null);
  const [pendingSwitch, setPendingSwitch] =
    useState<PendingProviderFormSwitch | null>(null);
  const editLabelRef = useRef<HTMLInputElement>(null);
  const editButtonRefs = useRef<Record<string, HTMLButtonElement | null>>({});
  const returnFocusToEditIdRef = useRef<string | null>(null);
  const [probeResults, setProbeResults] = useState<Record<string, ProviderProbeResponse>>({});
  const [probeErrors, setProbeErrors] = useState<Record<string, string>>({});
  const [probingIds, setProbingIds] = useState<ReadonlySet<string>>(new Set());
  const [pendingDeleteId, setPendingDeleteId] = useState<string | null>(null);

  const isAddDirty = addType !== null && isProviderDraftDirty(addDraft, addInitialDraft);
  const isEditDirty = editId !== null && isProviderDraftDirty(editDraft, editInitialDraft);
  const isDirty = isAddDirty || isEditDirty;

  useEffect(() => {
    onDirtyChange?.(isDirty);
  }, [isDirty, onDirtyChange]);

  useEffect(() => {
    return () => {
      onDirtyChange?.(false);
    };
  }, [onDirtyChange]);

  const { data, isLoading, error, refetch } = useQuery({
    queryKey: ["provider-settings"],
    queryFn: getProviderSettings,
  });
  // Saving, toggling, deleting and probing all hit the API: disabled while it
  // is unreachable, each pointing at a visible reason.
  const { apiDown, reason: apiDownReason } = useApiAvailability();
  const listHintId = useId();
  const addFormHintId = useId();
  const editFormHintId = useId();
  const addKeyEnvHintId = useId();
  const editKeyEnvHintId = useId();

  const addKeyEnvWarning =
    addDraft &&
    addDraft.api_key_env.trim() !== "" &&
    !ENV_NAME_PATTERN.test(addDraft.api_key_env.trim())
      ? KEY_WARNING_TEXT
      : null;
  const editKeyEnvWarning =
    editDraft &&
    editDraft.api_key_env.trim() !== "" &&
    !ENV_NAME_PATTERN.test(editDraft.api_key_env.trim())
      ? KEY_WARNING_TEXT
      : null;

  const addIdFieldError = useFieldError(addValidationError);
  const addKeyEnvFieldError = useFieldError(addKeyEnvWarning, {
    describedBy: addKeyEnvHintId,
  });
  const editKeyEnvFieldError = useFieldError(editKeyEnvWarning, {
    describedBy: editKeyEnvHintId,
  });
  const editValidationFieldError = useFieldError(editValidationError);

  useEffect(() => {
    if (editId !== null) {
      editLabelRef.current?.focus();
      return;
    }
    const targetId = returnFocusToEditIdRef.current;
    if (targetId !== null) {
      returnFocusToEditIdRef.current = null;
      editButtonRefs.current[targetId]?.focus();
    }
  }, [editId]);

  const saveMutation = useMutation({
    mutationFn: ({ providers }: ProviderSaveInput) =>
      putProviderSettings(providers),
    onSuccess: (fresh: ProviderSettingsResponse, variables: ProviderSaveInput) => {
      queryClient.setQueryData(["provider-settings"], fresh);
      void invalidateModelContext(queryClient);
      if (variables.action.kind === "add") {
        setAddType(null);
        setAddDraft(null);
        setAddInitialDraft(null);
        setAddValidationError(null);
      } else if (variables.action.kind === "edit") {
        returnFocusToEditIdRef.current = variables.action.providerId;
        setEditId(null);
        setEditDraft(null);
        setEditInitialDraft(null);
        setEditValidationError(null);
      }
      toast.success(providerSuccessMessage(variables.action));
    },
    onError: (err) => {
      toastFailure(err);
    },
  });

  const probeMutation = useMutation({
    mutationFn: probeProvider,
    onMutate: (providerId: string) => {
      setProbingIds((current) => new Set(current).add(providerId));
      setProbeErrors((current) => {
        if (!(providerId in current)) return current;
        const next = { ...current };
        delete next[providerId];
        return next;
      });
    },
    onSuccess: (result) => {
      setProbeResults((current) => ({ ...current, [result.provider_id]: result }));
      setProbeErrors((current) => {
        if (!(result.provider_id in current)) return current;
        const next = { ...current };
        delete next[result.provider_id];
        return next;
      });
    },
    onError: (err, providerId) => {
      setProbeResults((current) => {
        if (!(providerId in current)) return current;
        const next = { ...current };
        delete next[providerId];
        return next;
      });
      setProbeErrors((current) => ({
        ...current,
        [providerId]: formatApiError(err),
      }));
      toastFailure(err);
    },
    onSettled: (_result, _err, providerId) => {
      setProbingIds((current) => {
        const next = new Set(current);
        next.delete(providerId);
        return next;
      });
    },
  });

  const providers = data?.providers ?? [];

  const commitOpenAddForm = (type: ProviderType) => {
    const initial = draftFor(type, providers);
    returnFocusToEditIdRef.current = null;
    setAddType(type);
    setAddDraft(initial);
    setAddInitialDraft(initial);
    setAddValidationError(null);
    setEditId(null);
    setEditDraft(null);
    setEditInitialDraft(null);
    setEditValidationError(null);
    saveMutation.reset();
  };

  const commitOpenEditForm = (provider: ProviderEndpointConfig) => {
    const initial: DraftProvider = {
      id: provider.id,
      label: provider.label,
      base_url: provider.base_url ?? "",
      api_key_env: provider.api_key_env ?? "",
      default_model: provider.default_model ?? "",
      enabled: provider.enabled,
    };
    returnFocusToEditIdRef.current = null;
    setAddType(null);
    setAddDraft(null);
    setAddInitialDraft(null);
    setAddValidationError(null);
    setEditId(provider.id);
    setEditDraft(initial);
    setEditInitialDraft(initial);
    setEditValidationError(null);
    setPendingDeleteId(null);
    saveMutation.reset();
  };

  const openAddForm = (type: ProviderType) => {
    if (isDirty) {
      setPendingSwitch({ kind: "add", type });
      return;
    }
    commitOpenAddForm(type);
  };

  const openEditForm = (provider: ProviderEndpointConfig) => {
    if (isDirty) {
      setPendingSwitch({ kind: "edit", provider });
      return;
    }
    commitOpenEditForm(provider);
  };

  const cancelAddForm = () => {
    setAddType(null);
    setAddDraft(null);
    setAddInitialDraft(null);
    setAddValidationError(null);
    saveMutation.reset();
  };

  const cancelEditForm = () => {
    if (editId !== null) {
      returnFocusToEditIdRef.current = editId;
    }
    setEditId(null);
    setEditDraft(null);
    setEditInitialDraft(null);
    setEditValidationError(null);
    saveMutation.reset();
  };

  const updateAddDraft = (patch: Partial<DraftProvider>) => {
    setAddDraft((prev) => (prev ? { ...prev, ...patch } : prev));
  };

  const updateEditDraft = (patch: Partial<DraftProvider>) => {
    setEditDraft((prev) => (prev ? { ...prev, ...patch } : prev));
  };

  const submitAddDraft = () => {
    if (!addType || !addDraft) return;
    const id = addDraft.id.trim();
    if (!ID_PATTERN.test(id)) {
      setAddValidationError(
        "id must be a lowercase slug: letters/digits first, then a-z, 0-9, - or _",
      );
      return;
    }
    if (providers.some((p) => p.id === id)) {
      setAddValidationError(`a provider with id "${id}" already exists`);
      return;
    }
    setAddValidationError(null);
    const config = draftToConfig(addType, addDraft);
    saveMutation.mutate({
      providers: [...providers, config],
      action: { kind: "add", providerId: config.id, label: config.label },
    });
  };

  const submitEditDraft = (provider: ProviderEndpointConfig) => {
    if (!editDraft || editId !== provider.id) return;
    const id = editDraft.id.trim();
    if (!ID_PATTERN.test(id)) {
      setEditValidationError(
        "id must be a lowercase slug: letters/digits first, then a-z, 0-9, - or _",
      );
      return;
    }
    setEditValidationError(null);
    const config = draftToConfig(provider.type, editDraft, provider.options);
    saveMutation.mutate({
      providers: providers.map((p) => (p.id === provider.id ? config : p)),
      action: { kind: "edit", providerId: config.id, label: config.label },
    });
  };

  const toggleEnabled = (provider: ProviderEndpointConfig) => {
    const nextEnabled = !provider.enabled;
    saveMutation.mutate({
      providers: providers.map((p) =>
        p.id === provider.id ? { ...p, enabled: nextEnabled } : p,
      ),
      action: {
        kind: "toggle",
        providerId: provider.id,
        label: provider.label,
        enabled: nextEnabled,
      },
    });
  };

  const deleteProvider = (provider: ProviderEndpointConfig) => {
    saveMutation.mutate({
      providers: providers.filter((p) => p.id !== provider.id),
      action: {
        kind: "delete",
        providerId: provider.id,
        label: provider.label,
      },
    });
    setPendingDeleteId(null);
  };

  const retrySave = () => {
    if (saveMutation.variables) {
      saveMutation.mutate(saveMutation.variables);
    }
  };

  const failedSaveAction = saveMutation.isError
    ? saveMutation.variables?.action
    : undefined;
  const showAddSaveError =
    saveMutation.isError &&
    failedSaveAction?.kind === "add" &&
    addType !== null &&
    addDraft !== null;
  const activeEditErrorId =
    saveMutation.isError &&
    failedSaveAction?.kind === "edit" &&
    editId === failedSaveAction.providerId
      ? failedSaveAction.providerId
      : null;
  const showGridSaveError =
    saveMutation.isError && !showAddSaveError && activeEditErrorId === null;

  return (
    <section aria-label="provider endpoints">
      <div className="mb-8 max-w-3xl">
        <h1 className="font-display text-[36px] font-medium leading-tight text-el-ink">Providers</h1>
        {/* Scope line (§8.2): what this tab controls, in product terms. */}
        <p className="mt-3 max-w-[70ch] text-[14px] leading-6 text-el-muted">
          The endpoints the router can send model requests to. Credentials
          stay in environment variables; this page stores only their names.
        </p>
      </div>

      {error && (
        <InlineError
          message="Couldn't load provider settings."
          error={error}
          onRetry={() => void refetch()}
          className="mb-3"
        />
      )}
      {isLoading && (
        <div className="p-4 text-sm text-el-muted">
          loading providers…
        </div>
      )}
      {apiDown && !error && (
        <p id={listHintId} className="mb-3 text-micro text-el-muted">
          Saving and probing are unavailable: {apiDownReason}
        </p>
      )}

      {showGridSaveError && (
        <InlineError
          message={providerErrorMessage(failedSaveAction)}
          error={saveMutation.error}
          onRetry={retrySave}
          className="mb-3"
        />
      )}

      {/* ─── configured provider cards ─── */}
      {!isLoading && !error && (
        <div className="grid items-start gap-3.5 md:grid-cols-2">
          {providers.length === 0 && (
            <div className={`${CARD_CLASS} p-4 text-sm text-el-muted md:col-span-2`}>
              no provider endpoints configured — add one below
            </div>
          )}
          {providers.map((p) => {
            const isProbingThis = probingIds.has(p.id);
            const isEditingThis = editId === p.id && editDraft !== null;

            if (isEditingThis) {
              const labelFieldId = `edit-provider-${p.id}-label`;
              const baseUrlFieldId = `edit-provider-${p.id}-base-url`;
              const keyEnvFieldId = `edit-provider-${p.id}-key-env`;
              const defaultModelFieldId = `edit-provider-${p.id}-default-model`;

              return (
                <div key={p.id} className={`${CARD_CLASS} px-4 py-3.5`}>
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-el-divider pb-3">
                    <span className="font-display text-[13px] font-semibold text-el-ink">
                      Edit {p.label}
                    </span>
                    <BPill tone="info">{p.type}</BPill>
                  </div>
                  <form
                    className="mt-3 space-y-3"
                    aria-describedby={
                      editValidationFieldError.hasError
                        ? editValidationFieldError.errorId
                        : undefined
                    }
                    onSubmit={(event) => {
                      event.preventDefault();
                      submitEditDraft(p);
                    }}
                  >
                    <div>
                      <label htmlFor={labelFieldId} className={FIELD_LABEL_CLASS}>
                        label
                      </label>
                      <input
                        ref={editLabelRef}
                        id={labelFieldId}
                        value={editDraft.label}
                        onChange={(e) => updateEditDraft({ label: e.target.value })}
                        className={INPUT_CLASS}
                      />
                    </div>
                    <div>
                      <label htmlFor={baseUrlFieldId} className={FIELD_LABEL_CLASS}>
                        base url
                      </label>
                      <input
                        id={baseUrlFieldId}
                        value={editDraft.base_url}
                        onChange={(e) => updateEditDraft({ base_url: e.target.value })}
                        placeholder="(provider default)"
                        className={INPUT_CLASS}
                      />
                    </div>
                    <div>
                      <label htmlFor={keyEnvFieldId} className={FIELD_LABEL_CLASS}>
                        api key env var
                      </label>
                      <input
                        id={keyEnvFieldId}
                        value={editDraft.api_key_env}
                        onChange={(e) => updateEditDraft({ api_key_env: e.target.value })}
                        placeholder="OLLAMA_API_KEY (env var name, not the key)"
                        {...editKeyEnvFieldError.controlProps}
                        className={INPUT_CLASS}
                      />
                      <p id={editKeyEnvHintId} className="mt-1 text-xs text-el-muted">
                        name of the environment variable — the key itself is never
                        stored
                      </p>
                      <FieldError
                        id={editKeyEnvFieldError.errorId}
                        message={editKeyEnvWarning}
                        className="mt-1 text-xs text-el-warning"
                      />
                    </div>
                    <div>
                      <label htmlFor={defaultModelFieldId} className={FIELD_LABEL_CLASS}>
                        default model
                      </label>
                      <input
                        id={defaultModelFieldId}
                        value={editDraft.default_model}
                        onChange={(e) => updateEditDraft({ default_model: e.target.value })}
                        className={INPUT_CLASS}
                      />
                    </div>
                    <div>
                      <label className="flex min-h-9 cursor-pointer items-center gap-2 font-mono text-xs text-el-secondary">
                        <input
                          type="checkbox"
                          checked={editDraft.enabled}
                          onChange={(e) => updateEditDraft({ enabled: e.target.checked })}
                          className="size-4 accent-el-action focus-ring"
                        />
                        enabled
                      </label>
                    </div>

                    <FieldError
                      id={editValidationFieldError.errorId}
                      as="div"
                      message={editValidationError}
                      className="text-sm text-el-danger"
                    />

                    {activeEditErrorId === p.id && (
                      <InlineError
                        message={providerErrorMessage(failedSaveAction)}
                        error={saveMutation.error}
                        onRetry={retrySave}
                      />
                    )}

                    <div className="flex flex-wrap items-center gap-2 border-t border-el-divider pt-3">
                      <Button
                        type="submit"
                        size="sm"
                        aria-describedby={apiDown ? editFormHintId : undefined}
                        disabled={saveMutation.isPending || apiDown}
                        className="font-mono"
                      >
                        {saveMutation.isPending ? "saving…" : "save changes"}
                      </Button>
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        onClick={cancelEditForm}
                        className="font-mono font-normal text-el-secondary"
                      >
                        cancel
                      </Button>
                      {isEditDirty && (
                        <span className="ml-1 text-xs font-semibold text-el-warning">
                          Unsaved changes
                        </span>
                      )}
                      {apiDown && (
                        <p id={editFormHintId} className="text-micro text-el-muted">
                          Saving is unavailable: {apiDownReason}
                        </p>
                      )}
                    </div>
                  </form>
                </div>
              );
            }

            return (
            <div key={p.id} className={`${CARD_CLASS} px-4 py-3.5`}>
              <div className="flex flex-wrap items-center gap-2.5">
                <span className="font-display text-[13px] font-semibold text-el-ink">
                  {p.label}
                </span>
                <BPill tone="info">{p.type}</BPill>
                {!p.enabled && <BPill tone="dim">disabled</BPill>}
                <span className="ml-auto flex items-center gap-2">
                  <Button
                    type="button"
                    variant="outline"
                    size="xs"
                    aria-label={`Probe provider ${p.id}`}
                    aria-busy={isProbingThis || undefined}
                    aria-describedby={apiDown ? listHintId : undefined}
                    disabled={isProbingThis || !p.enabled || apiDown}
                    onClick={() => probeMutation.mutate(p.id)}
                    className={`${CARD_ACTION_CLASS} text-el-secondary`}
                  >
                    {isProbingThis ? "Probing..." : "probe"}
                  </Button>
                  <Button
                    ref={(el) => {
                      if (el) {
                        editButtonRefs.current[p.id] = el;
                      } else {
                        delete editButtonRefs.current[p.id];
                      }
                    }}
                    type="button"
                    variant="outline"
                    size="xs"
                    aria-label={`Edit provider ${p.id}`}
                    disabled={saveMutation.isPending}
                    onClick={() => openEditForm(p)}
                    className={`${CARD_ACTION_CLASS} text-el-secondary`}
                  >
                    edit
                  </Button>
                  <Button
                    type="button"
                    variant="outline"
                    size="xs"
                    role="switch"
                    aria-checked={p.enabled}
                    aria-label={`Toggle provider ${p.id}`}
                    aria-describedby={apiDown ? listHintId : undefined}
                    disabled={saveMutation.isPending || apiDown}
                    onClick={() => toggleEnabled(p)}
                    className={`${CARD_ACTION_CLASS} ${
                      p.enabled
                        ? "border-el-success text-el-success"
                        : "text-el-muted"
                    }`}
                  >
                    {p.enabled ? "on" : "off"}
                  </Button>
                  <Button
                    type="button"
                    variant="outline"
                    size="xs"
                    aria-label={`Delete provider ${p.id}`}
                    aria-describedby={apiDown ? listHintId : undefined}
                    disabled={saveMutation.isPending || apiDown}
                    onClick={() => setPendingDeleteId(p.id)}
                    className={`${CARD_ACTION_CLASS} text-el-secondary hover:border-el-danger hover:text-el-danger`}
                  >
                    delete
                  </Button>
                </span>
              </div>
              <dl className="mt-3 space-y-1.5 font-mono text-micro">
                <div className="flex gap-2">
                  <dt className="w-24 flex-none uppercase tracking-[0.5px] text-el-muted">
                    id
                  </dt>
                  <dd className="truncate text-el-secondary">{p.id}</dd>
                </div>
                <div className="flex gap-2">
                  <dt className="w-24 flex-none uppercase tracking-[0.5px] text-el-muted">
                    base url
                  </dt>
                  <dd className="truncate text-el-secondary">
                    {p.base_url || "(provider default)"}
                  </dd>
                </div>
                <div className="flex items-center gap-2">
                  <dt className="w-24 flex-none uppercase tracking-[0.5px] text-el-muted">
                    key env
                  </dt>
                  <dd>
                    <KeyEnvValue value={p.api_key_env ?? null} />
                  </dd>
                </div>
                <div className="flex gap-2">
                  <dt className="w-24 flex-none uppercase tracking-[0.5px] text-el-muted">
                    default model
                  </dt>
                  <dd className="truncate text-el-secondary">
                    {p.default_model || "—"}
                  </dd>
                </div>
              </dl>
              {probeResults[p.id] && (
                <div
                  className={`mt-3 border-l-2 px-3 py-2 text-xs ${
                    probeResults[p.id]!.status === "available"
                      ? "border-el-success bg-el-surface text-el-success"
                      : "border-el-danger bg-el-surface text-el-danger"
                  }`}
                  role="status"
                >
                  <span className="font-semibold">{probeResults[p.id]!.status}</span>
                  {` · ${probeResults[p.id]!.latency_ms} ms · ${probeResults[p.id]!.discovered_model_count} models`}
                  <span className="mt-1 block text-el-muted">{probeResults[p.id]!.detail}</span>
                </div>
              )}
              {probeErrors[p.id] && (
                <div
                  role="alert"
                  className="mt-3 flex flex-wrap items-center gap-2 border-l-2 border-el-danger bg-el-surface px-3 py-2 text-xs text-el-danger"
                >
                  <span className="min-w-0 flex-1 wrap-break-word">
                    Probe failed: {probeErrors[p.id]}
                  </span>
                  <Button
                    type="button"
                    variant="outline"
                    size="xs"
                    aria-label={`Retry probe for ${p.id}`}
                    aria-describedby={apiDown ? listHintId : undefined}
                    disabled={isProbingThis || !p.enabled || apiDown}
                    onClick={() => probeMutation.mutate(p.id)}
                    className={CARD_ACTION_CLASS}
                  >
                    Retry
                  </Button>
                </div>
              )}
              {pendingDeleteId === p.id && (
                <div className="mt-3 flex flex-wrap items-center gap-2 border-l-2 border-el-danger bg-el-surface px-3 py-2 text-xs text-el-danger" role="alert">
                  <span className="mr-auto">Remove this saved endpoint? Environment variables are unaffected.</span>
                  <Button type="button" variant="ghost" size="xs" className="text-el-muted" onClick={() => setPendingDeleteId(null)}>Cancel</Button>
                  <Button
                    type="button"
                    variant="destructive"
                    size="xs"
                    aria-describedby={apiDown ? listHintId : undefined}
                    disabled={saveMutation.isPending || apiDown}
                    onClick={() => deleteProvider(p)}
                  >
                    Remove provider
                  </Button>
                </div>
              )}
            </div>
            );
          })}
        </div>
      )}

      {/* ─── add provider ─── */}
      <div className="mt-4">
        <div className="mb-2 text-xs font-medium text-el-muted">
          ADD PROVIDER
        </div>
        <div className="flex flex-wrap gap-1.5">
          {TYPE_ORDER.map((type) => (
            <button
              key={type}
              type="button"
              aria-label={`Add ${TYPE_PRESETS[type].label} provider`}
              aria-pressed={addType === type}
              onClick={() => openAddForm(type)}
              className={`min-h-9 rounded-md border px-3 py-1.5 font-mono text-xs transition-colors focus-ring ${
                addType === type
                  ? "border-el-accent-strong bg-el-subtle text-el-ink"
                  : "border-el-control-border bg-el-surface text-el-secondary hover:border-el-faint hover:text-el-ink"
              }`}
            >
              {TYPE_PRESETS[type].label}
            </button>
          ))}
        </div>

        {addType && addDraft && (
          <form
            className={`${CARD_CLASS} mt-3 px-4 py-3.5`}
            onSubmit={(event) => {
              event.preventDefault();
              submitAddDraft();
            }}
          >
            <div className="mb-3 text-xs font-medium text-el-secondary">
              NEW {TYPE_PRESETS[addType].label} ENDPOINT
            </div>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
              <div>
                <label htmlFor="add-provider-id" className={FIELD_LABEL_CLASS}>
                  id (slug)
                </label>
                <input
                  id="add-provider-id"
                  value={addDraft.id}
                  onChange={(e) => updateAddDraft({ id: e.target.value })}
                  required
                  {...addIdFieldError.controlProps}
                  className={INPUT_CLASS}
                />
              </div>
              <div>
                <label htmlFor="add-provider-label" className={FIELD_LABEL_CLASS}>
                  label
                </label>
                <input
                  id="add-provider-label"
                  value={addDraft.label}
                  onChange={(e) => updateAddDraft({ label: e.target.value })}
                  className={INPUT_CLASS}
                />
              </div>
              <div>
                <label htmlFor="add-provider-base-url" className={FIELD_LABEL_CLASS}>
                  base url
                </label>
                <input
                  id="add-provider-base-url"
                  value={addDraft.base_url}
                  onChange={(e) => updateAddDraft({ base_url: e.target.value })}
                  placeholder="(provider default)"
                  className={INPUT_CLASS}
                />
              </div>
              <div>
                <label htmlFor="add-provider-key-env" className={FIELD_LABEL_CLASS}>
                  api key env var
                </label>
                <input
                  id="add-provider-key-env"
                  value={addDraft.api_key_env}
                  onChange={(e) => updateAddDraft({ api_key_env: e.target.value })}
                  placeholder="OLLAMA_API_KEY (env var name, not the key)"
                  {...addKeyEnvFieldError.controlProps}
                  className={INPUT_CLASS}
                />
                <p id={addKeyEnvHintId} className="mt-1 text-xs text-el-muted">
                  name of the environment variable — the key itself is never
                  stored
                </p>
                <FieldError
                  id={addKeyEnvFieldError.errorId}
                  message={addKeyEnvWarning}
                  className="mt-1 text-xs text-el-warning"
                />
              </div>
              <div>
                <label htmlFor="add-provider-default-model" className={FIELD_LABEL_CLASS}>
                  default model
                </label>
                <input
                  id="add-provider-default-model"
                  value={addDraft.default_model}
                  onChange={(e) => updateAddDraft({ default_model: e.target.value })}
                  className={INPUT_CLASS}
                />
              </div>
              <div className="flex items-end pb-1">
                <label className="flex min-h-9 cursor-pointer items-center gap-2 font-mono text-xs text-el-secondary">
                  <input
                    type="checkbox"
                    checked={addDraft.enabled}
                    onChange={(e) => updateAddDraft({ enabled: e.target.checked })}
                    className="size-4 accent-el-action focus-ring"
                  />
                  enabled
                </label>
              </div>
            </div>

            <FieldError
              id={addIdFieldError.errorId}
              as="div"
              message={addValidationError}
              className="mt-3 text-sm text-el-danger"
            />

            {showAddSaveError && (
              <InlineError
                message={providerErrorMessage(failedSaveAction)}
                error={saveMutation.error}
                onRetry={retrySave}
                className="mt-3"
              />
            )}

            <div className="mt-4 flex flex-wrap items-center gap-2">
              <Button
                type="submit"
                size="sm"
                aria-describedby={apiDown ? addFormHintId : undefined}
                disabled={saveMutation.isPending || apiDown}
                className="font-mono"
              >
                {saveMutation.isPending ? "saving…" : "save provider"}
              </Button>
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={cancelAddForm}
                className="font-mono font-normal text-el-secondary"
              >
                cancel
              </Button>
              {isAddDirty && (
                <span className="ml-1 text-xs font-semibold text-el-warning">
                  Unsaved changes
                </span>
              )}
              {apiDown && (
                <p id={addFormHintId} className="text-micro text-el-muted">
                  Saving is unavailable: {apiDownReason}
                </p>
              )}
            </div>
          </form>
        )}
      </div>

      {/* ─── env-configured strip ─── */}
      {data && data.env_configured_providers.length > 0 && (
        <div className="mt-4 border-t border-el-divider-soft pt-2.5 text-xs text-el-muted">
          configured via environment:{" "}
          <span className="text-el-secondary">
            {data.env_configured_providers.join(", ")}
          </span>
        </div>
      )}

      {!onDirtyChange && (
        <RouteLeaveGuard
          isDirty={isDirty}
          description="You have unsaved changes in Providers. Leaving this page will discard them."
          confirmLabel="Discard and leave"
          shouldBlock={() => !allowNextNavigationRef?.current}
        />
      )}

      <UnsavedChangesDialog
        open={pendingSwitch !== null}
        onOpenChange={(open) => {
          if (!open) setPendingSwitch(null);
        }}
        description={
          isEditDirty
            ? `You have unsaved changes to ${
                providers.find((p) => p.id === editId)?.label ?? "this provider"
              }. Switching forms will discard them.`
            : `You have unsaved changes to the new ${
                addType ? TYPE_PRESETS[addType].label : "provider"
              } endpoint. Switching forms will discard them.`
        }
        confirmLabel="Discard and switch"
        onConfirm={() => {
          if (!pendingSwitch) return;
          if (pendingSwitch.kind === "add") {
            commitOpenAddForm(pendingSwitch.type);
          } else {
            commitOpenEditForm(pendingSwitch.provider);
          }
          setPendingSwitch(null);
        }}
      />
    </section>
  );
}
