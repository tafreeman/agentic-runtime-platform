import { useRef, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { Check, Copy } from "lucide-react";
import { useCli } from "../../hooks/useCli";

const ANCESTOR_ROUTES: Readonly<Record<string, string>> = {
  runs: "/runs",
  workflows: "/workflows",
  live: "/live",
  evaluations: "/evaluations",
  models: "/models",
  datasets: "/datasets",
};

interface BTopBarProps {
  path: string; // e.g. "dashboard" or "workflows/codebase_migration"
  children?: ReactNode; // right-slot action buttons
  /** Show the compact mobile-only CLI copy button when the route has a CLI equivalent. */
  showCliCopy?: boolean;
}

/**
 * Compact location bar above a page: the current path as a quiet sans
 * breadcrumb (no terminal prompt costume) plus a right-hand action slot.
 */
export default function BTopBar({
  path,
  children,
  showCliCopy = true,
}: Readonly<BTopBarProps>) {
  const segments = path.split("/").filter(Boolean);
  const { cli } = useCli();
  const [copied, setCopied] = useState(false);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const copyCli = () => {
    if (!cli) return;
    navigator.clipboard?.writeText(cli);
    setCopied(true);
    if (timerRef.current) clearTimeout(timerRef.current);
    timerRef.current = setTimeout(() => setCopied(false), 1200);
  };

  return (
    <div className="flex min-h-10 flex-none min-w-0 items-center gap-2 border-b border-el-divider bg-el-surface px-4 text-xs">
      {/* Long paths (run filenames) truncate on one line instead of wrapping
          out of the 36px bar; the full path stays available as a tooltip. */}
      <nav
        aria-label="Breadcrumb"
        className="min-w-0 truncate text-el-muted"
        title={path}
      >
        {segments.map((segment, i) => {
          const isLast = i === segments.length - 1;
          const ancestorHref =
            !isLast &&
            i === 0 &&
            Object.prototype.hasOwnProperty.call(ANCESTOR_ROUTES, segment)
              ? ANCESTOR_ROUTES[segment]
              : undefined;

          return (
            <span key={`${i}-${segment}`}>
              {i > 0 ? (
                <span aria-hidden="true" className="px-1.5 text-el-faint">
                  /
                </span>
              ) : null}
              {ancestorHref ? (
                <Link
                  to={ancestorHref}
                  className="focus-ring rounded-sm text-el-muted underline-offset-2 transition-colors hover:text-el-ink hover:underline"
                >
                  {segment}
                </Link>
              ) : (
                <span
                  aria-current={isLast ? "page" : undefined}
                  className={isLast ? "text-el-secondary" : undefined}
                >
                  {segment}
                </span>
              )}
            </span>
          );
        })}
      </nav>
      <div className="ml-auto flex flex-none items-center gap-2">
        {showCliCopy && cli ? (
          <>
            <button
              type="button"
              onClick={copyCli}
              title={cli}
              data-testid="topbar-cli-copy"
              aria-label="Copy CLI command"
              className={`focus-ring relative inline-flex h-7 flex-none items-center gap-1 rounded-md border border-el-control-border px-2 text-xs transition-colors after:absolute after:-inset-2 md:hidden ${
                copied
                  ? "text-el-success"
                  : "text-el-secondary hover:bg-el-hover hover:text-el-ink"
              }`}
            >
              {copied ? (
                <Check size={12} aria-hidden="true" className="flex-none" />
              ) : (
                <Copy size={12} aria-hidden="true" className="flex-none" />
              )}
              <span>{copied ? "Copied" : "CLI"}</span>
            </button>
            <span className="sr-only" role="status">
              {copied ? "CLI command copied" : ""}
            </span>
          </>
        ) : null}
        {children}
      </div>
    </div>
  );
}
