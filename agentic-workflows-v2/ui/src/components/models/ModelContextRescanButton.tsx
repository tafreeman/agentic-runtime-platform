import { SlidersHorizontal } from "lucide-react";
import { Button } from "../ui/button";

export interface ModelContextRescanButtonProps {
  busy: boolean;
  onRescan: () => void;
  ariaLabel: string;
}

/**
 * Shared top-bar button that triggers a model-context rescan across
 * `/playground`, `/settings`, and `/models`.
 */
export function ModelContextRescanButton({
  busy,
  onRescan,
  ariaLabel,
}: Readonly<ModelContextRescanButtonProps>) {
  return (
    <Button
      type="button"
      variant="ghost"
      size="xs"
      onClick={onRescan}
      disabled={busy}
      aria-busy={busy}
      aria-label={ariaLabel}
      className="text-xs font-normal text-el-secondary"
    >
      <SlidersHorizontal
        aria-hidden="true"
        className={busy ? "animate-spin" : ""}
      />
      rescan
    </Button>
  );
}

export default ModelContextRescanButton;
