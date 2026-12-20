import StatusBadge from "../../common/StatusBadge";
import {
  type ProbeProviderGroup,
  type ProbeStatusTone,
  providerStatusText,
  providerStatusTone,
} from "./probeGrouping";

const BADGE_STATUS: Record<ProbeStatusTone, "passed" | "failed" | "review"> = {
  success: "passed",
  danger: "failed",
  warning: "review",
};

interface ProviderCardGridProps {
  groups: readonly ProbeProviderGroup[];
  placeholderMode: boolean;
}

export default function ProviderCardGrid({
  groups,
  placeholderMode,
}: Readonly<ProviderCardGridProps>) {
  return (
    <div
      data-testid="provider-card-grid"
      className="mb-6 divide-y divide-el-divider-soft border-y border-el-divider"
    >
      {groups.map((provider) => {
        const tone = providerStatusTone(placeholderMode, provider);
        const statusText = providerStatusText(placeholderMode, provider, "card");
        return (
          <article
            key={provider.name}
            data-testid={`provider-card-${provider.name}`}
            className="grid min-h-14 grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 gap-y-1 py-3 sm:grid-cols-[minmax(0,1fr)_1fr_1fr]"
          >
            <h3 className="truncate font-sans text-sm font-semibold text-el-ink">
              {provider.name}
            </h3>
            <p className="text-xs tabular-nums text-el-muted">
              {provider.models.length} detected model
              {provider.models.length === 1 ? "" : "s"}
            </p>
            <StatusBadge status={BADGE_STATUS[tone]} label={statusText} />
          </article>
        );
      })}
    </div>
  );
}
