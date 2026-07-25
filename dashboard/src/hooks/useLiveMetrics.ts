import { useCallback, useRef, useState } from "react";
import { WS_BASE } from "../lib/api";

export interface LiveTick {
  day: number;
  date: string;
  control: { cumulative_mean_revenue: number; cumulative_conversion_rate: number };
  treatment: { cumulative_mean_revenue: number; cumulative_conversion_rate: number };
  cumulative_conversion_delta: number;
  cumulative_revenue_delta: number;
}

type Status = "idle" | "streaming" | "complete" | "error";

// Replays an experiment day-by-day over the live-metrics WebSocket.
export function useLiveMetrics(experimentId: string | null) {
  const [ticks, setTicks] = useState<LiveTick[]>([]);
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
      setTicks([]);
      setStatus("streaming");
      const ws = new WebSocket(
        `${WS_BASE}/ws/experiments/${experimentId}/live?delay_ms=${delayMs}`,
      );
      wsRef.current = ws;
      ws.onmessage = (ev) => {
        const msg = JSON.parse(ev.data);
        if (msg.type === "tick") setTicks((t) => [...t, msg as LiveTick]);
        else if (msg.type === "complete") { setStatus("complete"); ws.close(); }
        else if (msg.type === "error") { setStatus("error"); ws.close(); }
      };
      ws.onerror = () => setStatus("error");
    },
    [experimentId, stop],
  );

  return { ticks, status, start, stop };
}
