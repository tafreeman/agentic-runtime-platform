import type { PriceLabel, ProbedModel } from "../../../api/types";

export type ProbeStatusTone = "success" | "warning" | "danger";

export interface ProbeProviderGroup {
  readonly name: string;
  readonly available: boolean;
  readonly models: ProbedModel[];
}

/** Labels that cost nothing to run: the "Free and local only" filter keeps these. */
export const FREE_OR_LOCAL: ReadonlySet<PriceLabel> = new Set<PriceLabel>([
  "local",
  "free",
]);

/** A model without a price label (older probe responses) is unknown, never free. */
export function priceLabelOf(model: ProbedModel): PriceLabel {
  return model.price_label ?? "unknown";
}

/**
 * Placeholder mode or no models → warning; missing credentials → danger;
 * keyed with models → success.
 */
export function providerStatusTone(
  placeholderMode: boolean,
  group: ProbeProviderGroup,
): ProbeStatusTone {
  if (placeholderMode) return "warning";
  if (!group.available) return "danger";
  if (group.models.length === 0) return "warning";
  return "success";
}

/** Status text paired with color for either the summary card or accordion row. */
export function providerStatusText(
  placeholderMode: boolean,
  group: ProbeProviderGroup,
  variant: "card" | "row",
): string {
  if (placeholderMode) return "placeholder";
  if (!group.available) return variant === "card" ? "needs key" : "no keys";
  if (group.models.length === 0) return "not detected";
  return variant === "card" ? "configured" : "ready";
}

/** Group models by provider — available (keyed) providers first. */
export function groupProbeByProvider(
  models: readonly ProbedModel[],
  availableProviders: readonly string[],
  providerNames: readonly string[] = [],
): ProbeProviderGroup[] {
  const available = new Set(availableProviders);
  const byName = new Map<string, ProbedModel[]>();
  for (const provider of providerNames) {
    if (provider) byName.set(provider, []);
  }
  for (const model of models) {
    const bucket = byName.get(model.provider);
    if (bucket) bucket.push(model);
    else byName.set(model.provider, [model]);
  }
  return Array.from(byName.entries())
    .map(([name, list]) => ({
      name,
      available: available.has(name),
      models: list
        .slice()
        .sort((a, b) => a.tier - b.tier || a.id.localeCompare(b.id)),
    }))
    .sort(
      (a, b) =>
        Number(b.available) - Number(a.available) ||
        b.models.length - a.models.length ||
        a.name.localeCompare(b.name),
    );
}

/** Capability-tier mark: T0–T2 tier-low, T3 tier-mid, T4/T5 tier-high. */
export function probeTierClass(tier: number): string {
  if (tier >= 4) return "border-el-tier-high text-el-tier-high";
  if (tier === 3) return "border-el-tier-mid text-el-tier-mid";
  return "border-el-tier-low text-el-tier-low";
}
