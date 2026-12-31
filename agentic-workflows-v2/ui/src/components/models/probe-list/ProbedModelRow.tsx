import type { PriceLabel, ProbedModel } from "../../../api/types";
import type { ModelVerification } from "../../../lib/modelVerification";
import { priceLabelOf, probeTierClass } from "./probeGrouping";

/** Small tag (tier / capability / cloud): 2px radius, 11px floor. */
const TAG = "flex-none rounded-sm border px-1.5 py-px font-mono text-micro";
/**
 * Dense row action: 28px visual, >=36px hit area via a centred ::after
 * (rows are min-h-10, so neighbouring rows' targets never overlap).
 */
const ROW_ACTION =
  "relative flex-none rounded-sm border border-el-control-border px-2 py-0.5 text-xs text-el-secondary transition-colors hover:bg-el-hover hover:text-el-ink focus-ring after:absolute after:top-1/2 after:left-1/2 after:size-full after:min-h-9 after:min-w-9 after:-translate-x-1/2 after:-translate-y-1/2 disabled:opacity-50";

/** Price pill: 11px floor, 2px radius, one line. */
const PRICE_PILL =
  "flex-none whitespace-nowrap rounded-sm border px-1.5 text-micro font-medium";
const PRICE_PILL_TEXT: Record<PriceLabel, string> = {
  local: "Local",
  free: "Free",
  paid: "Paid",
  unknown: "Price unknown",
};
const PRICE_PILL_CLASS: Record<PriceLabel, string> = {
  local: "border-transparent bg-el-success-soft text-el-success",
  free: "border-transparent bg-el-success-soft text-el-success",
  paid: "border-transparent bg-el-subtle text-el-secondary",
  unknown: "border-dashed border-el-divider text-el-muted",
};

function PriceLabelPill({ model }: Readonly<{ model: ProbedModel }>) {
  const label = priceLabelOf(model);
  const text = PRICE_PILL_TEXT[label];
  const reason = model.price_reason;
  return (
    <span
      className={`${PRICE_PILL} ${PRICE_PILL_CLASS[label]}`}
      title={reason ? `${text}: ${reason}` : text}
    >
      {text}
      {reason ? <span className="sr-only">: {reason}</span> : null}
    </span>
  );
}

function VerificationBadge({
  verification,
}: Readonly<{ verification: ModelVerification | null }>) {
  if (verification?.status === "ok") {
    return (
      <span
        className="flex-none font-mono text-micro text-el-success"
        title={`playground-verified ${verification.at}`}
      >
        ✓ ok
      </span>
    );
  }
  if (verification?.status === "error") {
    return (
      <span
        className="flex-none font-mono text-micro text-el-danger"
        title={verification.message ?? `playground probe failed ${verification.at}`}
      >
        ✗ failed
      </span>
    );
  }
  return null;
}

function ModelStateTags({
  model,
  isDefault,
}: Readonly<{ model: ProbedModel; isDefault: boolean }>) {
  return (
    <>
      {model.capabilities
        ?.filter((cap) => cap !== "completion")
        .map((cap) => (
          <span
            key={cap}
            className={`${TAG} border-el-divider uppercase tracking-[0.3px] text-el-muted`}
          >
            {cap}
          </span>
        ))}
      {model.cloud && (
        <span className={`${TAG} border-el-plum text-el-plum`}>cloud</span>
      )}
      {model.running && (
        <span
          className="flex flex-none items-center gap-1 font-mono text-micro text-el-success"
          title="loaded in memory"
        >
          <span
            aria-hidden="true"
            className="h-1.5 w-1.5 rounded-full bg-el-success"
          />
          running
        </span>
      )}
      {isDefault && (
        <span className="flex-none font-mono text-micro text-el-accent-strong">
          default
        </span>
      )}
      {!model.available && (
        <span className="flex-none font-mono text-micro text-el-danger">
          no keys
        </span>
      )}
    </>
  );
}

interface ProbedModelRowProps {
  model: ProbedModel;
  isDefault: boolean;
  verification: ModelVerification | null;
  loadBusy: boolean;
  loading: boolean;
  /** API unreachable: loading a model is an API mutation, so it is disabled. */
  apiDown: boolean;
  /** id of the visible "API unreachable" reason the disabled load refers to. */
  apiDownHintId: string;
  onLoadInLmStudio: (modelId: string) => void;
  onOpenInPlayground: (modelId: string) => void;
}

export default function ProbedModelRow({
  model,
  isDefault,
  verification,
  loadBusy,
  loading,
  apiDown,
  apiDownHintId,
  onLoadInLmStudio,
  onOpenInPlayground,
}: Readonly<ProbedModelRowProps>) {
  const canLoad =
    model.provider === "lmstudio" && model.available && !model.running;
  return (
    <div className="flex min-h-10 items-center gap-2.5 border-b border-el-divider-soft py-1 last:border-b-0">
      <span className={`${TAG} ${probeTierClass(model.tier)}`}>
        T{model.tier}
      </span>
      <span
        title={model.id}
        className="flex-1 truncate text-xs text-el-secondary"
      >
        {model.id}
      </span>
      <PriceLabelPill model={model} />
      <ModelStateTags model={model} isDefault={isDefault} />
      <VerificationBadge verification={verification} />
      {canLoad && (
        <button
          type="button"
          aria-label={`Load ${model.id} in LM Studio`}
          aria-busy={loading}
          aria-describedby={apiDown ? apiDownHintId : undefined}
          disabled={loadBusy || apiDown}
          onClick={() => onLoadInLmStudio(model.id)}
          className={`${ROW_ACTION} ${loadBusy ? "disabled:cursor-wait" : "disabled:cursor-not-allowed"}`}
        >
          {loading ? "loading…" : "load"}
        </button>
      )}
      <button
        type="button"
        aria-label={`Chat with ${model.id} in playground`}
        data-testid={`open-in-playground-${model.id}`}
        onClick={() => onOpenInPlayground(model.id)}
        className={ROW_ACTION}
      >
        chat
      </button>
    </div>
  );
}
