"""Live-metrics WebSocket.

Replays an experiment day by day, pushing the CUMULATIVE metric values per
variant after each day so a dashboard can animate the experiment filling in and
watch the treatment effect stabilise (or a novelty effect decay). Reads the
`metric_timeseries` mart; no live event stream is needed.

Protocol: connect to /ws/experiments/{experiment_id}/live?delay_ms=300
Each frame:
  {"type":"tick","day":N,"date":..., "control":{...}, "treatment":{...},
   "cumulative_conversion_delta":..., "cumulative_revenue_delta":...}
Final frame: {"type":"complete"}
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool

from db import marts_exist, read_conn

router = APIRouter()


def _daily_rows(experiment_id: str) -> list[tuple] | None:
    """Daily metrics per variant, or None if the warehouse has not been built."""
    if not marts_exist():
        return None
    with read_conn() as con:
        return con.execute(
            "select event_date, variant, active_users, revenue, conversion_rate "
            "from metric_timeseries where experiment_id = ? order by event_date, variant",
            [experiment_id],
        ).fetchall()


@router.websocket("/ws/experiments/{experiment_id}/live")
async def live_metrics(websocket: WebSocket, experiment_id: str, delay_ms: int = 300):
    await websocket.accept()

    # In a thread: opening a connection can wait for a load to finish, and waiting
    # here would freeze every other request along with it.
    rows = await run_in_threadpool(_daily_rows, experiment_id)
    if rows is None:
        await websocket.send_json({"type": "error", "detail": "warehouse not built"})
        await websocket.close()
        return

    if not rows:
        await websocket.send_json({"type": "error", "detail": "no data for experiment"})
        await websocket.close()
        return

    # Group daily rows by date, preserving order.
    by_date: dict = {}
    for event_date, variant, users, rev, conv in rows:
        by_date.setdefault(str(event_date), {})[variant] = {
            "active_users": users, "revenue": rev, "conversion_rate": conv,
        }

    # Running (cumulative) weighted averages per variant.
    cum = {
        "control": {"users": 0, "rev": 0.0, "conv": 0.0},
        "treatment": {"users": 0, "rev": 0.0, "conv": 0.0},
    }
    delay = max(delay_ms, 0) / 1000.0

    try:
        for day, (date, variants) in enumerate(by_date.items()):
            snapshot = {}
            for arm in ("control", "treatment"):
                d = variants.get(arm)
                if d and d["active_users"]:
                    prev_u = cum[arm]["users"]
                    u = d["active_users"]
                    # Weighted running mean of the per-user daily metrics.
                    cum[arm]["rev"] = (cum[arm]["rev"] * prev_u + d["revenue"] * u) / (prev_u + u)
                    cum[arm]["conv"] = (cum[arm]["conv"] * prev_u + d["conversion_rate"] * u) / (prev_u + u)
                    cum[arm]["users"] = prev_u + u
                snapshot[arm] = {
                    "cumulative_users": cum[arm]["users"],
                    "cumulative_mean_revenue": round(cum[arm]["rev"], 4),
                    "cumulative_conversion_rate": round(cum[arm]["conv"], 5),
                }

            await websocket.send_json({
                "type": "tick",
                "day": day,
                "date": date,
                "control": snapshot["control"],
                "treatment": snapshot["treatment"],
                "cumulative_conversion_delta": round(
                    cum["treatment"]["conv"] - cum["control"]["conv"], 5
                ),
                "cumulative_revenue_delta": round(
                    cum["treatment"]["rev"] - cum["control"]["rev"], 4
                ),
            })
            if delay:
                await asyncio.sleep(delay)

        await websocket.send_json({"type": "complete"})
        await websocket.close()
    except WebSocketDisconnect:
        return
