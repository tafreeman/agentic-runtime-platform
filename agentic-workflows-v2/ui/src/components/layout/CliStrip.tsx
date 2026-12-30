import { useState } from "react";
import { Check, Copy } from "lucide-react";
import { useCli } from "../../hooks/useCli";

/**
 * Sticky bottom strip showing the real `agentic` command equivalent to the
 * current view or the last action on it (from {@link useCli}), with a copy
 * button. Views without a real CLI counterpart collapse completely (`null`)
 * rather than reserving empty chrome or inventing a command.
 */
export default function CliStrip() {
  const { cli } = useCli();
  const [copied, setCopied] = useState(false);

  if (!cli) return null;

  const copy = () => {
    navigator.clipboard?.writeText(cli);
    setCopied(true);
    setTimeout(() => setCopied(false), 1200);
  };

  return (
    <div
      className="hidden h-9 flex-none items-center gap-3 border-t border-el-divider bg-el-surface px-4 text-micro md:flex"
      data-testid="cli-strip"
    >
      <span className="flex-none font-medium text-el-muted">CLI equivalent</span>
      <code className="min-w-0 flex-1 truncate font-mono text-el-ink" title={cli}>
        <span className="text-el-muted" aria-hidden="true">$ </span>
        {cli}
      </code>
      <button
        type="button"
        onClick={copy}
        className={`flex h-9 flex-none items-center gap-1 rounded-md px-2 transition-colors focus-ring-inset ${
          copied ? "text-el-success" : "text-el-secondary hover:text-el-ink"
        }`}
        aria-label="Copy CLI command"
      >
        {copied ? (
          <Check size={12} aria-hidden="true" />
        ) : (
          <Copy size={12} aria-hidden="true" />
        )}
        {copied ? "Copied" : "Copy"}
      </button>
      {/* The button's name stays "Copy CLI command"; announce the outcome. */}
      <span className="sr-only" role="status">
        {copied ? "CLI command copied" : ""}
      </span>
    </div>
  );
}
