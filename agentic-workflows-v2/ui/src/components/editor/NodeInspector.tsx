import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
  type RefObject,
} from "react";
import { Trash2 } from "lucide-react";
import type {
  ObserverInfo,
  PersonaInfo,
  ProbedModel,
  ToolInfo,
} from "../../api/types";
import { FieldError, useFieldError } from "../el/FieldError";
import InlineError from "../states/InlineError";
import { Button } from "../ui/button";
import type { RawStep } from "./documentModel";

const FIELD_LABEL_CLASS =
  "mb-1.5 block text-xs font-medium text-el-muted";

// focus-ring: the 2px --el-focus outline replaces the old 50%-tint ring.
const INPUT_CLASS =
  "w-full rounded-md border border-el-control-border bg-el-raised px-3 py-2 text-[13px] text-el-ink placeholder:text-el-muted focus-ring";

const KV_INPUT_CLASS =
  "rounded-md border border-el-control-border bg-el-canvas px-2.5 py-1.5 font-mono text-xs text-el-ink placeholder:text-el-muted focus-ring";

/** Toggle chip (tools / observers): pressed = ink outline on a subtle tint. */
function chipClass(active: boolean): string {
  return `inline-flex min-h-9 items-center rounded-md border px-2 font-mono text-micro transition-colors focus-ring ${
    active
      ? "border-el-ink bg-el-subtle text-el-ink"
      : "border-el-control-border bg-el-canvas text-el-muted hover:bg-el-hover hover:text-el-ink"
  }`;
}

export interface CatalogQueryState<T> {
  items: T[];
  isLoading: boolean;
  isFetching: boolean;
  isError: boolean;
  error: unknown;
  refetch: () => unknown;
}

export interface EditorCatalogs {
  personas: CatalogQueryState<PersonaInfo>;
  tools: CatalogQueryState<ToolInfo>;
  observers: CatalogQueryState<ObserverInfo>;
  models: CatalogQueryState<ProbedModel>;
}

function formatCatalogList(names: string[]): string {
  if (names.length === 0) return "";
  if (names.length === 1) return `the ${names[0]} catalog`;
  if (names.length === 2) return `${names[0]} and ${names[1]} catalogs`;
  return `${names.slice(0, -1).join(", ")}, and ${names[names.length - 1]} catalogs`;
}

function isCatalogPending<T>(catalog: CatalogQueryState<T>): boolean {
  return catalog.isLoading || (catalog.isFetching && catalog.items.length === 0);
}

export interface NodeInspectorProps {
  step: RawStep;
  stepNames: string[];
  catalogs: EditorCatalogs;
  readOnly: boolean;
  onPatch: (patch: RawStep) => void;
  onRenameStep: (newName: string) => void;
  onPatchInput: (inputKey: string, expression: string) => void;
  onRemoveInput: (inputKey: string) => void;
  onRenameInputKey: (oldKey: string, newKey: string, expression: string) => void;
  onPatchOutput: (outputKey: string, value: string) => void;
  onRemoveOutput: (outputKey: string) => void;
  onRenameOutputKey: (oldKey: string, newKey: string, value: string) => void;
  onDelete: () => void;
  onAddDependency: (source: string) => void;
  onRemoveDependency: (source: string) => void;
}

function asString(value: unknown): string {
  return typeof value === "string" ? value : "";
}

function asStringArray(value: unknown): string[] | null {
  if (!Array.isArray(value)) return null;
  return value.filter((item): item is string => typeof item === "string");
}

function mappingEntriesOf(value: unknown): [string, string][] {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    return [];
  }
  return Object.entries(value as Record<string, unknown>).map(([k, v]) => [
    k,
    typeof v === "string"
      ? v
      : v == null
        ? ""
        : typeof v === "object"
          ? JSON.stringify(v)
          : String(v),
  ]);
}

interface KeyValueRow {
  id: number;
  key: string;
  value: string;
  committedKey: string | null;
  error: string | null;
}

interface InPlaceRename {
  from: string;
  to: string;
}

interface KeyValueRowItemProps {
  row: KeyValueRow;
  index: number;
  singularLabel: string;
  keyPlaceholder: string;
  valuePlaceholder: string;
  readOnly: boolean;
  onKeyChange: (rowId: number, nextKey: string) => void;
  onValueChange: (rowId: number, nextValue: string) => void;
  onRemove: (row: KeyValueRow) => void;
}

function KeyValueRowItem({
  row,
  index,
  singularLabel,
  keyPlaceholder,
  valuePlaceholder,
  readOnly,
  onKeyChange,
  onValueChange,
  onRemove,
}: Readonly<KeyValueRowItemProps>) {
  const keyFieldError = useFieldError(row.error);

  return (
    <div>
      <div className="flex items-center gap-2">
        <input
          type="text"
          value={row.key}
          onChange={(event) => onKeyChange(row.id, event.target.value)}
          disabled={readOnly}
          placeholder={keyPlaceholder}
          aria-label={`${singularLabel} key ${index + 1}`}
          {...keyFieldError.controlProps}
          className={`${KV_INPUT_CLASS} w-1/3 min-w-0`}
        />
        <input
          type="text"
          value={row.value}
          onChange={(event) => onValueChange(row.id, event.target.value)}
          disabled={readOnly}
          placeholder={valuePlaceholder}
          aria-label={`${singularLabel} value ${index + 1}`}
          className={`${KV_INPUT_CLASS} min-w-0 flex-1`}
        />
        <button
          type="button"
          onClick={() => onRemove(row)}
          disabled={readOnly}
          aria-label={`Remove ${singularLabel.toLowerCase()} ${row.key.trim() || index + 1}`}
          className="inline-flex h-8 w-8 flex-none items-center justify-center rounded-md text-sm text-el-muted transition-colors hover:bg-el-hover hover:text-el-danger disabled:cursor-not-allowed disabled:opacity-50 focus-ring"
        >
          ×
        </button>
      </div>
      <FieldError
        id={keyFieldError.errorId}
        message={row.error}
        className="mt-1 text-xs text-el-danger"
      />
    </div>
  );
}

interface KeyValueSectionProps {
  stepName: string;
  inPlaceRenameRef: RefObject<InPlaceRename | null>;
  title: string;
  singularLabel: string;
  addLabel: string;
  emptyText: string;
  keyPlaceholder: string;
  valuePlaceholder: string;
  entries: [string, string][];
  readOnly: boolean;
  onSetEntry: (key: string, value: string) => void;
  onRemoveEntry: (key: string) => void;
  onRenameKey: (oldKey: string, newKey: string, value: string) => void;
}

function KeyValueSection({
  stepName,
  inPlaceRenameRef,
  title,
  singularLabel,
  addLabel,
  emptyText,
  keyPlaceholder,
  valuePlaceholder,
  entries,
  readOnly,
  onSetEntry,
  onRemoveEntry,
  onRenameKey,
}: Readonly<KeyValueSectionProps>) {
  const nextRowIdRef = useRef(1);
  const prevStepRef = useRef(stepName);

  const buildRowsFromEntries = (source: [string, string][]): KeyValueRow[] =>
    source.map(([key, value]) => ({
      id: nextRowIdRef.current++,
      key,
      value,
      committedKey: key,
      error: null,
    }));

  const [rows, setRows] = useState<KeyValueRow[]>(() =>
    buildRowsFromEntries(entries)
  );

  useEffect(() => {
    if (prevStepRef.current !== stepName) {
      const prevStepName = prevStepRef.current;
      prevStepRef.current = stepName;
      const isRename =
        inPlaceRenameRef.current?.from === prevStepName &&
        inPlaceRenameRef.current?.to === stepName;
      if (!isRename) {
        setRows(buildRowsFromEntries(entries));
        return;
      }
    }

    setRows((current) => {
      const committed = current.filter((row) => row.committedKey !== null);
      const matches =
        committed.length === entries.length &&
        committed.every(
          (row, idx) =>
            row.committedKey === entries[idx]![0] &&
            row.value === entries[idx]![1]
        );
      if (matches) return current;

      const byCommittedKey = new Map(
        committed.map((row) => [row.committedKey!, row])
      );
      const rebuilt = entries.map(([key, value]) => {
        const existing = byCommittedKey.get(key);
        if (existing) {
          return { ...existing, key, value, error: null };
        }
        return {
          id: nextRowIdRef.current++,
          key,
          value,
          committedKey: key,
          error: null,
        };
      });
      const drafts = current.filter((row) => row.committedKey === null);
      return [...rebuilt, ...drafts];
    });
  }, [stepName, entries, inPlaceRenameRef]);

  const handleAddRow = () => {
    if (readOnly) return;
    setRows((current) => [
      ...current,
      {
        id: nextRowIdRef.current++,
        key: "",
        value: "",
        committedKey: null,
        error: null,
      },
    ]);
  };

  const handleKeyChange = (rowId: number, nextKey: string) => {
    if (readOnly) return;
    const target = rows.find((row) => row.id === rowId);
    if (!target) return;

    const trimmed = nextKey.trim();
    if (!trimmed) {
      setRows((current) =>
        current.map((row) =>
          row.id === rowId
            ? { ...row, key: nextKey, error: `${singularLabel} key cannot be blank.` }
            : row
        )
      );
      return;
    }

    const duplicate = rows.some(
      (other) =>
        other.id !== rowId &&
        (other.committedKey === trimmed || other.key.trim() === trimmed)
    );
    if (duplicate) {
      setRows((current) =>
        current.map((row) =>
          row.id === rowId
            ? {
                ...row,
                key: nextKey,
                error: `Duplicate ${singularLabel.toLowerCase()} key "${trimmed}".`,
              }
            : row
        )
      );
      return;
    }

    const previousCommittedKey = target.committedKey;
    const currentValue = target.value;
    setRows((current) =>
      current.map((row) =>
        row.id === rowId
          ? { ...row, key: nextKey, committedKey: trimmed, error: null }
          : row
      )
    );

    if (previousCommittedKey === null) {
      onSetEntry(trimmed, currentValue);
    } else if (previousCommittedKey !== trimmed) {
      onRenameKey(previousCommittedKey, trimmed, currentValue);
    }
  };

  const handleValueChange = (rowId: number, nextValue: string) => {
    if (readOnly) return;
    const target = rows.find((row) => row.id === rowId);
    if (!target) return;

    setRows((current) =>
      current.map((row) =>
        row.id === rowId ? { ...row, value: nextValue } : row
      )
    );

    if (target.committedKey !== null) {
      onSetEntry(target.committedKey, nextValue);
    }
  };

  const handleRemoveRow = (row: KeyValueRow) => {
    if (readOnly) return;
    setRows((current) => current.filter((item) => item.id !== row.id));
    if (row.committedKey !== null) {
      onRemoveEntry(row.committedKey);
    }
  };

  return (
    <div className="col-span-2 rounded-md border border-el-divider bg-el-surface p-3">
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs font-medium text-el-ink">{title}</span>
        <button
          type="button"
          onClick={handleAddRow}
          disabled={readOnly}
          className="inline-flex min-h-8 items-center rounded-md border border-el-control-border bg-el-raised px-2 py-1 text-xs font-medium text-el-info transition-colors hover:bg-el-hover disabled:cursor-not-allowed disabled:opacity-50 focus-ring"
        >
          {addLabel}
        </button>
      </div>
      {rows.length === 0 ? (
        <p className="mt-2 text-xs text-el-muted">{emptyText}</p>
      ) : (
        <div className="mt-2.5 space-y-2">
          {rows.map((row, index) => (
            <KeyValueRowItem
              key={row.id}
              row={row}
              index={index}
              singularLabel={singularLabel}
              keyPlaceholder={keyPlaceholder}
              valuePlaceholder={valuePlaceholder}
              readOnly={readOnly}
              onKeyChange={handleKeyChange}
              onValueChange={handleValueChange}
              onRemove={handleRemoveRow}
            />
          ))}
        </div>
      )}
    </div>
  );
}

function modelParamsOf(step: RawStep): Record<string, unknown> {
  const params = step.model_params;
  return typeof params === "object" && params !== null
    ? (params as Record<string, unknown>)
    : {};
}

/**
 * Editable per-node configuration: agent, persona, model + sampling params,
 * tools, observers, dependencies, and flow control. Every edit patches the
 * raw workflow document via `onPatch`; nothing is persisted until the page
 * saves the document.
 */
export default function NodeInspector({
  step,
  stepNames,
  catalogs,
  readOnly,
  onPatch,
  onRenameStep,
  onPatchInput,
  onRemoveInput,
  onRenameInputKey,
  onPatchOutput,
  onRemoveOutput,
  onRenameOutputKey,
  onDelete,
  onAddDependency,
  onRemoveDependency,
}: Readonly<NodeInspectorProps>) {
  const name = asString(step.name);
  const [nameDraft, setNameDraft] = useState(name);
  const [nameError, setNameError] = useState<string | null>(null);
  const nameFieldError = useFieldError(nameError);
  const lastCommittedNameRef = useRef(name);
  const inPlaceRenameRef = useRef<InPlaceRename | null>(null);

  useEffect(() => {
    if (name !== lastCommittedNameRef.current) {
      lastCommittedNameRef.current = name;
      setNameDraft(name);
      setNameError(null);
    }
    inPlaceRenameRef.current = null;
  }, [name]);

  const personas = catalogs.personas.items;
  const tools = catalogs.tools.items;
  const observers = catalogs.observers.items;
  const models = catalogs.models.items;

  const personasPending = isCatalogPending(catalogs.personas);
  const toolsPending = isCatalogPending(catalogs.tools);
  const observersPending = isCatalogPending(catalogs.observers);
  const modelsPending = isCatalogPending(catalogs.models);

  const toolsUnavailable = toolsPending || catalogs.tools.isError;
  const observersUnavailable = observersPending || catalogs.observers.isError;

  const failedCatalogs = useMemo(() => {
    const entries: Array<{
      label: string;
      query: CatalogQueryState<unknown>;
    }> = [
      { label: "personas", query: catalogs.personas },
      { label: "tools", query: catalogs.tools },
      { label: "observers", query: catalogs.observers },
      { label: "models", query: catalogs.models },
    ];
    return entries.filter((entry) => entry.query.isError);
  }, [
    catalogs.personas,
    catalogs.tools,
    catalogs.observers,
    catalogs.models,
  ]);

  const handleRetryFailedCatalogs = () => {
    for (const entry of failedCatalogs) {
      void entry.query.refetch();
    }
  };

  const dependsOn = useMemo(() => asStringArray(step.depends_on) ?? [], [step]);
  const inputEntries = useMemo(() => mappingEntriesOf(step.inputs), [step]);
  const outputEntries = useMemo(() => mappingEntriesOf(step.outputs), [step]);
  const explicitTools = asStringArray(step.tools);
  const explicitObservers = asStringArray(step.observers);
  const params = modelParamsOf(step);
  const persona = asString(step.persona);
  const selectedPersona = personas.find((p) => p.id === persona) ?? null;
  const hasMissingSavedPersona = Boolean(persona) && !selectedPersona;

  const extraSavedTools = useMemo(() => {
    if (!explicitTools || toolsPending) return [];
    const known = new Set(tools.map((tool) => tool.name));
    return explicitTools.filter((id) => !known.has(id));
  }, [explicitTools, tools, toolsPending]);

  const extraSavedObservers = useMemo(() => {
    if (!explicitObservers || observersPending) return [];
    const known = new Set(observers.map((observer) => observer.id));
    return explicitObservers.filter((id) => !known.has(id));
  }, [explicitObservers, observers, observersPending]);

  const disableToolsCustomize =
    readOnly || (explicitTools === null && toolsUnavailable);
  const disableObserversCustomize =
    readOnly || (explicitObservers === null && observersUnavailable);

  const availableDeps = stepNames.filter(
    (candidate) => candidate !== name && !dependsOn.includes(candidate)
  );

  const validateProposedName = (rawValue: string): string | null => {
    const trimmed = rawValue.trim();
    if (!trimmed) return "Step name cannot be blank.";
    if (trimmed !== name && stepNames.includes(trimmed)) {
      return `A step named "${trimmed}" already exists.`;
    }
    return null;
  };

  const handleNameChange = (nextValue: string) => {
    setNameDraft(nextValue);
    setNameError(validateProposedName(nextValue));
  };

  const commitNameDraft = () => {
    if (readOnly) return;
    const error = validateProposedName(nameDraft);
    if (error) {
      setNameError(error);
      return;
    }
    const trimmed = nameDraft.trim();
    setNameError(null);
    if (trimmed !== name) {
      lastCommittedNameRef.current = trimmed;
      inPlaceRenameRef.current = { from: name, to: trimmed };
      setNameDraft(trimmed);
      onRenameStep(trimmed);
    } else if (nameDraft !== name) {
      setNameDraft(name);
    }
  };

  const handleNameBlur = () => {
    commitNameDraft();
  };

  const handleNameKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === "Enter") {
      event.preventDefault();
      commitNameDraft();
    } else if (event.key === "Escape") {
      setNameDraft(name);
      setNameError(null);
    }
  };

  const patchModelParams = (key: string, raw: string) => {
    const next = { ...params };
    if (raw === "") {
      delete next[key];
    } else {
      next[key] = key === "max_tokens" ? Number.parseInt(raw, 10) : Number(raw);
    }
    onPatch({
      model_params: Object.keys(next).length > 0 ? next : undefined,
    });
  };

  const toggleListEntry = (
    field: "tools" | "observers",
    current: string[] | null,
    entry: string
  ) => {
    const list = current ?? [];
    const next = list.includes(entry)
      ? list.filter((item) => item !== entry)
      : [...list, entry];
    onPatch({ [field]: next });
  };

  return (
    <div className="rounded-md border border-el-divider bg-el-canvas p-4">
      <div className="space-y-3">
        <div>
          <label className={FIELD_LABEL_CLASS} htmlFor="step-name-input">
            Step name
          </label>
          <div className="flex items-center gap-2">
            <input
              id="step-name-input"
              type="text"
              value={nameDraft}
              onChange={(event) => handleNameChange(event.target.value)}
              onBlur={handleNameBlur}
              onKeyDown={handleNameKeyDown}
              disabled={readOnly}
              {...nameFieldError.controlProps}
              className={`${INPUT_CLASS} flex-1 font-mono`}
            />
            <Button
              type="button"
              variant="ghost"
              size="icon"
              onClick={onDelete}
              disabled={readOnly}
              aria-label={`Delete step ${name}`}
              className="size-9 flex-none text-el-danger hover:text-el-danger"
            >
              <Trash2 aria-hidden="true" />
            </Button>
          </div>
          <FieldError
            id={nameFieldError.errorId}
            message={nameError}
            className="mt-1 text-xs text-el-danger"
          />
        </div>
        <div>
          <label className={FIELD_LABEL_CLASS} htmlFor="step-description-input">
            Step description
          </label>
          <input
            id="step-description-input"
            type="text"
            value={asString(step.description)}
            onChange={(event) =>
              onPatch({ description: event.target.value || undefined })
            }
            disabled={readOnly}
            placeholder="step description"
            className={INPUT_CLASS}
          />
        </div>
      </div>

      {failedCatalogs.length > 0 && (
        <InlineError
          data-testid="catalog-load-error"
          message={`Couldn't load ${formatCatalogList(
            failedCatalogs.map((entry) => entry.label)
          )}.`}
          error={failedCatalogs[0]!.query.error}
          onRetry={handleRetryFailedCatalogs}
          className="mt-4"
        />
      )}

      <div className="mt-4 grid grid-cols-2 gap-x-4 gap-y-3.5">
        {/* agent + model */}
        <div>
          <label className={FIELD_LABEL_CLASS} htmlFor={`agent-${name}`}>
            Agent (tierN_role)
          </label>
          <input
            id={`agent-${name}`}
            type="text"
            value={asString(step.agent)}
            onChange={(event) => onPatch({ agent: event.target.value })}
            disabled={readOnly}
            className={INPUT_CLASS}
          />
        </div>
        <div>
          <label className={FIELD_LABEL_CLASS} htmlFor={`model-${name}`}>
            Model override
          </label>
          <input
            id={`model-${name}`}
            type="text"
            value={asString(step.model_override) || asString(step.model)}
            onChange={(event) =>
              onPatch({
                model: event.target.value || undefined,
                model_override: undefined,
              })
            }
            disabled={readOnly}
            placeholder="tier default"
            list={`models-${name}`}
            className={INPUT_CLASS}
          />
          <datalist id={`models-${name}`}>
            {models.map((model) => (
              <option key={model.id} value={model.id} />
            ))}
          </datalist>
          {modelsPending ? (
            <p className="mt-1 text-xs text-el-muted">
              Loading model suggestions…
            </p>
          ) : catalogs.models.isError ? (
            <p className="mt-1 text-xs text-el-muted">
              Model suggestions unavailable
            </p>
          ) : null}
        </div>

        {/* persona */}
        <div className="col-span-2">
          <label className={FIELD_LABEL_CLASS} htmlFor={`persona-${name}`}>
            Persona
          </label>
          <select
            id={`persona-${name}`}
            value={persona}
            onChange={(event) =>
              onPatch({ persona: event.target.value || undefined })
            }
            disabled={readOnly}
            className={INPUT_CLASS}
          >
            <option value="">role default (from agent name)</option>
            {hasMissingSavedPersona && (
              <option value={persona}>
                {personasPending
                  ? `${persona} (saved, loading catalog…)`
                  : catalogs.personas.isError
                    ? `${persona} (saved, catalog unavailable)`
                    : `${persona} (saved, not in catalog)`}
              </option>
            )}
            {personas.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name} — {p.role}
              </option>
            ))}
          </select>
          {selectedPersona ? (
            <p className="mt-1.5 font-mono text-micro leading-relaxed text-el-muted">
              {selectedPersona.description}
            </p>
          ) : personasPending ? (
            <p className="mt-1.5 text-xs text-el-muted">
              {hasMissingSavedPersona
                ? "Loading personas catalog… Saved selection preserved."
                : "Loading personas…"}
            </p>
          ) : catalogs.personas.isError ? (
            <p className="mt-1.5 text-xs text-el-muted">
              {hasMissingSavedPersona
                ? "Saved selection preserved while persona catalog is unavailable."
                : "Persona catalog unavailable."}
            </p>
          ) : null}
        </div>

        {/* sampling params */}
        <div className="col-span-2 grid grid-cols-3 gap-x-3">
          <div>
            <label className={FIELD_LABEL_CLASS} htmlFor={`temperature-${name}`}>
              Temperature
            </label>
            <input
              id={`temperature-${name}`}
              type="number"
              min={0}
              max={2}
              step={0.1}
              value={typeof params.temperature === "number" ? params.temperature : ""}
              onChange={(event) => patchModelParams("temperature", event.target.value)}
              disabled={readOnly}
              placeholder="0.0"
              className={INPUT_CLASS}
            />
          </div>
          <div>
            <label className={FIELD_LABEL_CLASS} htmlFor={`top-p-${name}`}>
              Top P
            </label>
            <input
              id={`top-p-${name}`}
              type="number"
              min={0}
              max={1}
              step={0.05}
              value={typeof params.top_p === "number" ? params.top_p : ""}
              onChange={(event) => patchModelParams("top_p", event.target.value)}
              disabled={readOnly}
              placeholder="default"
              className={INPUT_CLASS}
            />
          </div>
          <div>
            <label className={FIELD_LABEL_CLASS} htmlFor={`max-tokens-${name}`}>
              Max tokens
            </label>
            <input
              id={`max-tokens-${name}`}
              type="number"
              min={1}
              step={1}
              value={typeof params.max_tokens === "number" ? params.max_tokens : ""}
              onChange={(event) => patchModelParams("max_tokens", event.target.value)}
              disabled={readOnly}
              placeholder="default"
              className={INPUT_CLASS}
            />
          </div>
        </div>

        {/* tools */}
        <div className="col-span-2">
          <div className="flex items-center justify-between">
            <span className={FIELD_LABEL_CLASS}>Tools</span>
            <label
              className={`flex min-h-9 items-center gap-1.5 text-xs text-el-muted ${
                disableToolsCustomize ? "cursor-not-allowed opacity-60" : ""
              }`}
            >
              <input
                type="checkbox"
                checked={explicitTools !== null}
                onChange={(event) => {
                  if (event.target.checked && toolsUnavailable) return;
                  onPatch({ tools: event.target.checked ? [] : undefined });
                }}
                disabled={disableToolsCustomize}
              />
              customize (off = tier defaults){" "}
              <span className="sr-only">for tools</span>
            </label>
          </div>
          {toolsPending ? (
            <p className="mt-1 text-xs text-el-muted">Loading tools…</p>
          ) : catalogs.tools.isError ? (
            <p className="mt-1 text-xs text-el-muted">
              {explicitTools === null
                ? "Unavailable until tools catalog loads."
                : "Tools catalog unavailable. Saved selections are shown below."}
            </p>
          ) : null}
          {explicitTools !== null && (
            <div className="mt-1.5 flex flex-wrap gap-1.5">
              {tools.map((tool) => {
                const active = explicitTools.includes(tool.name);
                return (
                  <button
                    key={tool.name}
                    type="button"
                    onClick={() => toggleListEntry("tools", explicitTools, tool.name)}
                    disabled={readOnly}
                    aria-pressed={active}
                    title={tool.description}
                    className={chipClass(active)}
                  >
                    {tool.name}
                  </button>
                );
              })}
              {extraSavedTools.map((toolId) => (
                <button
                  key={toolId}
                  type="button"
                  onClick={() => toggleListEntry("tools", explicitTools, toolId)}
                  disabled={readOnly}
                  aria-pressed={true}
                  title="Saved tool (not in loaded catalog)"
                  className={chipClass(true)}
                >
                  {toolId}
                </button>
              ))}
            </div>
          )}
        </div>

        {/* observers */}
        <div className="col-span-2">
          <div className="flex items-center justify-between">
            <span className={FIELD_LABEL_CLASS}>Observers</span>
            <label
              className={`flex min-h-9 items-center gap-1.5 text-xs text-el-muted ${
                disableObserversCustomize ? "cursor-not-allowed opacity-60" : ""
              }`}
            >
              <input
                type="checkbox"
                checked={explicitObservers !== null}
                onChange={(event) => {
                  if (event.target.checked && observersUnavailable) return;
                  onPatch({
                    observers: event.target.checked
                      ? observers.map((o) => o.id)
                      : undefined,
                  });
                }}
                disabled={disableObserversCustomize}
              />
              customize (off = all channels){" "}
              <span className="sr-only">for observers</span>
            </label>
          </div>
          {observersPending ? (
            <p className="mt-1 text-xs text-el-muted">Loading observers…</p>
          ) : catalogs.observers.isError ? (
            <p className="mt-1 text-xs text-el-muted">
              {explicitObservers === null
                ? "Unavailable until observers catalog loads."
                : "Observers catalog unavailable. Saved selections are shown below."}
            </p>
          ) : null}
          {explicitObservers !== null && (
            <div className="mt-1.5 flex flex-wrap gap-1.5">
              {observers.map((observer) => {
                const active = explicitObservers.includes(observer.id);
                return (
                  <button
                    key={observer.id}
                    type="button"
                    onClick={() =>
                      toggleListEntry("observers", explicitObservers, observer.id)
                    }
                    disabled={readOnly}
                    aria-pressed={active}
                    title={observer.description}
                    className={chipClass(active)}
                  >
                    {observer.id}
                  </button>
                );
              })}
              {extraSavedObservers.map((observerId) => (
                <button
                  key={observerId}
                  type="button"
                  onClick={() =>
                    toggleListEntry("observers", explicitObservers, observerId)
                  }
                  disabled={readOnly}
                  aria-pressed={true}
                  title="Saved observer (not in loaded catalog)"
                  className={chipClass(true)}
                >
                  {observerId}
                </button>
              ))}
            </div>
          )}
        </div>

        {/* dependencies */}
        <div className="col-span-2">
          <span className={FIELD_LABEL_CLASS}>Depends on</span>
          <div className="mt-1 flex flex-wrap items-center gap-1.5">
            {dependsOn.length === 0 && (
              <span className="text-xs text-el-muted">
                entry step — no dependencies
              </span>
            )}
            {dependsOn.map((dep) => (
              <span
                key={dep}
                className="inline-flex items-center gap-1 rounded-md border border-el-divider bg-el-subtle py-[3px] pl-1.5 font-mono text-micro text-el-ink"
              >
                {dep}
                {/* Visually compact, but a 36px square hit area. */}
                <button
                  type="button"
                  onClick={() => onRemoveDependency(dep)}
                  disabled={readOnly}
                  aria-label={`Remove dependency ${dep}`}
                  className="relative inline-flex h-5 w-5 items-center justify-center rounded-sm text-el-muted transition-colors after:absolute after:-inset-2 hover:text-el-danger focus-ring"
                >
                  ×
                </button>
              </span>
            ))}
            {availableDeps.length > 0 && (
              <select
                value=""
                onChange={(event) => {
                  if (event.target.value) onAddDependency(event.target.value);
                }}
                disabled={readOnly}
                aria-label="Add dependency"
                className="rounded-md border border-el-control-border bg-el-raised px-1.5 py-1 text-xs text-el-secondary focus-ring"
              >
                <option value="">+ add dependency</option>
                {availableDeps.map((candidate) => (
                  <option key={candidate} value={candidate}>
                    {candidate}
                  </option>
                ))}
              </select>
            )}
          </div>
        </div>

        {/* inputs & outputs */}
        <KeyValueSection
          stepName={name}
          inPlaceRenameRef={inPlaceRenameRef}
          title="Inputs"
          singularLabel="Input"
          addLabel="+ add input"
          emptyText="No inputs defined."
          keyPlaceholder="input_key"
          valuePlaceholder="${steps.prev.outputs.result}"
          entries={inputEntries}
          readOnly={readOnly}
          onSetEntry={onPatchInput}
          onRemoveEntry={onRemoveInput}
          onRenameKey={onRenameInputKey}
        />
        <KeyValueSection
          stepName={name}
          inPlaceRenameRef={inPlaceRenameRef}
          title="Outputs"
          singularLabel="Output"
          addLabel="+ add output"
          emptyText="No outputs defined."
          keyPlaceholder="output_key"
          valuePlaceholder="context_key"
          entries={outputEntries}
          readOnly={readOnly}
          onSetEntry={onPatchOutput}
          onRemoveEntry={onRemoveOutput}
          onRenameKey={onRenameOutputKey}
        />

        {/* flow control */}
        <div>
          <label className={FIELD_LABEL_CLASS} htmlFor={`when-${name}`}>
            When · conditional
          </label>
          <input
            id={`when-${name}`}
            type="text"
            value={asString(step.when)}
            onChange={(event) => onPatch({ when: event.target.value || undefined })}
            disabled={readOnly}
            placeholder="always"
            className={INPUT_CLASS}
          />
        </div>
        <div>
          <label className={FIELD_LABEL_CLASS} htmlFor={`prompt-file-${name}`}>
            Prompt file
          </label>
          <input
            id={`prompt-file-${name}`}
            type="text"
            value={asString(step.prompt_file)}
            onChange={(event) =>
              onPatch({ prompt_file: event.target.value || undefined })
            }
            disabled={readOnly}
            placeholder="role default"
            className={INPUT_CLASS}
          />
        </div>
      </div>
    </div>
  );
}
