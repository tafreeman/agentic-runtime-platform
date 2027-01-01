import { useSearchParams } from "react-router-dom";
import BTopBar from "../components/layout/BTopBar";
import ChatPlaygroundPanel from "../components/models/ChatPlaygroundPanel";
import ModelContextRescanButton from "../components/models/ModelContextRescanButton";
import {
  useModelContextRescan,
  useModelProbeQuery,
} from "../hooks/useModelProbeQuery";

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
  } = useModelProbeQuery();

  const { busy, rescan } = useModelContextRescan(probing);

  return (
    <div className="flex h-full flex-col">
      <BTopBar path="playground">
        <ModelContextRescanButton
          busy={busy}
          onRescan={rescan}
          ariaLabel="Rescan providers"
        />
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
