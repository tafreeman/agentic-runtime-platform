import { useMemo, useState } from "react";
import type { ModelProbeResponse } from "../../../api/types";
import {
  FREE_OR_LOCAL,
  groupProbeByProvider,
  priceLabelOf,
} from "./probeGrouping";

export function useProbeFilter(probe: ModelProbeResponse | undefined) {
  const [search, setSearch] = useState("");
  const [freeOnly, setFreeOnly] = useState(false);

  const term = search.trim().toLowerCase();
  const searchActive = term !== "";
  const totalCount = probe?.models.length ?? 0;

  // Older probe responses carry no price labels at all; the toggle is disabled
  // then, and a stale "on" state is ignored rather than hiding every model.
  const hasPriceLabels = useMemo(
    () => (probe?.models ?? []).some((model) => model.price_label !== undefined),
    [probe],
  );
  const priceFilterActive = freeOnly && hasPriceLabels;

  const filteredModels = useMemo(() => {
    const priced = priceFilterActive
      ? (probe?.models ?? []).filter((model) =>
          FREE_OR_LOCAL.has(priceLabelOf(model)),
        )
      : (probe?.models ?? []);
    if (term === "") return priced;
    return priced.filter(
      (model) =>
        model.id.toLowerCase().includes(term) ||
        model.provider.toLowerCase().includes(term),
    );
  }, [probe, term, priceFilterActive]);

  const allProviderNames = useMemo(
    () =>
      Array.from(
        new Set([
          ...(probe?.available_providers ?? []),
          ...(probe?.unavailable_providers ?? []),
          ...(probe?.models.map((model) => model.provider) ?? []),
        ]),
      ),
    [probe],
  );

  const allProviderGroups = useMemo(
    () =>
      groupProbeByProvider(
        probe?.models ?? [],
        probe?.available_providers ?? [],
        allProviderNames,
      ),
    [allProviderNames, probe],
  );

  const matchingProviderNames = useMemo(
    () =>
      searchActive
        ? allProviderNames.filter((provider) =>
            provider.toLowerCase().includes(term),
          )
        : allProviderNames,
    [allProviderNames, searchActive, term],
  );

  const providerGroups = useMemo(() => {
    const groups = groupProbeByProvider(
      filteredModels,
      probe?.available_providers ?? [],
      matchingProviderNames,
    );
    // A price filter can empty a provider; drop it rather than list it as
    // "not detected", which would read as a missing key.
    return priceFilterActive
      ? groups.filter((group) => group.models.length > 0)
      : groups;
  }, [filteredModels, matchingProviderNames, priceFilterActive, probe]);

  const toggleFreeOnly = () => setFreeOnly((on) => !on);

  const clearFilters = () => {
    setSearch("");
    setFreeOnly(false);
  };

  return {
    search,
    setSearch,
    searchActive,
    totalCount,
    hasPriceLabels,
    priceFilterActive,
    toggleFreeOnly,
    clearFilters,
    filteredCount: filteredModels.length,
    allProviderGroups,
    providerGroups,
  };
}
