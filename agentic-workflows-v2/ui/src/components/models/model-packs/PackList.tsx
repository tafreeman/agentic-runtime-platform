import { CheckCircle2 } from "lucide-react";
import type { ModelPack, ModelPackRef } from "../../../api/types";
import { refKey } from "./packUtils";

interface PackListProps {
  packs: ModelPack[];
  activeRef: ModelPackRef | null;
  selectedKey: string;
  isLoading: boolean;
  onSelect: (pack: ModelPack) => void;
}

export function PackList({
  packs,
  activeRef,
  selectedKey,
  isLoading,
  onSelect,
}: PackListProps) {
  return (
    <aside
      className="border-r-0 border-el-divider lg:border-r lg:pr-6"
      aria-label="Model pack versions"
    >
      <div className="mb-3 flex items-center justify-between text-micro font-semibold uppercase tracking-[0.12em] text-el-muted">
        <span>Pack versions</span>
        <span>{packs.length}</span>
      </div>
      <div className="space-y-1">
        {isLoading && (
          <p className="py-8 text-sm text-el-muted">Loading packs…</p>
        )}
        {!isLoading && packs.length === 0 && (
          <div className="border border-dashed border-el-divider p-5 text-[13px] leading-5 text-el-muted">
            No model packs yet. Create one from the effective route, built-in
            defaults, or an explicit policy.
          </div>
        )}
        {packs.map((pack) => {
          const key = refKey(pack);
          const active = activeRef !== null && refKey(activeRef) === key;
          const isSelected = key === selectedKey;
          return (
            <button
              key={key}
              type="button"
              aria-current={isSelected ? "true" : undefined}
              onClick={() => onSelect(pack)}
              className={`w-full border-l-2 px-3 py-3 text-left transition-colors focus-ring-inset ${
                isSelected
                  ? "border-el-accent-strong bg-el-subtle"
                  : "border-transparent hover:bg-el-surface"
              }`}
            >
              <span className="flex items-center gap-2 text-[13px] font-semibold text-el-ink">
                {pack.name}
                {active && (
                  <CheckCircle2
                    className="h-4 w-4 text-el-success"
                    aria-label="Active"
                  />
                )}
              </span>
              <span className="mt-1 block text-xs text-el-muted">
                {pack.id}@{pack.version} · {pack.source}
                {pack.archived ? " · archived" : ""}
              </span>
            </button>
          );
        })}
      </div>
    </aside>
  );
}
