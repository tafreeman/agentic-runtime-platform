import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useId, useMemo, useState } from "react";
import { loadLmStudioModel } from "../../api/client";
import type { ModelProbeResponse } from "../../api/types";
import { useApiAvailability } from "../../hooks/useApiAvailability";
import { describeApiError } from "../../lib/apiErrors";
import {
  loadVerifications,
  type ModelVerification,
} from "../../lib/modelVerification";
import InlineError from "../states/InlineError";
import { Button } from "../ui/button";
import ProbeFilterToolbar from "./probe-list/ProbeFilterToolbar";
import ProviderAccordionRow from "./probe-list/ProviderAccordionRow";
import ProviderCardGrid from "./probe-list/ProviderCardGrid";
import { useProbeFilter } from "./probe-list/useProbeFilter";

// PROVIDER BACKENDS section of the model router — the full probed catalog
// grouped by provider, with substring search, per-model badges (tier /
// capability / cloud / running / playground-verified), and a per-model
// "chat" action that deep-links into the playground tab.

const SECTION_LABEL = "text-xs font-medium text-el-muted";

interface ProviderProbeListProps {
  probe: ModelProbeResponse | undefined;
  probing: boolean;
  probeError: Error | null;
  /** Retry a failed catalog probe (e.g. invalidateModelContext). */
  onRetryProbe?: () => void;
  /** Deep-link a model into the playground (/playground?model=…). */
  onOpenInPlayground: (modelId: string) => void;
}

export default function ProviderProbeList({
  probe,
  probing,
  probeError,
  onRetryProbe,
  onOpenInPlayground,
}: Readonly<ProviderProbeListProps>) {
  const queryClient = useQueryClient();
  const { apiDown, reason: apiDownReason } = useApiAvailability();
  const apiDownHintId = useId();
  const [openProvider, setOpenProvider] = useState<string | null>(null);
  // Verified-outcome registry, read once per mount — the finder tab unmounts
  // on a tab switch, so playground results are fresh whenever it returns.
  const [verifications] = useState<Readonly<Record<string, ModelVerification>>>(
    () => loadVerifications(),
  );
  const loadMutation = useMutation({
    mutationFn: (modelId: string) => loadLmStudioModel(modelId),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["model-probe"] });
    },
  });

  const beginLmStudioLoad = (modelId: string) => {
    loadMutation.reset();
    loadMutation.mutate(modelId);
  };

  const {
    search,
    setSearch,
    searchActive,
    totalCount,
    hasPriceLabels,
    priceFilterActive,
    toggleFreeOnly,
    clearFilters,
    filteredCount,
    allProviderGroups,
    providerGroups,
  } = useProbeFilter(probe);

  const placeholderMode = probe?.no_llm_mode ?? false;
  // Suppress the "default" marker in no-LLM mode: the tier defaults are
  // bypassed for the placeholder model.
  const defaultModelIds = useMemo<ReadonlySet<string>>(() => {
    if (!probe || probe.no_llm_mode) return new Set();
    return new Set(Object.values(probe.tier_defaults));
  }, [probe]);

  // An unreachable API is already announced by the shell banner, so a failed
  // probe then gets a quiet note (the last probe stays visible) instead of a
  // second alert.
  const probeErrorInfo = probeError ? describeApiError(probeError) : null;
  const showEmptyFiltered =
    Boolean(probe) &&
    (searchActive || priceFilterActive) &&
    providerGroups.length === 0;

  return (
    <div>
      <div
        className={`${SECTION_LABEL} mb-3 flex flex-wrap items-center gap-x-2 gap-y-1`}
      >
        <span>PROVIDER BACKENDS · PROBE</span>
        {probe && (
          <>
            {/* "keyed" is deliberate copy: this is env-key detection, not a
                liveness check — the playground is the real prober. */}
            <span
              className="text-el-muted"
              title="providers with credentials configured — not a liveness check"
            >
              {probe.models.length} models · {probe.available_providers.length}{" "}
              providers keyed
            </span>
            <span
              data-testid="probe-mode"
              className={`rounded-sm border px-1.5 py-px tracking-[0.3px] ${
                probe.no_llm_mode
                  ? "border-el-warning bg-el-warning-soft text-el-warning"
                  : "border-el-success bg-el-success-soft text-el-success"
              }`}
            >
              {probe.no_llm_mode ? "no-LLM mode" : "LLM mode"}
            </span>
          </>
        )}
      </div>

      {probeError && probeErrorInfo?.unreachable && (
        <p
          data-testid="probe-error-note"
          className="mb-3 text-xs text-el-muted"
        >
          probe unavailable — {probeErrorInfo.summary}
          {probe ? " Showing the last probe." : ""}
        </p>
      )}
      {probeError && !probeErrorInfo?.unreachable && (
        <InlineError
          message="Couldn't probe provider models."
          error={probeError}
          onRetry={onRetryProbe}
          className="mb-3"
        />
      )}

      {loadMutation.error && (
        <InlineError
          message="Couldn't load LM Studio model."
          error={loadMutation.error}
          onRetry={
            loadMutation.variables
              ? () => beginLmStudioLoad(loadMutation.variables!)
              : undefined
          }
          className="mb-3"
        />
      )}

      {probe && apiDown && (
        <p id={apiDownHintId} className="mb-3 text-xs text-el-muted">
          Loading models is unavailable: {apiDownReason}
        </p>
      )}

      {probe && (
        <ProviderCardGrid
          groups={allProviderGroups}
          placeholderMode={placeholderMode}
        />
      )}

      {probe && (
        <ProbeFilterToolbar
          search={search}
          onSearchChange={setSearch}
          hasPriceLabels={hasPriceLabels}
          priceFilterActive={priceFilterActive}
          onToggleFreeOnly={toggleFreeOnly}
          filteredCount={filteredCount}
          totalCount={totalCount}
        />
      )}

      <div className="overflow-hidden rounded-lg border border-el-divider bg-el-surface">
        {!probe && probing && (
          <div className="space-y-px">
            {["sk-prov-0", "sk-prov-1", "sk-prov-2"].map((k) => (
              <div key={k} className="px-4 py-3">
                <div className="h-4 w-full animate-pulse rounded-sm bg-el-hover" />
              </div>
            ))}
          </div>
        )}
        {probe && probe.available_providers.length === 0 && !searchActive && (
          <div className="p-6 font-mono text-xs text-el-muted">
            no providers have credentials configured
          </div>
        )}
        {showEmptyFiltered && (
          <div className="flex flex-wrap items-center justify-between gap-3 p-6 font-mono text-xs text-el-muted">
            <span>
              {searchActive ? (
                <>no models match &ldquo;{search.trim()}&rdquo;</>
              ) : (
                "no free or local models in this catalog"
              )}
            </span>
            <Button
              type="button"
              variant="outline"
              size="xs"
              onClick={clearFilters}
              className="font-sans text-xs font-medium text-el-secondary"
            >
              Clear filters
            </Button>
          </div>
        )}
        {providerGroups.map((provider, index) => (
          <ProviderAccordionRow
            key={provider.name}
            provider={provider}
            borderedTop={index > 0}
            isOpen={searchActive || openProvider === provider.name}
            searchActive={searchActive}
            placeholderMode={placeholderMode}
            defaultModelIds={defaultModelIds}
            verifications={verifications}
            loadBusy={loadMutation.isPending}
            loadingModelId={loadMutation.variables}
            apiDown={apiDown}
            apiDownHintId={apiDownHintId}
            onToggle={(name, nextOpen) => setOpenProvider(nextOpen ? name : null)}
            onLoadInLmStudio={beginLmStudioLoad}
            onOpenInPlayground={onOpenInPlayground}
          />
        ))}
      </div>
    </div>
  );
}
