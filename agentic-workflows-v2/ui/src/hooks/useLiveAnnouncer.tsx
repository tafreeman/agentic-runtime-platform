import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";

export type AnnouncementPoliteness = "polite" | "assertive";

export interface AnnounceOptions {
  /** Live-region channel. Defaults to `"polite"`. */
  politeness?: AnnouncementPoliteness;
  /** Optional debounce delay in milliseconds for high-frequency updates. */
  debounceMs?: number;
}

export type AnnounceFn = (message: string, options?: AnnounceOptions) => void;

export interface LiveAnnouncerContextValue {
  announce: AnnounceFn;
}

const LiveAnnouncerContext = createContext<LiveAnnouncerContextValue>({
  announce: () => {},
});

/**
 * Shell-level screen-reader live announcer.
 *
 * Keeps two screen-reader-only live regions permanently mounted across route
 * transitions: a polite `role="status"` channel for non-blocking updates
 * (filter counts, copy confirmations, pending/success notices) and an
 * assertive `role="alert"` channel for errors and validation failures.
 *
 * Supports per-channel debouncing and clears/re-sets text on consecutive
 * identical announcements so assistive technologies speak repeated
 * confirmations (such as clicking CopyId twice).
 */
export function LiveAnnouncerProvider({ children }: { children: ReactNode }) {
  const [politeMessage, setPoliteMessage] = useState("");
  const [assertiveMessage, setAssertiveMessage] = useState("");

  const lastMessageRef = useRef<Record<AnnouncementPoliteness, string>>({
    polite: "",
    assertive: "",
  });
  const debounceTimerRef = useRef<
    Record<AnnouncementPoliteness, ReturnType<typeof setTimeout> | null>
  >({
    polite: null,
    assertive: null,
  });
  const repeatTimerRef = useRef<
    Record<AnnouncementPoliteness, ReturnType<typeof setTimeout> | null>
  >({
    polite: null,
    assertive: null,
  });

  useEffect(() => {
    const debounceTimers = debounceTimerRef.current;
    const repeatTimers = repeatTimerRef.current;
    return () => {
      for (const channel of ["polite", "assertive"] as const) {
        if (debounceTimers[channel] !== null) {
          clearTimeout(debounceTimers[channel]);
        }
        if (repeatTimers[channel] !== null) {
          clearTimeout(repeatTimers[channel]);
        }
      }
    };
  }, []);

  const commit = useCallback(
    (politeness: AnnouncementPoliteness, message: string) => {
      const setMessage =
        politeness === "assertive" ? setAssertiveMessage : setPoliteMessage;

      if (repeatTimerRef.current[politeness] !== null) {
        clearTimeout(repeatTimerRef.current[politeness]);
        repeatTimerRef.current[politeness] = null;
      }

      if (lastMessageRef.current[politeness] === message) {
        setMessage("");
        repeatTimerRef.current[politeness] = setTimeout(() => {
          repeatTimerRef.current[politeness] = null;
          setMessage(message);
        }, 0);
        return;
      }

      lastMessageRef.current[politeness] = message;
      setMessage(message);
    },
    []
  );

  const announce = useCallback<AnnounceFn>(
    (rawMessage, options) => {
      const message = rawMessage.trim();
      if (!message) return;

      const politeness: AnnouncementPoliteness =
        options?.politeness ?? "polite";
      const debounceMs = options?.debounceMs ?? 0;

      if (debounceTimerRef.current[politeness] !== null) {
        clearTimeout(debounceTimerRef.current[politeness]);
        debounceTimerRef.current[politeness] = null;
      }

      if (debounceMs > 0) {
        debounceTimerRef.current[politeness] = setTimeout(() => {
          debounceTimerRef.current[politeness] = null;
          commit(politeness, message);
        }, debounceMs);
        return;
      }

      commit(politeness, message);
    },
    [commit]
  );

  const value = useMemo(() => ({ announce }), [announce]);

  return (
    <LiveAnnouncerContext.Provider value={value}>
      {children}
      <div
        role="status"
        aria-live="polite"
        aria-atomic="true"
        data-testid="live-announcer-polite"
        className="sr-only"
      >
        {politeMessage}
      </div>
      <div
        role="alert"
        aria-live="assertive"
        aria-atomic="true"
        data-testid="live-announcer-assertive"
        className="sr-only"
      >
        {assertiveMessage}
      </div>
    </LiveAnnouncerContext.Provider>
  );
}

// eslint-disable-next-line react-refresh/only-export-components
export function useLiveAnnouncer(): LiveAnnouncerContextValue {
  return useContext(LiveAnnouncerContext);
}
