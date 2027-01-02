import { useEffect, useMemo, useRef, useState } from "react";
import { Cpu } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { Link, Navigate, useLocation, useSearchParams } from "react-router-dom";
import BTopBar from "../components/layout/BTopBar";
import { UnsavedChangesDialog } from "../components/common/UnsavedChangesDialog";
import InlineError from "../components/states/InlineError";
import { hasActiveHardwareOverride } from "../components/models/HardwareOverrideForm";
import ModelContextRescanButton from "../components/models/ModelContextRescanButton";
import ModelPacksPanel from "../components/models/ModelPacksPanel";
import TierBoard from "../components/settings/TierBoard";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "../components/ui/tabs";
import { getHardwareOverride, getModelRecommendations } from "../api/client";
import { useModelContextRescan } from "../hooks/useModelProbeQuery";
import { formatAccelerators } from "../lib/hardwareFormatters";
import type {
  ModelCandidate,
  ModelSortField,
  ModelTaskCategory,
} from "../api/types";

const CATEGORIES: Array<ModelTaskCategory | "all"> = [
  "all",
  "general",
  "swe",
  "biomed",
  "physics",
  "math",
  "vision",
];

const SORTS: ModelSortField[] = [
  "downloads",
  "release_date",
  "likes",
  "forks",
  "fit",
];

// ---------------------------------------------------------------------------
// Capability tiers — derived purely from each candidate's fit score so the
// section reflects real recommendation data (no mutation backend exists for
// hand-assigning models to tiers).
// ---------------------------------------------------------------------------

interface CapabilityTier {
  readonly key: string;
  readonly letter: string;
  readonly label: string;
  readonly desc: string;
  /** Text color for the band letter (text-safe token). */
  readonly textClass: string;
  /** Border color for the band's model chips (decorative; letter carries it). */
  readonly borderClass: string;
  readonly match: (model: ModelCandidate) => boolean;
}

const CAPABILITY_TIERS: readonly CapabilityTier[] = [
  {
    key: "s",
    letter: "S",
    label: "headroom",
    desc: "fits with budget to spare",
    textClass: "text-el-success",
    borderClass: "border-el-success",
    match: (m) => m.runnable && m.fit_score >= 80,
  },
  {
    key: "a",
    letter: "A",
    label: "comfortable",
    desc: "runs on this machine",
    textClass: "text-el-info",
    borderClass: "border-el-info",
    match: (m) => m.runnable && m.fit_score >= 60 && m.fit_score < 80,
  },
  {
    key: "b",
    letter: "B",
    label: "workable",
    desc: "runs with trade-offs",
    textClass: "text-el-warning",
    borderClass: "border-el-warning",
    match: (m) => m.runnable && m.fit_score < 60,
  },
  {
    key: "c",
    letter: "C",
    label: "tight",
    desc: "exceeds detected budget",
    textClass: "text-el-danger",
    borderClass: "border-el-danger",
    match: (m) => !m.runnable,
  },
];

const CARD_CLASS = "rounded-lg border border-el-divider bg-el-surface";
const SELECT_CLASS =
  "h-10 rounded-md border border-el-control-border bg-el-raised px-3 text-[13px] text-el-ink focus-ring focus-visible:border-el-focus";
/** >=36x36px centred ::after hit area for visually compact controls. */
const HIT_AREA =
  "relative after:absolute after:top-1/2 after:left-1/2 after:size-full after:min-h-9 after:min-w-9 after:-translate-x-1/2 after:-translate-y-1/2";

/** Sub-views of the model router page. */
type ModelRouterTab = "finder" | "tiers" | "packs";

const MODEL_TABS: readonly ModelRouterTab[] = ["finder", "tiers", "packs"];

export default function ModelFinderPage() {
  const [searchParams] = useSearchParams();
  const requestedTab = searchParams.get("tab");

  // Backward-compatible redirects for legacy `/models?tab=*` bookmarks.
  if (requestedTab === "providers") {
    return <Navigate to="/settings?tab=providers" replace />;
  }
  if (requestedTab === "hardware") {
    return <Navigate to="/settings?tab=hardware" replace />;
  }
  if (requestedTab === "playground") {
    const model = searchParams.get("model");
    const target = model
      ? `/playground?model=${encodeURIComponent(model)}`
      : "/playground";
    return <Navigate to={target} replace />;
  }

  return <ModelFinderContent />;
}

function ModelFinderContent() {
  const location = useLocation();
  const [searchParams, setSearchParams] = useSearchParams();
  const requestedTab = searchParams.get("tab") as ModelRouterTab | null;
  const tab: ModelRouterTab =
    requestedTab && MODEL_TABS.includes(requestedTab) ? requestedTab : "finder";

  const [category, setCategory] = useState<ModelTaskCategory | "all">("all");
  const [sortBy, setSortBy] = useState<ModelSortField>("downloads");
  const [packsDirty, setPacksDirty] = useState(false);
  const [tiersDirty, setTiersDirty] = useState(false);
  const [pendingTab, setPendingTab] = useState<ModelRouterTab | null>(null);
  const allowTabLeaveRef = useRef(false);

  useEffect(() => {
    allowTabLeaveRef.current = false;
  }, [location.key]);

  const commitOpenTab = (next: ModelRouterTab) => {
    setSearchParams((prev) => {
      const params = new URLSearchParams(prev);
      if (next === "finder") {
        params.delete("tab");
      } else {
        params.set("tab", next);
      }
      return params;
    });
  };

  const openTab = (next: ModelRouterTab) => {
    if (next === tab) return;
    if ((tab === "packs" && packsDirty) || (tab === "tiers" && tiersDirty)) {
      setPendingTab(next);
      return;
    }
    commitOpenTab(next);
  };
  const {
    data,
    isLoading,
    isFetching: refreshing,
    error,
    refetch,
  } = useQuery({
    queryKey: ["model-recommendations", category, sortBy],
    queryFn: () => getModelRecommendations(category, sortBy),
  });

  const { data: hardwareOverrideResponse } = useQuery({
    queryKey: ["hardware-override"],
    queryFn: getHardwareOverride,
  });
  const overrideActive = hasActiveHardwareOverride(
    hardwareOverrideResponse?.override,
  );

  // No profile (still loading, or the API is down) renders "—", never a
  // fabricated "0 GB" / "0 threads" / "CPU only" reading.
  const profile = data?.profile;
  const ramText = profile ? `${profile.ram_gb} GB usable memory` : "—";
  const threadsText = profile ? `${profile.cpu_cores_logical} threads` : "—";
  const cpuLabel = profile?.cpu_name ?? (isLoading ? "detecting CPU" : "—");

  const acceleratorText = useMemo(() => {
    if (!data?.profile) return null;
    return formatAccelerators(data.profile.accelerators);
  }, [data]);

  const models = useMemo(() => data?.models ?? [], [data]);

  // Fit bands: keep the full cards only where models exist — on capable
  // hardware the scorer is bimodal (everything lands in S), so empty A/B/C
  // bands collapse to one compact line each instead of noisy empty boxes.
  const tierBuckets = useMemo(
    () =>
      CAPABILITY_TIERS.map((tier) => ({
        tier,
        tierModels: models.filter(tier.match),
      })),
    [models],
  );
  const populatedBuckets = tierBuckets.filter((b) => b.tierModels.length > 0);
  const emptyBuckets = tierBuckets.filter((b) => b.tierModels.length === 0);
  const runnableCount = models.filter((m) => m.runnable).length;
  const headroomCount =
    tierBuckets.find((b) => b.tier.key === "s")?.tierModels.length ?? 0;
  const allFitWithHeadroom =
    !isLoading && runnableCount > 0 && headroomCount === runnableCount;

  const { busy, rescan } = useModelContextRescan(refreshing);

  return (
    <div className="flex h-full flex-col">
      <BTopBar path="model router">
        {/* A read, not a mutation: stays available as the retry while the
            API is down. */}
        <ModelContextRescanButton
          busy={busy}
          onRescan={rescan}
          ariaLabel="Rescan model recommendations"
        />
      </BTopBar>

      <Tabs
        value={tab}
        onValueChange={(value) => openTab(value as ModelRouterTab)}
        className="min-h-0 flex-1 gap-0"
      >
        <TabsList variant="page" aria-label="Model router sections">
          <TabsTrigger value="finder" variant="page">
            Models
          </TabsTrigger>
          <TabsTrigger value="tiers" variant="page">
            Tiers
          </TabsTrigger>
          <TabsTrigger value="packs" variant="page">
            Packs
          </TabsTrigger>
        </TabsList>

        <TabsContent value="tiers" variant="page">
          <TierBoard
            onDirtyChange={setTiersDirty}
            allowNextNavigationRef={allowTabLeaveRef}
          />
        </TabsContent>
        <TabsContent value="packs" variant="page">
          <ModelPacksPanel
            onDirtyChange={setPacksDirty}
            allowNextNavigationRef={allowTabLeaveRef}
          />
        </TabsContent>
        <TabsContent value="finder" variant="page">
          <div className="flex flex-col gap-5">
            <div className="flex flex-wrap items-end justify-between gap-3">
              <div>
                <h1 className="font-display text-[36px] font-medium leading-tight text-el-ink">
                  Model catalog
                </h1>
                {/* Scope line (§8.2): what this tab controls, in product terms. */}
                <p className="mt-3 max-w-[70ch] text-[14px] leading-6 text-el-muted">
                  Ranks local models by how well they fit this machine's
                  hardware. Browsing here doesn't change routing; tiers and
                  packs do.
                </p>
              </div>
              <div className="flex flex-wrap gap-2">
                <select
                  value={category}
                  onChange={(event) =>
                    setCategory(event.target.value as ModelTaskCategory | "all")
                  }
                  className={SELECT_CLASS}
                  aria-label="Model category"
                >
                  {CATEGORIES.map((item) => (
                    <option key={item} value={item}>
                      {item}
                    </option>
                  ))}
                </select>
                <select
                  value={sortBy}
                  onChange={(event) =>
                    setSortBy(event.target.value as ModelSortField)
                  }
                  className={SELECT_CLASS}
                  aria-label="Sort models by"
                >
                  {SORTS.map((item) => (
                    <option key={item} value={item}>
                      sort: {item.replace("_", " ")}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            {error && (
              <InlineError
                message="Couldn't load model recommendations."
                error={error}
                onRetry={() => void refetch()}
              />
            )}

            {/* Single-line hardware summary linking directly to Settings → Hardware */}
            <div
              data-testid="hardware-summary-strip"
              className={`flex flex-wrap items-center justify-between gap-2 rounded-lg border px-4 py-2.5 ${
                overrideActive
                  ? "border-el-info/40 bg-el-info-soft"
                  : "border-el-divider bg-el-surface"
              }`}
            >
              <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[13px] text-el-ink">
                <Cpu
                  aria-hidden="true"
                  className={`size-4 flex-none ${
                    overrideActive ? "text-el-info" : "text-el-muted"
                  }`}
                />
                {overrideActive ? (
                  <span className="inline-flex items-center gap-1.5 font-medium text-el-info">
                    <span
                      aria-hidden="true"
                      className="inline-block size-2 flex-none rounded-full bg-el-info"
                    />
                    Custom hardware override
                  </span>
                ) : (
                  <span>Detected hardware</span>
                )}
                <span aria-hidden="true" className="text-el-muted">
                  ·
                </span>
                <span>{ramText}</span>
                <span aria-hidden="true" className="text-el-muted">
                  ·
                </span>
                <span>{threadsText}</span>
                <span aria-hidden="true" className="text-el-muted">
                  ·
                </span>
                <span>{cpuLabel}</span>
                {acceleratorText && (
                  <>
                    <span aria-hidden="true" className="text-el-muted">
                      ·
                    </span>
                    <span>{acceleratorText}</span>
                  </>
                )}
              </div>
              <Link
                to="/settings?tab=hardware"
                className={`${HIT_AREA} rounded-sm text-xs font-medium underline underline-offset-4 transition-colors hover:text-el-ink focus-ring ${
                  overrideActive ? "text-el-info" : "text-el-secondary"
                }`}
              >
                {overrideActive
                  ? "Manage override in Settings"
                  : "Edit hardware in Settings"}
              </Link>
            </div>

            {/* ─── FIT GROUPS ─── (memory-fit buckets — not the router's T0–T5
                capability tiers, so they are not called "tiers" here) */}
            <div>
              <div className="mb-3 flex flex-wrap items-baseline gap-x-3 gap-y-1">
                <h2 className="m-0 font-sans text-[15px] font-semibold text-el-ink">
                  Fit for this machine
                </h2>
                <span className="text-xs text-el-muted">
                  Grouped by memory headroom, ranked by fit
                </span>
              </div>
              {isLoading && (
                <div className="grid gap-3.5 md:grid-cols-2">
                  {CAPABILITY_TIERS.map((tier) => (
                    <div key={tier.key} className={`${CARD_CLASS} px-4 py-3.5`}>
                      <div className="h-5 w-40 animate-pulse rounded-sm bg-el-hover" />
                    </div>
                  ))}
                </div>
              )}
              {!isLoading && populatedBuckets.length > 0 && (
                <div className="grid gap-3.5 md:grid-cols-2">
                  {populatedBuckets.map(({ tier, tierModels }) => (
                    <div key={tier.key} className={`${CARD_CLASS} px-4 py-3.5`}>
                      <div className="flex items-baseline gap-2.5">
                        <span
                          className={`font-display text-[14px] font-semibold ${tier.textClass}`}
                        >
                          {tier.letter}
                        </span>
                        <span className="text-xs text-el-secondary">
                          {tier.label}
                        </span>
                        <span className="ml-auto text-xs text-el-muted">
                          {tier.desc}
                        </span>
                      </div>
                      <div className="mt-3 flex flex-wrap items-center gap-1.5">
                        {tierModels.map((model) => (
                          <a
                            key={model.id}
                            href={model.url}
                            target="_blank"
                            rel="noreferrer"
                            title={`${model.name} · ${model.fit_score}% fit`}
                            className={`${HIT_AREA} inline-flex min-h-8 max-w-[200px] items-center gap-1.5 rounded-sm border bg-el-subtle px-2 py-1 text-xs text-el-secondary underline-offset-2 transition-colors hover:text-el-ink hover:underline focus-ring ${tier.borderClass}`}
                          >
                            <span className="truncate">{model.name}</span>
                            <span className="flex-none text-el-muted">
                              {model.fit_score}%
                            </span>
                          </a>
                        ))}
                      </div>
                    </div>
                  ))}
                </div>
              )}
              {/* Empty bands collapse to one compact line each — no empty boxes. */}
              {!isLoading && emptyBuckets.length > 0 && (
                <div
                  className={`${
                    populatedBuckets.length > 0 ? "mt-2 " : ""
                  }flex flex-wrap gap-x-5 gap-y-1`}
                >
                  {emptyBuckets.map(({ tier }) => (
                    <span
                      key={tier.key}
                      data-testid={`fit-band-empty-${tier.key}`}
                      className="text-xs text-el-muted"
                    >
                      <span className={tier.textClass}>{tier.letter}</span>{" "}
                      {tier.label} — none
                    </span>
                  ))}
                </div>
              )}
              {allFitWithHeadroom && (
                <p
                  data-testid="fit-headroom-caption"
                  className="mt-2 text-xs text-el-muted"
                >
                  all matches fit with headroom on this machine
                </p>
              )}
            </div>

            {data?.profile?.notes?.map((note) => (
              <p key={note} className="text-xs text-el-muted">
                note: {note}
              </p>
            ))}
          </div>
        </TabsContent>
      </Tabs>

      <UnsavedChangesDialog
        open={pendingTab !== null}
        onOpenChange={(open) => {
          if (!open) setPendingTab(null);
        }}
        description={
          tab === "tiers"
            ? "You have unsaved capability changes in Model tiers. Leaving the Tiers tab will discard them."
            : "You have unsaved changes to this model pack. Leaving the Packs tab will discard them."
        }
        confirmLabel="Discard and leave"
        onConfirm={() => {
          if (pendingTab) {
            allowTabLeaveRef.current = true;
            commitOpenTab(pendingTab);
            setPendingTab(null);
            setPacksDirty(false);
            setTiersDirty(false);
          }
        }}
      />
    </div>
  );
}
