import type { ModelVerification } from "../../../lib/modelVerification";
import ProbedModelRow from "./ProbedModelRow";
import {
  type ProbeProviderGroup,
  type ProbeStatusTone,
  providerStatusText,
  providerStatusTone,
} from "./probeGrouping";

const STATUS_FILL_CLASS: Record<ProbeStatusTone, string> = {
  success: "bg-el-success",
  warning: "bg-el-warning",
  danger: "bg-el-danger",
};

/** Provider status → token classes (status text always accompanies color). */
const STATUS_TEXT_CLASS: Record<ProbeStatusTone, string> = {
  success: "text-el-success",
  warning: "text-el-warning",
  danger: "text-el-danger",
};

interface ProviderAccordionRowProps {
  provider: ProbeProviderGroup;
  borderedTop: boolean;
  isOpen: boolean;
  searchActive: boolean;
  placeholderMode: boolean;
  defaultModelIds: ReadonlySet<string>;
  verifications: Readonly<Record<string, ModelVerification>>;
  loadBusy: boolean;
  loadingModelId: string | undefined;
  apiDown: boolean;
  apiDownHintId: string;
  onToggle: (providerName: string, nextOpen: boolean) => void;
  onLoadInLmStudio: (modelId: string) => void;
  onOpenInPlayground: (modelId: string) => void;
}

export default function ProviderAccordionRow({
  provider,
  borderedTop,
  isOpen,
  searchActive,
  placeholderMode,
  defaultModelIds,
  verifications,
  loadBusy,
  loadingModelId,
  apiDown,
  apiDownHintId,
  onToggle,
  onLoadInLmStudio,
  onOpenInPlayground,
}: Readonly<ProviderAccordionRowProps>) {
  // In no-LLM mode every tier is routed to the placeholder model,
  // so a green "ready"/key-present status is misleading — show a
  // neutral/amber "placeholder" instead.
  const tone = providerStatusTone(placeholderMode, provider);
  const statusText = providerStatusText(placeholderMode, provider, "row");

  return (
    <div className={borderedTop ? "border-t border-el-divider-soft" : ""}>
      {/* Inset ring: the list container clips overflow. */}
      <button
        type="button"
        data-testid={`provider-row-${provider.name}`}
        onClick={() => onToggle(provider.name, !(isOpen && !searchActive))}
        aria-expanded={isOpen}
        className="flex min-h-11 w-full items-center gap-3 px-4 py-2.5 text-left font-mono text-xs transition-colors hover:bg-el-subtle focus-ring-inset"
      >
        <span aria-hidden="true" className="w-2.5 flex-none text-micro text-el-muted">
          {isOpen ? "▾" : "▸"}
        </span>
        <span className="flex-1 font-medium text-el-ink">{provider.name}</span>
        <span
          className={`flex items-center gap-1.5 text-micro ${STATUS_TEXT_CLASS[tone]}`}
        >
          <span
            aria-hidden="true"
            className={`h-1.5 w-1.5 rounded-full ${STATUS_FILL_CLASS[tone]}`}
          />
          {statusText}
        </span>
        <span className="w-20 flex-none text-right text-micro text-el-muted">
          {provider.models.length} model
          {provider.models.length === 1 ? "" : "s"}
        </span>
      </button>
      {isOpen && (
        <div className="bg-el-canvas py-1 pl-10 pr-4">
          {provider.models.map((model) => (
            <ProbedModelRow
              key={model.id}
              model={model}
              isDefault={defaultModelIds.has(model.id)}
              verification={verifications[model.id] ?? null}
              loadBusy={loadBusy}
              loading={loadBusy && loadingModelId === model.id}
              apiDown={apiDown}
              apiDownHintId={apiDownHintId}
              onLoadInLmStudio={onLoadInLmStudio}
              onOpenInPlayground={onOpenInPlayground}
            />
          ))}
        </div>
      )}
    </div>
  );
}
