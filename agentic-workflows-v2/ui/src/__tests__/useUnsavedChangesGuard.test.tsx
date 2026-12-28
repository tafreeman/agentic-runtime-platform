import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { useUnsavedChangesGuard } from "../hooks/useUnsavedChangesGuard";

function GuardHarness({ isDirty }: { isDirty: boolean }) {
  useUnsavedChangesGuard(isDirty);
  return null;
}

function dispatchBeforeUnload(): BeforeUnloadEvent {
  const event = new Event("beforeunload", { cancelable: true }) as BeforeUnloadEvent;
  window.dispatchEvent(event);
  return event;
}

describe("useUnsavedChangesGuard", () => {
  it("does not prevent beforeunload when not dirty", () => {
    render(<GuardHarness isDirty={false} />);
    const event = dispatchBeforeUnload();
    expect(event.defaultPrevented).toBe(false);
  });

  it("prevents beforeunload while dirty and cleans up when clean or unmounted", () => {
    const { rerender, unmount } = render(<GuardHarness isDirty={true} />);

    const dirtyEvent = dispatchBeforeUnload();
    expect(dirtyEvent.defaultPrevented).toBe(true);

    rerender(<GuardHarness isDirty={false} />);
    const cleanEvent = dispatchBeforeUnload();
    expect(cleanEvent.defaultPrevented).toBe(false);

    rerender(<GuardHarness isDirty={true} />);
    expect(dispatchBeforeUnload().defaultPrevented).toBe(true);

    unmount();
    expect(dispatchBeforeUnload().defaultPrevented).toBe(false);
  });
});
