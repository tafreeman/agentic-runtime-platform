import type {
  ExecutionProfileRequest,
  ModelPack,
  ModelPackRef,
  ProbedModel,
} from "../../../api/types";
import InlineError from "../../states/InlineError";
import {
  CARD_CLASS,
  CONTROL_CLASS,
  FIELD_LABEL_CLASS,
  probedModelLabel,
} from "./shared";

interface ModelSelectionSectionProps {
  workflowName: string;
  modelPackKey: string;
  onModelPackKeyChange: (key: string) => void;
  modelPacks: ModelPack[];
  activeModelPack?: ModelPackRef | null;
  modelPacksLoading: boolean;
  modelPacksIsError: boolean;
  modelPacksError: unknown;
  onRetryModelPacks: () => void;
  modelOverride: string;
  onModelOverrideChange: (override: string) => void;
  modelOptions: ProbedModel[];
  modelsLoading: boolean;
  modelsIsError: boolean;
  modelsError: unknown;
  onRetryModels: () => void;
  runtime: ExecutionProfileRequest["runtime"];
  onRuntimeChange: (runtime: ExecutionProfileRequest["runtime"]) => void;
  rubricId: string;
  onRubricIdChange: (rubricId: string) => void;
}

export function ModelSelectionSection({
  workflowName,
  modelPackKey,
  onModelPackKeyChange,
  modelPacks,
  activeModelPack,
  modelPacksLoading,
  modelPacksIsError,
  modelPacksError,
  onRetryModelPacks,
  modelOverride,
  onModelOverrideChange,
  modelOptions,
  modelsLoading,
  modelsIsError,
  modelsError,
  onRetryModels,
  runtime,
  onRuntimeChange,
  rubricId,
  onRubricIdChange,
}: Readonly<ModelSelectionSectionProps>) {
  return (
    <>
      <div
        data-testid="model-pack-config"
        className={`p-3 ${CARD_CLASS}`}
      >
        <label className="block text-xs font-semibold text-el-secondary">
          Model pack
          <select
            aria-label="Model pack"
            data-testid="model-pack-select"
            value={modelPackKey}
            onChange={(event) => onModelPackKeyChange(event.target.value)}
            disabled={modelPacksLoading}
            className="focus-ring mt-2 w-full rounded-md border border-el-control-border bg-el-raised px-3 py-2 text-[13px] font-normal text-el-ink disabled:opacity-60"
          >
            <option value="">
              {modelPacksLoading
                ? "Loading model packs..."
                : "Automatic · run → workflow → global → defaults"}
            </option>
            {modelPacks
              .filter((pack) => !pack.archived)
              .map((pack) => {
                const isGlobal =
                  activeModelPack != null &&
                  activeModelPack.id === pack.id &&
                  activeModelPack.version === pack.version;
                return (
                  <option
                    key={`${pack.id}@${pack.version}`}
                    value={`${pack.id}@${pack.version}`}
                  >
                    {pack.name} · {pack.id}@{pack.version}
                    {isGlobal ? " · global" : ""}
                  </option>
                );
              })}
          </select>
        </label>
        <p className="mt-2 text-micro leading-5 text-el-muted">
          Selects an immutable routing policy for this run. A direct model
          override below has higher precedence and is recorded separately.
        </p>
        {modelPacksIsError ? (
          <InlineError
            className="mt-2"
            message="Couldn't load model packs."
            error={modelPacksError}
            onRetry={onRetryModelPacks}
          />
        ) : null}
      </div>

      <div
        data-testid="model-override-config"
        className={`p-3 ${CARD_CLASS}`}
      >
        <label className={`block ${FIELD_LABEL_CLASS}`}>
          Model override
          <select
            aria-label="Model override"
            data-testid="model-override-select"
            value={modelOverride}
            onChange={(event) => onModelOverrideChange(event.target.value)}
            disabled={modelsLoading}
            className={`mt-1 w-full normal-case tracking-normal ${CONTROL_CLASS}`}
          >
            <option value="">
              {modelsLoading
                ? "loading models..."
                : "tier default (no override)"}
            </option>
            {modelOptions.map((model) => (
              <option key={model.id} value={model.id}>
                {probedModelLabel(model)}
              </option>
            ))}
          </select>
        </label>
        {modelsIsError ? (
          <InlineError
            className="mt-2"
            message="Couldn't load models."
            error={modelsError}
            onRetry={onRetryModels}
          />
        ) : null}
      </div>

      <div className="grid grid-cols-2 gap-2">
        <div data-testid="runtime-config" className={`min-w-0 p-3 ${CARD_CLASS}`}>
          <label className={`block ${FIELD_LABEL_CLASS}`}>
            Runtime
            <select
              value={runtime}
              onChange={(event) =>
                onRuntimeChange(
                  event.target.value as ExecutionProfileRequest["runtime"]
                )
              }
              className={`mt-1 w-full min-w-0 normal-case tracking-normal ${CONTROL_CLASS}`}
            >
              <option value="subprocess">subprocess</option>
              <option value="docker">docker</option>
            </select>
          </label>
        </div>

        <div data-testid="rubric-config" className={`min-w-0 p-3 ${CARD_CLASS}`}>
          <label className={`block ${FIELD_LABEL_CLASS}`}>
            Rubric ID
            <input
              value={rubricId}
              onChange={(event) => onRubricIdChange(event.target.value)}
              placeholder={`${workflowName}_default`}
              className={`mt-1 w-full min-w-0 normal-case tracking-normal ${CONTROL_CLASS}`}
            />
          </label>
        </div>
      </div>
    </>
  );
}
