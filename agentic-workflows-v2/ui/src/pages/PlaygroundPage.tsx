import { useQueryClient } from "@tanstack/react-query";
import { SlidersHorizontal } from "lucide-react";
import { useSearchParams } from "react-router-dom";
import BTopBar from "../components/layout/BTopBar";
import ChatPlaygroundPanel from "../components/models/ChatPlaygroundPanel";
import { Button } from "../components/ui/button";
import {
  invalidateModelContext,
  useIsModelContextFetching,
  useModelProbeQuery,
} from "../hooks/useModelProbeQuery";

/**
 * Standalone interactive chat playground (`/playground`, optional `?model=<id>`).
 * Mounts {@link ChatPlaygroundPanel} with the shared `["model-probe"]` query.
 */
export default function PlaygroundPage() {
  const queryClient = useQueryClient();
  const [searchParams] = useSearchParams();
  const initialModel = searchParams.get("model") ?? "";

  const {
    data: probe,
    isFetching: probing,
    error: probeError,
  } = useModelProbeQuery();

  const contextFetching = useIsModelContextFetching();
  const busy = probing || contextFetching;

  const rescan = () => {
    void invalidateModelContext(queryClient);
  };

  return (
    <div className="flex h-full flex-col">
      <BTopBar path="playground">
        <Button
          type="button"
          variant="ghost"
          size="xs"
          onClick={rescan}
          disabled={busy}
          aria-busy={busy}
          aria-label="Rescan providers"
          className="text-xs font-normal text-el-secondary"
        >
          <SlidersHorizontal
            aria-hidden="true"
            className={busy ? "animate-spin" : ""}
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
          onRetryProbe={rescan}
          initialModel={initialModel}
        />
      </div>
    </div>
  );
}
