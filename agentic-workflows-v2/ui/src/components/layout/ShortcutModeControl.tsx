import { useId, useRef } from "react";
import { Keyboard } from "lucide-react";
import { RadioGroup, RadioGroupItem } from "../ui/radio-group";
import { Switch } from "../ui/switch";
import { useShortcutMode, type ShortcutMode } from "../../hooks/useShortcutMode";

function isShortcutMode(value: string): value is ShortcutMode {
  return value === "single" || value === "modifier" || value === "off";
}

interface ShortcutModeRadioGroupProps {
  readonly mode: ShortcutMode;
  readonly onModeChange: (mode: ShortcutMode) => void;
  readonly variant: "sidebar" | "mobile";
}

function ShortcutModeRadioGroup({
  mode,
  onModeChange,
  variant,
}: ShortcutModeRadioGroupProps) {
  const isMobile = variant === "mobile";
  return (
    <RadioGroup
      aria-label="Character shortcut mode"
      value={mode}
      onValueChange={(value) => {
        if (isShortcutMode(value)) {
          onModeChange(value);
        }
      }}
      loop
      className={
        isMobile
          ? "grid-cols-3 gap-1 rounded-md bg-el-subtle p-1"
          : "mx-1.5 grid-cols-3 gap-0.5 rounded-md bg-el-subtle p-0.5"
      }
    >
      {MODE_OPTIONS.map((option) => (
        <RadioGroupItem
          key={option.value}
          value={option.value}
          className={`flex items-center justify-center rounded-sm font-medium transition-colors data-[state=checked]:bg-el-raised data-[state=checked]:text-el-ink data-[state=checked]:shadow-[0_0_0_1px_rgb(var(--el-divider))] data-[state=unchecked]:text-el-muted data-[state=unchecked]:hover:text-el-ink ${
            isMobile ? "min-h-11 px-2 text-xs" : "min-h-7 px-1 text-micro"
          }`}
        >
          {option.label}
        </RadioGroupItem>
      ))}
    </RadioGroup>
  );
}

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
        <ShortcutModeRadioGroup
          mode={mode}
          onModeChange={setMode}
          variant="mobile"
        />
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
      <ShortcutModeRadioGroup
        mode={mode}
        onModeChange={setMode}
        variant="sidebar"
      />
    </div>
  );
}
