import { Link } from "react-router-dom";
import { Search } from "lucide-react";
import { useBackendHealth } from "../../hooks/useBackendHealth";
import { Popover, PopoverContent, PopoverTrigger } from "../ui/popover";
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
  let statusPillClass: string;
  let statusLabel: string;
  let shortStatusLabel: string;
  let statusTitle: string;

  // A failed poll keeps the last good `data`, so check for the error first.
  if (health.isError) {
    statusDotClass = "bg-el-danger";
    statusTextClass = "text-el-danger";
    statusPillClass = "bg-el-danger-soft";
    statusLabel = "engine offline";
    shortStatusLabel = "Offline";
    statusTitle = "API unreachable";
  } else if (!health.data) {
    statusDotClass = "bg-el-warning motion-safe:animate-pulse";
    statusTextClass = "text-el-warning";
    statusPillClass = "bg-el-warning-soft";
    statusLabel = "checking…";
    shortStatusLabel = "Checking";
    statusTitle = "Checking API connection";
  } else if (noLlmMode) {
    statusDotClass = "bg-el-warning";
    statusTextClass = "text-el-warning";
    statusPillClass = "bg-el-warning-soft";
    statusLabel = "no-llm · deterministic";
    shortStatusLabel = "No-LLM";
    statusTitle = `connected${versionSuffix} · deterministic placeholder mode — no provider calls`;
  } else {
    statusDotClass = "bg-el-success";
    statusTextClass = "text-el-success";
    statusPillClass = "bg-el-success-soft";
    statusLabel = "live providers";
    shortStatusLabel = "Live";
    statusTitle = `connected${versionSuffix} · live providers`;
  }

  const openPalette = () => {
    globalThis.dispatchEvent(new CustomEvent("open-command-palette"));
  };

  return (
    <header className="flex h-(--el-header-height) flex-none items-center gap-2 border-b border-el-divider bg-el-surface px-4 sm:gap-4">
      <Link
        to="/"
        className="order-1 flex flex-none items-baseline gap-2 rounded-sm py-2.5 focus-ring"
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
        className="relative order-3 inline-flex h-9 flex-none items-center gap-1.5 rounded-md border border-el-control-border bg-el-canvas px-3 text-xs text-el-secondary transition-colors after:absolute after:-inset-1 hover:text-el-ink focus-ring sm:hidden"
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
        className="order-2 mx-auto hidden h-9 w-full max-w-md min-w-0 flex-1 items-center gap-2 rounded-md border border-el-control-border bg-el-canvas px-2.5 text-xs text-el-muted transition-colors hover:border-el-muted hover:text-el-ink focus-ring sm:flex"
      >
        <Search size={12} aria-hidden="true" className="flex-none" />
        <span className="min-w-0 flex-1 truncate text-left">
          Search pages and actions…
        </span>
        <PaletteShortcut />
      </button>

      {/* Consolidated backend status indicator: compact pill below md (with a
          44px touch target and tap-to-inspect popover), expanding to the full
          unboxed desktop status label at md and above. */}
      <Popover>
        <PopoverTrigger asChild>
          <button
            type="button"
            data-testid="header-backend-status"
            title={statusTitle}
            className={`focus-ring relative order-2 mx-auto inline-flex flex-none items-center gap-1.5 rounded-full px-2.5 py-1 text-micro font-medium leading-none after:absolute after:-inset-x-1 after:-inset-y-2.5 sm:order-3 sm:mx-0 sm:ml-auto md:gap-2 md:rounded-sm md:bg-transparent md:px-0 md:py-0 md:text-xs md:font-normal md:leading-normal md:after:hidden ${statusPillClass} ${statusTextClass}`}
          >
            <span
              aria-hidden="true"
              className={`h-1.5 w-1.5 flex-none rounded-full md:h-2 md:w-2 ${statusDotClass}`}
            />
            <span aria-hidden="true" className="md:hidden">
              {shortStatusLabel}
            </span>
            <span className="sr-only md:not-sr-only">{statusLabel}</span>
          </button>
        </PopoverTrigger>
        <PopoverContent
          align="end"
          sideOffset={8}
          className="w-auto max-w-xs border-el-divider bg-el-raised px-3 py-2 text-xs text-el-ink"
        >
          <p className="font-medium text-el-ink">{statusLabel}</p>
          <p className="mt-0.5 text-el-muted">{statusTitle}</p>
        </PopoverContent>
      </Popover>
    </header>
  );
}
