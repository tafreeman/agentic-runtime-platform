import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { useLocation, useNavigate } from "react-router-dom";
import {
  ArrowRight,
  CornerDownLeft,
  Cpu,
  Database,
  Gauge,
  Keyboard,
  Layers,
  LayoutDashboard,
  List,
  Package,
  Radio,
  Settings,
  Terminal,
  Trophy,
  Workflow,
  X,
  type LucideIcon,
} from "lucide-react";
import PaletteShortcut from "../layout/PaletteShortcut";
import { useShortcutMode, type ShortcutMode } from "../../hooks/useShortcutMode";
import {
  Command,
  CommandDialog,
  CommandEmpty,
  CommandInput,
  CommandItem,
  CommandList,
} from "../ui/command";

/**
 * A single entry in the command palette. `run` performs the navigation; the
 * sticky {@link CliStrip} follows the route, so it shows the destination's
 * real CLI equivalent (or none) without the palette inventing one.
 */
interface PaletteCommand {
  readonly id: string;
  readonly label: string;
  readonly hint?: string;
  readonly icon: LucideIcon;
  readonly run: () => void;
}

/**
 * Global ⌘K / Ctrl+K command palette. Owns its own open state and keydown
 * listener — mount it once near the root and it takes care of the rest.
 */
export default function CommandPalette() {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const navigatedRef = useRef(false);
  const triggerRef = useRef<HTMLElement | null>(null);
  const navigate = useNavigate();
  const { pathname, search } = useLocation();
  const [shortcutMode, setShortcutMode] = useShortcutMode();

  const captureTrigger = useCallback(() => {
    const active = document.activeElement;
    triggerRef.current = active instanceof HTMLElement ? active : null;
  }, []);

  const handleOpenChange = useCallback((nextOpen: boolean) => {
    setOpen(nextOpen);
    if (!nextOpen) {
      setQuery("");
    }
  }, []);

  const close = useCallback(() => {
    handleOpenChange(false);
  }, [handleOpenChange]);

  const goTo = useCallback(
    (path: string) => {
      if (path !== pathname + search) {
        navigatedRef.current = true;
      }
      navigate(path);
      close();
    },
    [navigate, pathname, search, close]
  );

  const chooseShortcutMode = useCallback(
    (next: ShortcutMode) => {
      setShortcutMode(next);
      close();
    },
    [setShortcutMode, close]
  );

  const commands = useMemo<PaletteCommand[]>(
    () => [
      {
        id: "dashboard",
        label: "Dashboard",
        hint: "overview",
        icon: LayoutDashboard,
        run: () => goTo("/"),
      },
      {
        id: "live",
        label: "Live execution",
        hint: "watch a run stream",
        icon: Radio,
        run: () => goTo("/live/latest"),
      },
      {
        id: "runs",
        label: "Runs",
        hint: "history & inspector",
        icon: List,
        run: () => goTo("/runs"),
      },
      {
        id: "workflows",
        label: "Workflows",
        hint: "builder & definitions",
        icon: Workflow,
        run: () => goTo("/workflows"),
      },
      {
        id: "evaluations",
        label: "Evaluations",
        hint: "suites & results",
        icon: Trophy,
        run: () => goTo("/evaluations"),
      },
      {
        id: "datasets",
        label: "Datasets",
        hint: "golden sets & fixtures",
        icon: Database,
        run: () => goTo("/datasets"),
      },
      {
        id: "models",
        label: "Model router",
        hint: "local model fit & catalog",
        icon: Gauge,
        run: () => goTo("/models"),
      },
      {
        id: "tiers",
        label: "Tiers",
        hint: "routing order & capabilities",
        icon: Layers,
        run: () => goTo("/models?tab=tiers"),
      },
      {
        id: "packs",
        label: "Packs",
        hint: "versioned model packs",
        icon: Package,
        run: () => goTo("/models?tab=packs"),
      },
      {
        id: "playground",
        label: "Playground",
        hint: "chat test a model",
        icon: Terminal,
        run: () => goTo("/playground"),
      },
      {
        id: "settings-providers",
        label: "Settings: Providers",
        hint: "API keys & live probe",
        icon: Settings,
        run: () => goTo("/settings?tab=providers"),
      },
      {
        id: "settings-hardware",
        label: "Settings: Hardware",
        hint: "memory & CPU overrides",
        icon: Cpu,
        run: () => goTo("/settings?tab=hardware"),
      },
      {
        id: "shortcuts-single",
        label: "Shortcuts: Single-key mode",
        hint: shortcutMode === "single" ? "active" : "single character keys",
        icon: Keyboard,
        run: () => chooseShortcutMode("single"),
      },
      {
        id: "shortcuts-modifier",
        label: "Shortcuts: Modifier mode (Alt+Shift)",
        hint: shortcutMode === "modifier" ? "active" : "require Alt+Shift",
        icon: Keyboard,
        run: () => chooseShortcutMode("modifier"),
      },
      {
        id: "shortcuts-off",
        label: "Shortcuts: Turn off character shortcuts",
        hint: shortcutMode === "off" ? "active" : "Esc & palette stay on",
        icon: Keyboard,
        run: () => chooseShortcutMode("off"),
      },
    ],
    [goTo, chooseShortcutMode, shortcutMode]
  );

  // Global ⌘K / Ctrl+K listener — toggles the palette from anywhere.
  useEffect(() => {
    function onKeyDown(e: KeyboardEvent) {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setOpen((prev) => {
          if (prev) {
            setQuery("");
          } else {
            captureTrigger();
          }
          return !prev;
        });
      }
    }
    globalThis.addEventListener("keydown", onKeyDown);
    return () => globalThis.removeEventListener("keydown", onKeyDown);
  }, [captureTrigger]);

  // Programmatic open — the header's search affordance dispatches this event
  // so it behaves exactly like pressing ⌘K.
  useEffect(() => {
    function onOpenEvent() {
      captureTrigger();
      setOpen(true);
    }
    globalThis.addEventListener("open-command-palette", onOpenEvent);
    return () =>
      globalThis.removeEventListener("open-command-palette", onOpenEvent);
  }, [captureTrigger]);

  const handleCloseAutoFocus = useCallback((event: Event) => {
    event.preventDefault();
    if (navigatedRef.current) {
      navigatedRef.current = false;
      triggerRef.current = null;
      document.getElementById("main-content")?.focus();
      return;
    }
    const trigger = triggerRef.current;
    triggerRef.current = null;
    if (trigger?.isConnected) {
      trigger.focus();
    }
  }, []);

  return (
    <CommandDialog
      open={open}
      onOpenChange={handleOpenChange}
      title="Command palette"
      description="Jump to a page or search commands."
      showCloseButton={false}
      onCloseAutoFocus={handleCloseAutoFocus}
      className="top-[14vh] max-w-lg rounded-lg border border-el-divider bg-el-raised p-0 font-sans shadow-(--el-shadow-raised)"
    >
      <Command
        loop
        label="Search commands"
        className="rounded-lg bg-el-raised p-0 text-el-ink"
      >
        <div className="flex items-center gap-2 border-b border-el-divider px-2.5 py-2">
          <div className="min-w-0 flex-1">
            <CommandInput
              value={query}
              onValueChange={setQuery}
              placeholder="jump to page… (g+key)"
              aria-label="Search commands"
              wrapperClassName="p-0"
              className="text-[13px] text-el-ink placeholder:text-el-faint"
            />
          </div>
          {/* Platform-aware hint (⌘K on Apple, Ctrl K elsewhere), the same
              markup as the header search affordance. */}
          <PaletteShortcut variant="inline" className="text-el-muted" />
          <button
            type="button"
            onClick={close}
            aria-label="Close command palette"
            className="flex size-9 flex-none items-center justify-center rounded-md text-el-muted transition-colors hover:bg-el-hover hover:text-el-ink focus-ring"
          >
            <X size={14} aria-hidden="true" />
          </button>
        </div>

        <CommandList
          label="Commands"
          className="max-h-80 py-1.5 [&:not(:has([role=option]))]:py-0"
        >
          {commands.map((command) => {
            const Icon = command.icon;
            return (
              <CommandItem
                key={command.id}
                value={command.label}
                keywords={[command.id, ...(command.hint ? [command.hint] : [])]}
                onSelect={() => command.run()}
                className="mx-0 gap-3 rounded-none px-3.5 py-2.5 text-left text-[13px] text-el-secondary transition-colors hover:bg-el-subtle data-[selected=true]:bg-el-subtle data-[selected=true]:text-el-ink data-[selected=true]:shadow-[inset_2px_0_0_rgb(var(--el-accent-strong))]"
              >
                <Icon
                  size={15}
                  className="size-[15px] flex-none text-el-muted group-data-[selected=true]/command-item:text-el-ink"
                  aria-hidden="true"
                />
                <span className="min-w-0 flex-1 truncate">{command.label}</span>
                {command.hint && (
                  <span
                    data-slot="command-shortcut"
                    className="flex-none truncate text-micro text-el-muted"
                  >
                    {command.hint}
                  </span>
                )}
                <ArrowRight
                  size={13}
                  className="size-[13px] flex-none text-el-accent-strong opacity-0 group-data-[selected=true]/command-item:opacity-100"
                  aria-hidden="true"
                />
              </CommandItem>
            );
          })}
        </CommandList>

        <CommandEmpty className="px-3.5 py-6 text-center text-xs text-el-muted">
          No commands match &ldquo;{query}&rdquo;.
        </CommandEmpty>

        {/* Footer hints */}
        <div className="flex items-center gap-4 rounded-b-lg border-t border-el-divider px-3.5 py-2 text-micro text-el-muted">
          <span className="flex items-center gap-1.5">
            <kbd className="rounded-sm border border-el-divider bg-el-subtle px-1.5 py-px text-el-secondary">
              ↑
            </kbd>
            <kbd className="rounded-sm border border-el-divider bg-el-subtle px-1.5 py-px text-el-secondary">
              ↓
            </kbd>
            move
          </span>
          <span className="flex items-center gap-1.5">
            <kbd className="flex items-center rounded-sm border border-el-divider bg-el-subtle px-1.5 py-px text-el-secondary">
              <CornerDownLeft size={10} aria-hidden="true" />
            </kbd>
            open
          </span>
          <span className="flex items-center gap-1.5">
            <kbd className="rounded-sm border border-el-divider bg-el-subtle px-1.5 py-px text-el-secondary">
              esc
            </kbd>
            close
          </span>
        </div>
      </Command>
    </CommandDialog>
  );
}
