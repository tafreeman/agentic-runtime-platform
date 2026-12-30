import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { createMemoryRouter, Link, RouterProvider } from "react-router-dom";
import { describe, expect, it } from "vitest";
import { RouteLeaveGuard } from "../components/common/RouteLeaveGuard";
import { useUnsavedChangesGuard } from "../hooks/useUnsavedChangesGuard";

function GuardHarness({ isDirty }: { isDirty: boolean }) {
  useUnsavedChangesGuard(isDirty);
  return null;
}

function RouteGuardPage({ isDirty }: { isDirty: boolean }) {
  return (
    <div>
      <div>Editor page</div>
      <Link to="/other">Go to other</Link>
      <RouteLeaveGuard
        isDirty={isDirty}
        description="Unsaved edits will be lost."
      />
    </div>
  );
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

describe("RouteLeaveGuard", () => {
  it("blocks dirty SPA link navigation and browser Back, resetting on cancel and proceeding on confirm", async () => {
    const router = createMemoryRouter(
      [
        { path: "/start", element: <div>Start page</div> },
        { path: "/editor", element: <RouteGuardPage isDirty={true} /> },
        { path: "/other", element: <div>Other page</div> },
      ],
      { initialEntries: ["/start", "/editor"] },
    );

    render(<RouterProvider router={router} />);
    expect(screen.getByText("Editor page")).toBeInTheDocument();

    // Link navigation is intercepted.
    fireEvent.click(screen.getByRole("link", { name: "Go to other" }));
    expect(await screen.findByRole("alertdialog")).toBeInTheDocument();

    // Cancel keeps user on /editor.
    fireEvent.click(screen.getByRole("button", { name: "Keep editing" }));
    await waitFor(() => {
      expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    });
    expect(router.state.location.pathname).toBe("/editor");

    // Browser Back is intercepted and proceeds on confirm.
    await act(async () => {
      await router.navigate(-1);
    });
    expect(await screen.findByRole("alertdialog")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Discard and leave" }));
    expect(await screen.findByText("Start page")).toBeInTheDocument();
  });

  it("allows SPA navigation without prompting when not dirty", async () => {
    const router = createMemoryRouter(
      [
        { path: "/editor", element: <RouteGuardPage isDirty={false} /> },
        { path: "/other", element: <div>Other page</div> },
      ],
      { initialEntries: ["/editor"] },
    );

    render(<RouterProvider router={router} />);
    fireEvent.click(screen.getByRole("link", { name: "Go to other" }));
    expect(await screen.findByText("Other page")).toBeInTheDocument();
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  });

  it("falls back to beforeunload without crashing when rendered outside a data router", () => {
    render(<RouteLeaveGuard isDirty={true} description="Unsaved edits" />);
    expect(dispatchBeforeUnload().defaultPrevented).toBe(true);
  });
});
