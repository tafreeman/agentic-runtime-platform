import { useCallback, useEffect, useRef } from "react";

interface NodeConfig {
  model?: string;
  system_prompt?: string;
  temperature?: number;
  max_tokens?: number;
  top_p?: number;
  tool_names?: string[];
}

interface UseNodeConfigUpdateOptions {
  runId: string | null;
}

/**
 * Hook for sending node configuration updates to the backend via WebSocket.
 * Uses relative WebSocket URL so Vite proxy can forward to backend.
 */
export function useNodeConfigUpdate({ runId }: UseNodeConfigUpdateOptions) {
  const wsRef = useRef<WebSocket | null>(null);
  const reconnectTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  // Initialize WebSocket connection
  useEffect(() => {
    if (!runId) return;

    // Set on cleanup so a late (async) onclose cannot re-arm the reconnect.
    let disposed = false;

    const connectWs = () => {
      if (disposed) return;
      try {
        // Use relative URL so Vite proxy can forward it through /ws
        // When in dev: ws://localhost:5174/ws/execution/{runId}
        // Vite proxy rewrites to: ws://localhost:8012/ws/execution/{runId}
        const wsUrl = `/ws/execution/${runId}`;
        const protocol = globalThis.location.protocol === "https:" ? "wss:" : "ws:";
        const fullUrl = `${protocol}//${globalThis.location.host}${wsUrl}`;
        
        wsRef.current = new WebSocket(fullUrl);

        wsRef.current.onopen = () => {
          console.log("WebSocket connected for node config updates");
          // Clear any pending reconnect timeout
          if (reconnectTimeoutRef.current) {
            clearTimeout(reconnectTimeoutRef.current);
            reconnectTimeoutRef.current = null;
          }
        };

        wsRef.current.onerror = (error) => {
          console.error("WebSocket error:", error);
        };

        wsRef.current.onclose = () => {
          if (disposed) return;
          console.log("WebSocket closed, will attempt reconnect in 3s");
          // Attempt reconnect after 3 seconds. Pass connectWs directly (it
          // ignores setTimeout's timer arg) to avoid a 5th nested-function level.
          reconnectTimeoutRef.current = setTimeout(connectWs, 3000);
        };
      } catch (error) {
        console.error("Failed to connect WebSocket:", error);
      }
    };

    connectWs();

    return () => {
      disposed = true;
      if (reconnectTimeoutRef.current) {
        clearTimeout(reconnectTimeoutRef.current);
        reconnectTimeoutRef.current = null;
      }
      if (wsRef.current) {
        wsRef.current.onclose = null;
        wsRef.current.onerror = null;
        wsRef.current.close();
        wsRef.current = null;
      }
    };
  }, [runId]);

  const updateNodeConfig = useCallback(
    (stepName: string, config: NodeConfig) => {
      if (wsRef.current?.readyState !== WebSocket.OPEN) {
        console.warn("WebSocket not connected, cannot send config update");
        return;
      }

      const message = {
        type: "node_config_update",
        step_name: stepName,
        config,
      };

      try {
        wsRef.current.send(JSON.stringify(message));
        // Log the step name only: config can contain a system_prompt.
        console.log(`Sent config update for ${stepName}`);
      } catch (error) {
        console.error("Failed to send config update:", error);
      }
    },
    []
  );

  return { updateNodeConfig };
}
