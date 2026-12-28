import { Link } from "react-router-dom";
import { Search } from "lucide-react";
import { useBackendHealth } from "../../hooks/useBackendHealth";
import PaletteShortcut from "./PaletteShortcut";

/**
 * Global Evidence Ledger header: brand (the shell's only brand mark), the
 * search / ⌘K (Ctrl K) affordance that opens the command palette, and the
 * server-reported provider-mode badge. Sits above the sidebar + content row;
 * the palette itself stays mounted at the root and listens for the
 * `open-command-palette` event.
 */
export default function ConsoleHeader() {
  // Shared ["backend-health"] query (see useBackendHealth). ConsoleHeader is
  // the single polling owner (always mounted in the shell) and the single
  // surface that displays backend connection status, server version tooltip,
  // and provider / No-LLM mode.
  const health = useBackendHealth({ poll: true });
  const noLlmMode = health.data?.no_llm_mode ?? false;
  const serverVersion = health.data?.version;
  const versionSuffix = serverVersion ? ` · server v${serverVersion}` : "";

  let statusDotClass: string;
  let statusTextClass: string;
  let statusLabel: string;
  let statusTitle: string;

  // A failed poll keeps the last good `data`, so check for the error first.
  if (health.isError) {
    statusDotClass = "bg-el-danger";
    statusTextClass = "text-el-danger";
    statusLabel = "engine offline";
    statusTitle = "API unreachable";
  } else if (!health.data) {
    statusDotClass = "bg-el-warning motion-safe:animate-pulse";
    statusTextClass = "text-el-warning";
    statusLabel = "checking…";
    statusTitle = "Checking API connection";
  } else if (noLlmMode) {
    statusDotClass = "bg-el-warning";
    statusTextClass = "text-el-warning";
    statusLabel = "no-llm · deterministic";
    statusTitle = `connected${versionSuffix} · deterministic placeholder mode — no provider calls`;
  } else {
    statusDotClass = "bg-el-success";
    statusTextClass = "text-el-success";
    statusLabel = "live providers";
    statusTitle = `connected${versionSuffix} · live providers`;
  }

  const openPalette = () => {
    globalThis.dispatchEvent(new CustomEvent("open-command-palette"));
  };

  return (
    <header className="flex h-(--el-header-height) flex-none items-center gap-4 border-b border-el-divider bg-el-surface px-4">
      <Link
        to="/"
        className="flex flex-none items-baseline gap-2 rounded-sm py-2.5 focus-ring"
      >
        <span className="text-sm font-semibold tracking-tight text-el-ink">
          Evidence Ledger
          {/* The shell's one vermilion key mark; static (no decorative loop). */}
          <span aria-hidden="true" className="text-el-accent">
            ▊
          </span>
        </span>
        <span className="hidden text-xs text-el-muted sm:inline">
          / agentic runtime
        </span>
      </Link>

      {/* Mobile: labelled search control. The visual box is 36px; the ::after
          hit area extends it to a 44px touch target. */}
      <button
        type="button"
        onClick={openPalette}
        aria-label="Search pages"
        className="relative ml-auto inline-flex h-9 flex-none items-center gap-1.5 rounded-md border border-el-control-border bg-el-canvas px-3 text-xs text-el-secondary transition-colors after:absolute after:-inset-1 hover:text-el-ink focus-ring sm:hidden"
      >
        <Search size={15} aria-hidden="true" className="flex-none" />
        <span>Search</span>
      </button>

      {/* Desktop search control: visible text and shortcut supply the
          accessible name directly (WCAG 2.2 SC 2.5.3 / G211). */}
      <button
        type="button"
        onClick={openPalette}
        // min-w-0 + flex-1 (not flex-none): at narrow widths / 200% zoom the
        // box shrinks to fit beside the brand instead of being clipped.
        className="mx-auto hidden h-9 w-full max-w-md min-w-0 flex-1 items-center gap-2 rounded-md border border-el-control-border bg-el-canvas px-2.5 text-xs text-el-muted transition-colors hover:border-el-muted hover:text-el-ink focus-ring sm:flex"
      >
        <Search size={12} aria-hidden="true" className="flex-none" />
        <span className="min-w-0 flex-1 truncate text-left">
          Search pages and actions…
        </span>
        <PaletteShortcut />
      </button>

      {/* Consolidated backend status indicator: connection state, server
          version tooltip, and live vs No-LLM provider mode in one place. */}
      <span
        data-testid="header-backend-status"
        className={`ml-auto hidden flex-none items-center gap-2 text-xs md:inline-flex ${statusTextClass}`}
        title={statusTitle}
      >
        <span
          aria-hidden="true"
          className={`h-2 w-2 flex-none rounded-full ${statusDotClass}`}
        />
        <span>{statusLabel}</span>
      </span>
    </header>
  );
}
