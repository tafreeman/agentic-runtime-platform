import { useEffect, useRef } from "react";
import { useLiveAnnouncer } from "../../../hooks/useLiveAnnouncer";
import { LiveStatus } from "../../el/LiveStatus";

/** Filter toggle: 40px tall to match the search field beside it. */
const FILTER_TOGGLE =
  "focus-ring flex h-10 flex-none items-center rounded-md border px-3 font-mono text-xs transition-colors disabled:cursor-not-allowed disabled:opacity-50";

/** Debounce window for live-region announcements during rapid filter typing. */
const FILTER_ANNOUNCE_DEBOUNCE_MS = 300;

interface ProbeFilterToolbarProps {
  search: string;
  onSearchChange: (value: string) => void;
  hasPriceLabels: boolean;
  priceFilterActive: boolean;
  onToggleFreeOnly: () => void;
  filteredCount: number;
  totalCount: number;
}

export default function ProbeFilterToolbar({
  search,
  onSearchChange,
  hasPriceLabels,
  priceFilterActive,
  onToggleFreeOnly,
  filteredCount,
  totalCount,
}: Readonly<ProbeFilterToolbarProps>) {
  const { announce } = useLiveAnnouncer();
  const didMountRef = useRef(false);

  const countText = priceFilterActive
    ? `Showing ${filteredCount} of ${totalCount} models`
    : `${filteredCount} / ${totalCount} models`;

  useEffect(() => {
    if (!didMountRef.current) {
      didMountRef.current = true;
      return;
    }
    announce(`Showing ${filteredCount} of ${totalCount} models`, {
      politeness: "polite",
      debounceMs: FILTER_ANNOUNCE_DEBOUNCE_MS,
    });
  }, [search, priceFilterActive, filteredCount, totalCount, announce]);

  return (
    <div className="mb-3 flex flex-wrap items-center gap-3">
      <input
        type="search"
        data-testid="catalog-search"
        aria-label="Search catalog models"
        value={search}
        onChange={(event) => onSearchChange(event.target.value)}
        placeholder="filter models by id or provider…"
        className="h-10 w-full max-w-[340px] rounded-md border border-el-control-border bg-el-raised px-3 text-[13px] text-el-ink placeholder:text-el-faint focus-ring focus-visible:border-el-focus"
      />
      <button
        type="button"
        data-testid="free-only-toggle"
        aria-pressed={priceFilterActive}
        disabled={!hasPriceLabels}
        title={hasPriceLabels ? undefined : "Price labels need a fresh probe"}
        onClick={onToggleFreeOnly}
        className={`${FILTER_TOGGLE} ${
          priceFilterActive
            ? "border-el-accent bg-el-accent-soft text-el-accent-strong"
            : "border-el-control-border bg-el-raised text-el-secondary hover:bg-el-hover hover:text-el-ink"
        }`}
      >
        Free and local only
      </button>
      {/* One count line: with the filter on it states the filtered total
          rather than stacking a second "x / y" beside it. */}
      <LiveStatus
        as="span"
        tone="status"
        atomic
        data-testid="catalog-search-count"
        className="text-xs text-el-muted"
      >
        {countText}
      </LiveStatus>
    </div>
  );
}
