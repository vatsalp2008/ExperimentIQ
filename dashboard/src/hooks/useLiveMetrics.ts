import { useCallback, useRef, useState } from "react";
import { WS_BASE, type DayReading } from "../lib/api";

type Status = "idle" | "streaming" | "complete" | "error";

// Replays an experiment day-by-day over the live-metrics WebSocket.
export function useLiveMetrics(experimentId: string | null) {
  const [days, setDays] = useState<DayReading[]>([]);
  const [status, setStatus] = useState<Status>("idle");
  const wsRef = useRef<WebSocket | null>(null);

  const stop = useCallback(() => {
    wsRef.current?.close();
    wsRef.current = null;
  }, []);

  const start = useCallback(
    (delayMs = 250) => {
      if (!experimentId) return;
      stop();
      setDays([]);
      setStatus("streaming");
      const ws = new WebSocket(
        `${WS_BASE}/ws/experiments/${experimentId}/live?delay_ms=${delayMs}`,
      );
      wsRef.current = ws;
      ws.onmessage = (ev) => {
        const msg = JSON.parse(ev.data);
        if (msg.type === "tick") setDays((d) => [...d, msg as DayReading]);
        else if (msg.type === "complete") { setStatus("complete"); ws.close(); }
        else if (msg.type === "error") { setStatus("error"); ws.close(); }
      };
      ws.onerror = () => setStatus("error");
    },
    [experimentId, stop],
  );

  return { days, status, start, stop };
}
