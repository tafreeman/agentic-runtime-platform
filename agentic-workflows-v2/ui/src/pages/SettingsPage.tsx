import { useEffect, useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useLocation, useNavigate, useSearchParams } from "react-router-dom";
import BTopBar from "../components/layout/BTopBar";
import { RouteLeaveGuard } from "../components/common/RouteLeaveGuard";
import Scoreline from "../components/common/Scoreline";
import { UnsavedChangesDialog } from "../components/common/UnsavedChangesDialog";
import InlineError from "../components/states/InlineError";
import HardwareOverrideForm, {
  hasActiveHardwareOverride,
} from "../components/models/HardwareOverrideForm";
import ModelContextRescanButton from "../components/models/ModelContextRescanButton";
import ProviderProbeList from "../components/models/ProviderProbeList";
import ProviderPanel from "../components/settings/ProviderPanel";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "../components/ui/tabs";
import { getHardwareOverride, getModelRecommendations } from "../api/client";
import {
  useModelContextRescan,
  useModelProbeQuery,
} from "../hooks/useModelProbeQuery";
import { formatAccelerators } from "../lib/hardwareFormatters";

type SettingsTab = "providers" | "hardware";

const SETTINGS_TABS: readonly SettingsTab[] = ["providers", "hardware"];

function compactNumber(value: number): string {
  return new Intl.NumberFormat("en", {
    notation: "compact",
    maximumFractionDigits: 1,
  }).format(value);
}

/** Pulse placeholder for a scoreline value while the profile loads. */
function ValueSkeleton() {
  return (
    <span className="block h-7 w-20 animate-pulse rounded-sm bg-el-hover motion-reduce:animate-none">
      <span className="sr-only">Loading</span>
    </span>
  );
}

/**
 * Settings (`/settings`) — one-time environment configuration split into two
 * focused tabs:
 * - `Providers`: endpoint credentials (`ProviderPanel`) + live catalog probe (`ProviderProbeList`).
 * - `Hardware`: canonical detected hardware `Scoreline` + `HardwareOverrideForm`.
 */
export default function SettingsPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const [searchParams, setSearchParams] = useSearchParams();
  const requestedTab = searchParams.get("tab") as SettingsTab | null;
  const tab: SettingsTab =
    requestedTab && SETTINGS_TABS.includes(requestedTab)
      ? requestedTab
      : "providers";

  const [providersDirty, setProvidersDirty] = useState(false);
  const [hardwareDirty, setHardwareDirty] = useState(false);
  const [pendingTab, setPendingTab] = useState<SettingsTab | null>(null);
  const allowTabLeaveRef = useRef(false);

  useEffect(() => {
    allowTabLeaveRef.current = false;
  }, [location.key]);

  const activeDirty =
    (tab === "providers" && providersDirty) ||
    (tab === "hardware" && hardwareDirty);

  const commitOpenTab = (next: SettingsTab) => {
    setSearchParams((prev) => {
      const params = new URLSearchParams(prev);
      if (next === "providers") {
        params.delete("tab");
      } else {
        params.set("tab", next);
      }
      return params;
    });
  };

  const openTab = (next: SettingsTab) => {
    if (next === tab) return;
    if (activeDirty) {
      setPendingTab(next);
      return;
    }
    commitOpenTab(next);
  };

  const openModelInPlayground = (modelId: string) => {
    navigate(`/playground?model=${encodeURIComponent(modelId)}`);
  };

  const {
    data: probe,
    isFetching: probing,
    error: probeError,
  } = useModelProbeQuery();

  const {
    data: recommendations,
    isLoading: hardwareLoading,
    isFetching: hardwareRefreshing,
    error: hardwareError,
    refetch: refetchHardware,
  } = useQuery({
    queryKey: ["model-recommendations", "all", "downloads"],
    queryFn: () => getModelRecommendations("all", "downloads"),
  });

  const { data: hardwareOverrideResponse } = useQuery({
    queryKey: ["hardware-override"],
    queryFn: getHardwareOverride,
    enabled: tab === "hardware",
  });
  const overrideActive = hasActiveHardwareOverride(
    hardwareOverrideResponse?.override,
  );

  const profile = recommendations?.profile;
  const ramText = profile ? `${profile.ram_gb} GB` : "—";
  const threadsText = profile ? `${profile.cpu_cores_logical} threads` : "—";
  const cpuLabel = profile?.cpu_name ?? (hardwareLoading ? "detecting CPU" : "CPU");
  const cinebenchText = profile
    ? compactNumber(profile.estimated_cinebench_r23_multi)
    : "—";

  const acceleratorText = useMemo(() => {
    if (!recommendations?.profile) return "—";
    return formatAccelerators(recommendations.profile.accelerators) ?? "CPU only";
  }, [recommendations]);

  const { busy, rescan } = useModelContextRescan(probing || hardwareRefreshing);

  return (
    <div className="flex h-full flex-col">
      <BTopBar path="settings">
        <ModelContextRescanButton
          busy={busy}
          onRescan={rescan}
          ariaLabel="Rescan providers"
        />
      </BTopBar>

      <Tabs
        value={tab}
        onValueChange={(value) => openTab(value as SettingsTab)}
        className="min-h-0 flex-1 gap-0"
      >
        <TabsList variant="page" aria-label="Settings sections">
          <TabsTrigger value="providers" variant="page">
            Providers
          </TabsTrigger>
          <TabsTrigger value="hardware" variant="page">
            Hardware
          </TabsTrigger>
        </TabsList>

        <TabsContent value="providers" variant="page">
          <div className="mx-auto max-w-6xl space-y-10">
            <ProviderPanel
              onDirtyChange={setProvidersDirty}
              allowNextNavigationRef={allowTabLeaveRef}
            />
            <ProviderProbeList
              probe={probe}
              probing={probing}
              probeError={probeError ?? null}
              onRetryProbe={rescan}
              onOpenInPlayground={openModelInPlayground}
            />
          </div>
        </TabsContent>

        <TabsContent value="hardware" variant="page">
          <div className="mx-auto max-w-5xl space-y-8">
            <div className="max-w-3xl">
              <h1 className="font-display text-[36px] font-medium leading-tight text-el-ink">
                Hardware
              </h1>
              <p className="mt-3 max-w-[70ch] text-[14px] leading-6 text-el-muted">
                The memory and compute used to rank local models on the Model
                router. Overrides change those recommendations only, not
                routing.
              </p>
            </div>
            {hardwareError && (
              <InlineError
                message="Couldn't load detected hardware profile."
                error={hardwareError}
                onRetry={() => void refetchHardware()}
              />
            )}
            <div className="space-y-2">
              <div
                data-testid="hardware-profile-source"
                className="flex items-center gap-2 text-xs font-medium"
              >
                <span
                  aria-hidden="true"
                  className={`inline-block size-2 rounded-full ${
                    overrideActive ? "bg-el-info" : "bg-el-muted"
                  }`}
                />
                <span className={overrideActive ? "text-el-info" : "text-el-muted"}>
                  {overrideActive
                    ? "Override active — displaying custom hardware specs"
                    : "Detected hardware — auto-detected from this machine"}
                </span>
              </div>
              <Scoreline
                label={
                  overrideActive ? "hardware override active" : "detected hardware"
                }
                items={[
                  {
                    label: "Usable memory",
                    value: hardwareLoading ? <ValueSkeleton /> : ramText,
                  },
                  {
                    label: cpuLabel,
                    value: hardwareLoading ? <ValueSkeleton /> : threadsText,
                  },
                  {
                    label: "Estimated CPU score",
                    value: hardwareLoading ? <ValueSkeleton /> : cinebenchText,
                  },
                  {
                    label: "Accelerators",
                    value: hardwareLoading ? (
                      <ValueSkeleton />
                    ) : (
                      <span className="block font-sans text-sm font-medium leading-snug tracking-normal">
                        {acceleratorText}
                      </span>
                    ),
                  },
                ]}
              />
            </div>
            <HardwareOverrideForm
              onViewTiers={() => navigate("/models?tab=tiers")}
              onDirtyChange={setHardwareDirty}
              allowNextNavigationRef={allowTabLeaveRef}
            />
          </div>
        </TabsContent>
      </Tabs>

      <RouteLeaveGuard
        isDirty={activeDirty}
        description={
          tab === "hardware"
            ? "You have unsaved changes in Hardware override. Leaving this page will discard them."
            : "You have unsaved changes in Providers. Leaving this page will discard them."
        }
        confirmLabel="Discard and leave"
        shouldBlock={() => !allowTabLeaveRef.current}
      />

      <UnsavedChangesDialog
        open={pendingTab !== null}
        onOpenChange={(open) => {
          if (!open) setPendingTab(null);
        }}
        description={
          tab === "hardware"
            ? "You have unsaved changes in Hardware override. Switching to Providers will discard them."
            : "You have unsaved changes in Providers. Switching to Hardware will discard them."
        }
        confirmLabel="Discard and leave"
        onConfirm={() => {
          if (!pendingTab) return;
          allowTabLeaveRef.current = true;
          commitOpenTab(pendingTab);
          setPendingTab(null);
          setProvidersDirty(false);
          setHardwareDirty(false);
        }}
      />
    </div>
  );
}
