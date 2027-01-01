"""Live-metrics WebSocket.

Replays an experiment day by day. After each day it sends what the primary metric
shows with all data up to then, so a dashboard can animate the experiment filling in
and watch the effect settle, or a novelty effect fade. The numbers come from the
warehouse; no live event stream is needed.

Protocol: connect to /ws/experiments/{experiment_id}/live?delay_ms=300
Each frame:
  {"type": "tick", "day": 1, "date": "2026-06-01", "n_users": 3005, "estimate": 0.002,
   "ci_lower": -0.011, "ci_upper": 0.015, "p_value": 0.77, "always_valid_p": 1.0}
Final frame: {"type": "complete"}, or {"type": "error", "detail": ...} if there is
nothing to replay.
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool

import analysis
from api.schemas import DayOut
from db import WarehouseUnavailable, marts_exist

router = APIRouter()


def _days(experiment_id: str) -> list[dict]:
    if not marts_exist():
        raise ValueError("warehouse not built")
    return [
        DayOut(**vars(day)).model_dump(mode="json")
        for day in analysis.sequential_readout(experiment_id).days
    ]


@router.websocket("/ws/experiments/{experiment_id}/live")
async def live_metrics(websocket: WebSocket, experiment_id: str, delay_ms: int = 300):
    await websocket.accept()
    try:
        try:
            # In a thread: opening a connection can wait for a load to finish, and
            # waiting here would freeze every other request along with it.
            days = await run_in_threadpool(_days, experiment_id)
        except (ValueError, WarehouseUnavailable) as e:
            await websocket.send_json({"type": "error", "detail": str(e)})
        else:
            for day in days:
                await websocket.send_json({"type": "tick", **day})
                await asyncio.sleep(max(delay_ms, 0) / 1000)
            await websocket.send_json({"type": "complete"})
        await websocket.close()
    except WebSocketDisconnect:
        return
