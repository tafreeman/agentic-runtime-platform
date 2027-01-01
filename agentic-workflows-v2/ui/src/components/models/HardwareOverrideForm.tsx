import { useEffect, useId, useState, type RefObject } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle } from "lucide-react";
import { toast } from "sonner";
import {
  deleteHardwareOverride,
  getHardwareOverride,
  putHardwareOverride,
} from "../../api/client";
import type {
  HardwareAcceleratorOverride,
  HardwareOverride,
} from "../../api/hardware";
import { useApiAvailability } from "../../hooks/useApiAvailability";
import { invalidateModelContext } from "../../hooks/useModelProbeQuery";
import { formatApiError } from "../../lib/apiErrors";
import { Button } from "../ui/button";
import { RouteLeaveGuard } from "../common/RouteLeaveGuard";
import { toastFailure } from "../common/toastError";
import { FieldError, useFieldError } from "../el/FieldError";
import InlineError from "../states/InlineError";

// Inline "[edit specs]" form for the SYSTEM PROFILE section — lets the user
// pin RAM/CPU/TOPS/accelerator values so recommendations can be previewed for
// hardware other than what was auto-detected. Saving PUTs the sparse override
// and invalidates the recommendation + probe queries so the page re-derives.

const CARD_CLASS = "rounded-lg border border-el-divider bg-el-surface p-4";
const FIELD_CLASS =
  "h-10 w-full rounded-md border border-el-control-border bg-el-raised px-3 text-[13px] text-el-ink placeholder:text-el-faint focus-ring focus-visible:border-el-focus aria-invalid:border-el-danger aria-invalid:focus-visible:border-el-danger";
const CAPTION_LABEL = "mb-1 block text-xs font-medium text-el-secondary";
const ACCEL_NAME_REQUIRED_MESSAGE =
  "Enter an accelerator name to save accelerator kind, memory, or TOPS.";

/** Parse a numeric field: empty → null, non-numeric → null (field ignored). */
function toNumberOrNull(raw: string): number | null {
  const trimmed = raw.trim();
  if (trimmed === "") return null;
  const value = Number(trimmed);
  return Number.isFinite(value) ? value : null;
}

/** Parse an integer field: empty/non-numeric → null. */
function toIntOrNull(raw: string): number | null {
  const value = toNumberOrNull(raw);
  return value === null ? null : Math.trunc(value);
}

/** Numeric value → editable string ("" when unset). */
function numToField(value: number | null | undefined): string {
  return value == null ? "" : String(value);
}

/** Returns true when a hardware override pins at least one hardware field. */
export function hasActiveHardwareOverride(
  override: HardwareOverride | null | undefined,
): boolean {
  if (!override) return false;
  return (
    override.ram_gb != null ||
    override.cpu_cores_logical != null ||
    override.cpu_cores_physical != null ||
    override.cpu_max_mhz != null ||
    (typeof override.cpu_name === "string" && override.cpu_name.trim() !== "") ||
    override.system_tops != null ||
    (Array.isArray(override.accelerators) && override.accelerators.length > 0)
  );
}

interface HardwareOverrideFieldsProps {
  readonly initial: HardwareOverride | null;
  readonly onClose?: () => void;
  readonly onViewTiers?: () => void;
  readonly onDirtyChange?: (dirty: boolean) => void;
  readonly allowNextNavigationRef?: RefObject<boolean>;
}

function HardwareOverrideFields({
  initial,
  onClose,
  onViewTiers,
  onDirtyChange,
  allowNextNavigationRef,
}: HardwareOverrideFieldsProps) {
  const queryClient = useQueryClient();
  const initialAccelerator = initial?.accelerators?.[0] ?? null;

  const [ramGb, setRamGb] = useState(numToField(initial?.ram_gb));
  const [cpuCores, setCpuCores] = useState(
    numToField(initial?.cpu_cores_logical),
  );
  const [cpuName, setCpuName] = useState(initial?.cpu_name ?? "");
  const [systemTops, setSystemTops] = useState(numToField(initial?.system_tops));
  const [accelKind, setAccelKind] = useState<"gpu" | "npu">(
    initialAccelerator?.kind ?? "gpu",
  );
  const [accelName, setAccelName] = useState(initialAccelerator?.name ?? "");
  const [accelMemory, setAccelMemory] = useState(
    numToField(initialAccelerator?.memory_gb),
  );
  const [accelTops, setAccelTops] = useState(numToField(initialAccelerator?.tops));
  const [pendingClear, setPendingClear] = useState(false);

  const initialAccelKind = initialAccelerator?.kind ?? "gpu";
  const isDirty =
    ramGb !== numToField(initial?.ram_gb) ||
    cpuCores !== numToField(initial?.cpu_cores_logical) ||
    cpuName !== (initial?.cpu_name ?? "") ||
    systemTops !== numToField(initial?.system_tops) ||
    accelKind !== initialAccelKind ||
    accelName !== (initialAccelerator?.name ?? "") ||
    accelMemory !== numToField(initialAccelerator?.memory_gb) ||
    accelTops !== numToField(initialAccelerator?.tops);

  const hasPartialAccelerator =
    accelName.trim() === "" &&
    (accelMemory.trim() !== "" ||
      accelTops.trim() !== "" ||
      (accelKind !== "gpu" && accelKind !== initialAccelKind));
  const accelNameFieldError = useFieldError(
    hasPartialAccelerator ? ACCEL_NAME_REQUIRED_MESSAGE : null,
  );

  const hasActiveOverride = hasActiveHardwareOverride(initial);

  useEffect(() => {
    onDirtyChange?.(isDirty);
  }, [isDirty, onDirtyChange]);

  useEffect(() => {
    return () => {
      onDirtyChange?.(false);
    };
  }, [onDirtyChange]);

  const applyOverride = (override: HardwareOverride | null) => {
    const accelerator = override?.accelerators?.[0] ?? null;
    setRamGb(numToField(override?.ram_gb));
    setCpuCores(numToField(override?.cpu_cores_logical));
    setCpuName(override?.cpu_name ?? "");
    setSystemTops(numToField(override?.system_tops));
    setAccelKind(accelerator?.kind ?? "gpu");
    setAccelName(accelerator?.name ?? "");
    setAccelMemory(numToField(accelerator?.memory_gb));
    setAccelTops(numToField(accelerator?.tops));
  };

  // Both mutations change what the recommendation scorer, probe, and dependent
  // model views see, so the full model context is invalidated on success.
  const invalidateDerived = () => {
    void invalidateModelContext(queryClient);
  };

  const emitSuccessToast = (message: string) => {
    if (onViewTiers) {
      toast.success(message, {
        action: {
          label: "View tiers in Model Router",
          onClick: onViewTiers,
        },
      });
    } else {
      toast.success(message);
    }
  };

  const saveMutation = useMutation({
    mutationFn: (body: HardwareOverride) => putHardwareOverride(body),
    onSuccess: (response) => {
      const nextOverride = response?.override ?? null;
      applyOverride(nextOverride);
      setPendingClear(false);
      queryClient.setQueryData(["hardware-override"], { override: nextOverride });
      invalidateDerived();
      emitSuccessToast("Hardware override saved.");
      onClose?.();
    },
    onError: (err) => {
      toastFailure(err);
    },
  });

  const clearMutation = useMutation({
    mutationFn: () => deleteHardwareOverride(),
    onSuccess: () => {
      applyOverride(null);
      setPendingClear(false);
      queryClient.setQueryData(["hardware-override"], { override: null });
      invalidateDerived();
      emitSuccessToast("Hardware override cleared.");
      onClose?.();
    },
    onError: (err) => {
      toastFailure(err);
    },
  });

  const handleCancel = () => {
    applyOverride(initial);
    setPendingClear(false);
    saveMutation.reset();
    clearMutation.reset();
    onClose?.();
  };

  const { apiDown, reason: apiDownReason } = useApiAvailability();
  const apiDownHintId = useId();
  const busy = saveMutation.isPending || clearMutation.isPending;
  const mutationError = saveMutation.error ?? clearMutation.error;
  // Save / clear write to the API; cancel stays available.
  const mutationsDisabled = busy || apiDown;

  const handleSave = () => {
    if (hasPartialAccelerator) return;
    const cores = toIntOrNull(cpuCores);
    const ram = toNumberOrNull(ramGb);
    const tops = toNumberOrNull(systemTops);
    const name = cpuName.trim();
    const acceleratorName = accelName.trim();
    const acceleratorMemory = toNumberOrNull(accelMemory);
    const acceleratorTops = toNumberOrNull(accelTops);
    const accelerator: HardwareAcceleratorOverride | null =
      acceleratorName === ""
        ? null
        : {
            kind: accelKind,
            name: acceleratorName,
            ...(acceleratorMemory !== null
              ? { memory_gb: acceleratorMemory }
              : {}),
            ...(acceleratorTops !== null ? { tops: acceleratorTops } : {}),
          };
    const override: HardwareOverride = {
      ...(name !== "" ? { cpu_name: name } : {}),
      ...(cores !== null ? { cpu_cores_logical: cores } : {}),
      ...(ram !== null ? { ram_gb: ram } : {}),
      ...(tops !== null ? { system_tops: tops } : {}),
      ...(accelerator !== null ? { accelerators: [accelerator] } : {}),
    };
    saveMutation.mutate(override);
  };

  return (
    <div data-testid="hardware-override-form" className={CARD_CLASS}>
      <div className="mb-3">
        <h2 className="m-0 font-sans text-[15px] font-semibold text-el-ink">Hardware override</h2>
        <p className="mt-0.5 text-xs text-el-muted">
          Pins these values over live detection. Leave a field empty to keep
          the detected value.
        </p>
      </div>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <label className="block">
          <span className={CAPTION_LABEL}>RAM (GB)</span>
          <input
            type="number" min="0" step="1"
            data-testid="spec-ram-gb"
            value={ramGb}
            onChange={(event) => setRamGb(event.target.value)}
            className={FIELD_CLASS}
          />
        </label>
        <label className="block">
          <span className={CAPTION_LABEL}>CPU threads</span>
          <input
            type="number" min="0" step="1"
            data-testid="spec-cpu-cores"
            value={cpuCores}
            onChange={(event) => setCpuCores(event.target.value)}
            className={FIELD_CLASS}
          />
        </label>
        <label className="block">
          <span className={CAPTION_LABEL}>CPU name</span>
          <input
            type="text"
            data-testid="spec-cpu-name"
            value={cpuName}
            onChange={(event) => setCpuName(event.target.value)}
            className={FIELD_CLASS}
          />
        </label>
        <label className="block">
          <span className={CAPTION_LABEL}>System TOPS</span>
          <input
            type="number" min="0" step="0.1"
            data-testid="spec-system-tops"
            value={systemTops}
            onChange={(event) => setSystemTops(event.target.value)}
            className={FIELD_CLASS}
          />
        </label>
      </div>
      <div className="mt-3 border-t border-el-divider pt-3">
        <p className="mb-2 text-xs text-el-muted">
          Accelerator override. Enter a name to save kind, memory, or TOPS.
        </p>
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <label className="block">
            <span className={CAPTION_LABEL}>Accelerator kind</span>
            <select
              data-testid="spec-accel-kind"
              value={accelKind}
              onChange={(event) =>
                setAccelKind(event.target.value === "npu" ? "npu" : "gpu")
              }
              className={FIELD_CLASS}
            >
              <option value="gpu">gpu</option>
              <option value="npu">npu</option>
            </select>
          </label>
          <label className="block">
            <span className={CAPTION_LABEL}>Accelerator name</span>
            <input
              type="text"
              data-testid="spec-accel-name"
              value={accelName}
              onChange={(event) => setAccelName(event.target.value)}
              placeholder="leave empty for none"
              className={FIELD_CLASS}
              {...accelNameFieldError.controlProps}
            />
          </label>
          <label className="block">
            <span className={CAPTION_LABEL}>Accelerator memory (GB)</span>
            <input
              type="number" min="0" step="1"
              data-testid="spec-accel-memory"
              value={accelMemory}
              onChange={(event) => setAccelMemory(event.target.value)}
              className={FIELD_CLASS}
            />
          </label>
          <label className="block">
            <span className={CAPTION_LABEL}>Accelerator TOPS</span>
            <input
              type="number" min="0" step="0.1"
              data-testid="spec-accel-tops"
              value={accelTops}
              onChange={(event) => setAccelTops(event.target.value)}
              className={FIELD_CLASS}
            />
          </label>
        </div>
        <FieldError
          id={accelNameFieldError.errorId}
          as="div"
          data-testid="accel-name-error"
          className="mt-2 flex items-center gap-1.5 text-xs text-el-danger"
        >
          {hasPartialAccelerator ? (
            <>
              <AlertTriangle aria-hidden="true" className="size-3.5 shrink-0" />
              <span>{ACCEL_NAME_REQUIRED_MESSAGE}</span>
            </>
          ) : null}
        </FieldError>
      </div>

      {mutationError && (
        <div role="alert" className="mt-3 text-xs text-el-danger">
          failed to update hardware override: {formatApiError(mutationError)}
        </div>
      )}

      <div className="mt-4 flex flex-wrap items-center gap-2">
        <Button
          type="button"
          size="sm"
          data-testid="save-specs"
          aria-label="Save hardware override"
          aria-busy={saveMutation.isPending || undefined}
          aria-describedby={apiDown ? apiDownHintId : undefined}
          onClick={handleSave}
          disabled={mutationsDisabled || !isDirty || hasPartialAccelerator}
        >
          {saveMutation.isPending ? "Saving..." : "Save"}
        </Button>
        <Button
          type="button"
          size="sm"
          variant="outline"
          data-testid="clear-specs"
          aria-label="Clear hardware override"
          aria-busy={clearMutation.isPending || undefined}
          aria-describedby={apiDown ? apiDownHintId : undefined}
          onClick={() => setPendingClear(true)}
          disabled={mutationsDisabled || !hasActiveOverride}
        >
          {clearMutation.isPending ? "Clearing..." : "Clear"}
        </Button>
        <Button
          type="button"
          size="sm"
          variant="ghost"
          aria-label="Cancel editing hardware specs"
          onClick={handleCancel}
          disabled={busy || !isDirty}
        >
          Cancel
        </Button>
        {isDirty && (
          <span className="ml-1 text-xs font-semibold text-el-warning">
            Unsaved changes
          </span>
        )}
      </div>
      {pendingClear && (
        <div
          role="alert"
          data-testid="clear-specs-confirm"
          className="mt-3 flex flex-wrap items-center gap-2 border-l-2 border-el-danger bg-el-danger-soft px-3 py-2 text-xs text-el-ink"
        >
          <span className="mr-auto">
            Clear active hardware override and return to detected specs?
          </span>
          <Button
            type="button"
            variant="outline"
            size="xs"
            aria-label="Cancel clearing hardware override"
            disabled={busy}
            onClick={() => setPendingClear(false)}
          >
            Cancel
          </Button>
          <Button
            type="button"
            variant="destructive"
            size="xs"
            data-testid="confirm-clear-specs"
            aria-busy={clearMutation.isPending || undefined}
            aria-describedby={apiDown ? apiDownHintId : undefined}
            disabled={mutationsDisabled}
            onClick={() => clearMutation.mutate()}
          >
            {clearMutation.isPending ? "Clearing..." : "Confirm clear"}
          </Button>
        </div>
      )}
      {apiDown && (
        <p id={apiDownHintId} className="mt-2 text-micro text-el-muted">
          Saving is unavailable: {apiDownReason}
        </p>
      )}
      {!onDirtyChange && (
        <RouteLeaveGuard
          isDirty={isDirty}
          description="You have unsaved changes in Hardware override. Leaving this page will discard them."
          confirmLabel="Discard and leave"
          shouldBlock={() => !allowNextNavigationRef?.current}
        />
      )}
    </div>
  );
}

interface HardwareOverrideFormProps {
  readonly onClose?: () => void;
  readonly onViewTiers?: () => void;
  readonly onDirtyChange?: (dirty: boolean) => void;
  readonly allowNextNavigationRef?: RefObject<boolean>;
}

/**
 * Loads the persisted override, then hands off to the editable fields.
 * Rendering the fields only after the GET settles lets useState initializers
 * prefill from the fetched values without effect-based state adoption.
 */
export default function HardwareOverrideForm({
  onClose,
  onViewTiers,
  onDirtyChange,
  allowNextNavigationRef,
}: Readonly<HardwareOverrideFormProps> = {}) {
  const { data, isLoading, error, refetch } = useQuery({
    queryKey: ["hardware-override"],
    queryFn: getHardwareOverride,
  });

  if (isLoading) {
    return (
      <div className={`${CARD_CLASS} text-sm text-el-muted`}>
        loading hardware override…
      </div>
    );
  }
  if (error) {
    return (
      <InlineError
        message="Couldn't load hardware override."
        error={error}
        onRetry={() => void refetch()}
      />
    );
  }
  return (
    <HardwareOverrideFields
      initial={data?.override ?? null}
      onClose={onClose}
      onViewTiers={onViewTiers}
      onDirtyChange={onDirtyChange}
      allowNextNavigationRef={allowNextNavigationRef}
    />
  );
}
