import { useParams } from "react-router-dom";
import { ArrowLeft } from "lucide-react";
import RunDetailPanel from "../components/runs/RunDetailPanel";
import BTopBar from "../components/layout/BTopBar";
import { Button } from "../components/ui/button";
import { useSafeBack } from "../hooks/useSafeBack";

/**
 * Deep-link route (`/runs/:filename`) — thin wrapper that supplies the page
 * chrome (breadcrumb + back button) around the shared `RunDetailPanel`. The
 * master–detail inspector on RunsPage renders the same panel directly,
 * without this chrome, inside its aside.
 */
export default function RunDetailPage() {
  const { filename } = useParams<{ filename: string }>();
  const goBack = useSafeBack("/runs");

  if (!filename) {
    return (
      <div className="flex h-full items-center justify-center text-xs text-el-muted">
        Run not found
      </div>
    );
  }

  return (
    <div className="flex h-full flex-col">
      <BTopBar path={`runs/${filename}`}>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          onClick={goBack}
          className="h-9"
          aria-label="Go back"
        >
          <ArrowLeft aria-hidden="true" />
          <span>Back</span>
        </Button>
      </BTopBar>

      <div className="min-h-0 flex-1">
        <RunDetailPanel filename={filename} layout="page" />
      </div>
    </div>
  );
}
