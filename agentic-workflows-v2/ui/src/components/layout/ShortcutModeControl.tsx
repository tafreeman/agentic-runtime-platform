import { useId, useRef } from "react";
import { Keyboard } from "lucide-react";
import { Switch } from "../ui/switch";
import { useShortcutMode, type ShortcutMode } from "../../hooks/useShortcutMode";

interface ShortcutModeOption {
  readonly value: ShortcutMode;
  readonly label: string;
}

const MODE_OPTIONS: readonly ShortcutModeOption[] = [
  { value: "single", label: "Single" },
  { value: "modifier", label: "Alt+Shift" },
  { value: "off", label: "Off" },
];

const MODE_DESCRIPTIONS: Readonly<Record<ShortcutMode, string>> = {
  single: "Single keys",
  modifier: "Alt+Shift + key",
  off: "Off",
};

interface ShortcutModeControlProps {
  readonly variant: "sidebar" | "mobile";
  readonly collapsed?: boolean;
}

/**
 * Accessible control for WCAG 2.2 SC 2.1.4 character-key shortcut preference.
 * Exposes both a quick on/off Switch and explicit Single / Alt+Shift / Off
 * mode selection, synchronized across Sidebar, MobileNav, and CommandPalette.
 */
export default function ShortcutModeControl({
  variant,
  collapsed = false,
}: ShortcutModeControlProps) {
  const [mode, setMode] = useShortcutMode();
  const lastActiveMode = useRef<"single" | "modifier">("single");
  const switchLabelId = useId();

  if (mode === "single" || mode === "modifier") {
    lastActiveMode.current = mode;
  }

  const enabled = mode !== "off";

  if (variant === "sidebar" && collapsed) {
    const nextMode: ShortcutMode =
      mode === "single" ? "modifier" : mode === "modifier" ? "off" : "single";
    return (
      <button
        type="button"
        onClick={() => setMode(nextMode)}
        title={`Key shortcuts: ${MODE_DESCRIPTIONS[mode]} (click to switch)`}
        className="flex min-h-9 w-full items-center gap-2.5 rounded-md bg-transparent px-2.5 text-left text-micro text-el-secondary transition-colors hover:bg-el-hover hover:text-el-ink focus-ring"
      >
        <Keyboard aria-hidden="true" className="size-4 flex-none" />
        <span className="sr-only">
          Key shortcuts: {MODE_DESCRIPTIONS[mode]}
        </span>
      </button>
    );
  }

  if (variant === "mobile") {
    return (
      <div className="mb-2 space-y-1.5" data-testid="mobile-shortcut-control">
        <div className="flex min-h-11 items-center justify-between gap-3 px-2">
          <span className="flex items-center gap-3 text-sm text-el-secondary">
            <Keyboard aria-hidden="true" className="size-4 flex-none" />
            <span id={switchLabelId}>Character shortcuts</span>
          </span>
          <Switch
            aria-labelledby={switchLabelId}
            checked={enabled}
            onCheckedChange={(checked) =>
              setMode(checked ? lastActiveMode.current : "off")
            }
          />
        </div>
        <div
          role="radiogroup"
          aria-label="Character shortcut mode"
          className="grid grid-cols-3 gap-1 rounded-md bg-el-subtle p-1"
        >
          {MODE_OPTIONS.map((option) => {
            const checked = mode === option.value;
            return (
              <button
                key={option.value}
                type="button"
                role="radio"
                aria-checked={checked}
                onClick={() => setMode(option.value)}
                className={`focus-ring flex min-h-11 items-center justify-center rounded-sm px-2 text-xs font-medium transition-colors ${
                  checked
                    ? "bg-el-raised text-el-ink shadow-[0_0_0_1px_rgb(var(--el-divider))]"
                    : "text-el-muted hover:text-el-ink"
                }`}
              >
                {option.label}
              </button>
            );
          })}
        </div>
      </div>
    );
  }

  return (
    <div className="space-y-1 py-0.5" data-testid="sidebar-shortcut-control">
      <div className="flex min-h-9 items-center justify-between gap-2 px-2.5">
        <span className="flex items-center gap-2.5 text-micro text-el-secondary">
          <Keyboard aria-hidden="true" className="size-4 flex-none" />
          <span id={switchLabelId} className="whitespace-nowrap">
            Key shortcuts
          </span>
        </span>
        <Switch
          size="sm"
          aria-labelledby={switchLabelId}
          checked={enabled}
          onCheckedChange={(checked) =>
            setMode(checked ? lastActiveMode.current : "off")
          }
        />
      </div>
      <div
        role="radiogroup"
        aria-label="Character shortcut mode"
        className="mx-1.5 grid grid-cols-3 gap-0.5 rounded-md bg-el-subtle p-0.5"
      >
        {MODE_OPTIONS.map((option) => {
          const checked = mode === option.value;
          return (
            <button
              key={option.value}
              type="button"
              role="radio"
              aria-checked={checked}
              onClick={() => setMode(option.value)}
              className={`focus-ring flex min-h-7 items-center justify-center rounded-sm px-1 text-micro font-medium transition-colors ${
                checked
                  ? "bg-el-raised text-el-ink shadow-[0_0_0_1px_rgb(var(--el-divider))]"
                  : "text-el-muted hover:text-el-ink"
              }`}
            >
              {option.label}
            </button>
          );
        })}
      </div>
    </div>
  );
}
