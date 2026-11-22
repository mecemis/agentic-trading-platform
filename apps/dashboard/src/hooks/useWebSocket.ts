/**
 * WebSocket hook for real-time portfolio and trading data.
 *
 * Connects to the api-gateway WebSocket endpoint and dispatches
 * messages to the appropriate Zustand stores.
 */
import { useEffect, useRef } from "react";
import { usePortfolioStore } from "@/stores/portfolioStore";

const WS_URL = `${window.location.protocol === "https:" ? "wss:" : "ws:"}//${window.location.host}/ws/dashboard`;

export function useWebSocket() {
  const wsRef = useRef<WebSocket | null>(null);
  const updatePortfolio = usePortfolioStore((s) => s.updateFromSnapshot);

  useEffect(() => {
    const ws = new WebSocket(WS_URL);
    wsRef.current = ws;

    ws.onmessage = (event) => {
      try {
        const msg = JSON.parse(event.data);
        switch (msg.type) {
          case "portfolio.snapshot":
            updatePortfolio(msg.data);
            break;
          // TODO: Add handlers for other message types
          // case "orders.update": ...
          // case "strategies.update": ...
          default:
            break;
        }
      } catch {
        // Ignore malformed messages
      }
    };

    ws.onclose = () => {
      // TODO: Implement reconnect with exponential backoff
      console.warn("WebSocket disconnected");
    };

    return () => {
      ws.close();
    };
  }, [updatePortfolio]);
}
