"""Tells the dashboard when there are new results.

Every build of the models leaves a note of when it was (see dbt_build.py), whoever started
it: this API, `make dbt-build`, or `kafka-consume --follow`, which does so every few
seconds. Those are other programs, so nobody calls us. But each of them changes the
warehouse file, and looking at its date once a second costs nothing.

Protocol: connect to /ws/updates. One message right away, and one after every build:
  {"built_at": "2026-06-21T14:03:22.518204Z"}
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool

import db

router = APIRouter()

_EVERY_S = 1.0


def _changed_at() -> int | None:
    return db.DUCKDB_PATH.stat().st_mtime_ns if db.DUCKDB_PATH.exists() else None


@router.websocket("/ws/updates")
async def updates(websocket: WebSocket):
    await websocket.accept()
    try:
        await _tell_about_builds(websocket)
    except WebSocketDisconnect:
        pass                    # the page was closed


async def _tell_about_builds(websocket: WebSocket) -> None:
    seen = told = None
    while True:
        changed_at = _changed_at()
        if changed_at != seen:
            try:
                # In a thread: while a build is running, this waits for its end.
                built_at = await run_in_threadpool(db.last_build)
                seen = changed_at
            except db.WarehouseUnavailable:     # it takes longer, so look again
                built_at = None
            if built_at and built_at != told:
                await websocket.send_json({"built_at": built_at})
                told = built_at
        try:
            # The dashboard never says anything, but this way we hear when it is gone.
            message = await asyncio.wait_for(websocket.receive(), _EVERY_S)
            if message["type"] == "websocket.disconnect":
                raise WebSocketDisconnect
        except TimeoutError:
            pass
