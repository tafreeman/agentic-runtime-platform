import { SlidersHorizontal } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { useSearchParams } from "react-router-dom";
import BTopBar from "../components/layout/BTopBar";
import ChatPlaygroundPanel from "../components/models/ChatPlaygroundPanel";
import { Button } from "../components/ui/button";
import { probeModels } from "../api/client";

/**
 * Standalone interactive chat playground (`/playground`, optional `?model=<id>`).
 * Mounts {@link ChatPlaygroundPanel} with the shared `["model-probe"]` query.
 */
export default function PlaygroundPage() {
  const [searchParams] = useSearchParams();
  const initialModel = searchParams.get("model") ?? "";

  const {
    data: probe,
    isFetching: probing,
    error: probeError,
    refetch: refetchProbe,
  } = useQuery({
    queryKey: ["model-probe"],
    queryFn: probeModels,
  });

  return (
    <div className="flex h-full flex-col">
      <BTopBar path="playground">
        <Button
          type="button"
          variant="ghost"
          size="xs"
          onClick={() => void refetchProbe()}
          disabled={probing}
          aria-busy={probing}
          aria-label="Rescan providers"
          className="text-xs font-normal text-el-secondary"
        >
          <SlidersHorizontal
            aria-hidden="true"
            className={probing ? "animate-spin" : ""}
          />
          rescan
        </Button>
      </BTopBar>

      <div className="min-h-0 flex-1 overflow-y-auto p-5 sm:p-8 lg:p-10">
        <ChatPlaygroundPanel
          key={initialModel}
          probe={probe}
          probeLoading={probing}
          probeError={probeError ?? null}
          onRetryProbe={() => void refetchProbe()}
          initialModel={initialModel}
        />
      </div>
    </div>
  );
}
