"""An open dashboard hears about every build, whoever started it."""
import asyncio
from datetime import datetime

import pytest
from fastapi import WebSocketDisconnect
from fastapi.testclient import TestClient

import db
from api.main import app
from api.ws import updates
from dbt_build import run_dbt_build


@pytest.fixture(autouse=True)
def impatient(monkeypatch):
    monkeypatch.setattr(updates, "_EVERY_S", 0.02)


class Browser:
    """The other end of the connection."""

    def __init__(self):
        self.told, self.gone = asyncio.Queue(), False

    async def accept(self):
        pass

    async def send_json(self, message):
        if self.gone:
            raise WebSocketDisconnect
        self.told.put_nowait(message["built_at"])

    async def receive(self):
        while not self.gone:
            await asyncio.sleep(0.001)
        return {"type": "websocket.disconnect"}

    async def hears(self):
        return await asyncio.wait_for(self.told.get(), 10)


def _watch(scenario):
    """Run ``scenario(browser)`` while the browser is connected. It may not miss a message."""
    async def run():
        browser = Browser()
        connection = asyncio.create_task(updates.updates(browser))
        await scenario(browser)
        assert browser.told.empty()
        browser.gone = True
        await asyncio.wait_for(connection, 10)      # it notices, and ends

    asyncio.run(run())


def _build(moment):
    """What a build leaves behind. One that fails leaves no note."""
    with db.write_conn() as con:
        con.execute("delete from raw.last_build")
        if moment:
            con.execute("insert into raw.last_build (built_at) values (?)", [moment])


async def _some_rounds():
    await asyncio.sleep(0.2)


def test_a_build_by_another_program_is_announced(warehouse_copy, tmp_path):
    with TestClient(app).websocket_connect("/ws/updates") as ws:
        before = datetime.fromisoformat(ws.receive_json()["built_at"])
        run_dbt_build(db.DUCKDB_PATH, work_dir=tmp_path)
        after = datetime.fromisoformat(ws.receive_json()["built_at"])
    assert after > before
    assert TestClient(app).get("/health").json()["built_at"] == after.isoformat().replace("+00:00", "Z")


def test_only_builds_are_announced(warehouse_copy):
    async def scenario(browser):
        await browser.hears()
        with db.write_conn() as con:                        # new data, but no new results
            con.execute("update raw.experiments set name = 'Renamed'")
        await _some_rounds()
        _build(None)                                        # a build that failed
        await _some_rounds()
        _build("2030-01-01 12:00:00")
        assert await browser.hears() == "2030-01-01T12:00:00Z"
        await _some_rounds()
        _build("2030-01-01 12:00:09.5")
        assert await browser.hears() == "2030-01-01T12:00:09.500000Z"
        await _some_rounds()

    _watch(scenario)


def test_it_waits_for_the_first_build(warehouse_copy):
    with db.write_conn() as con:
        con.execute("drop table raw.last_build")            # an older warehouse
    old = warehouse_copy.rename(warehouse_copy.with_name("elsewhere"))

    async def scenario(browser):
        await _some_rounds()                                # there is no warehouse
        old.rename(warehouse_copy)
        await _some_rounds()                                # there is one, without a note
        _build("2030-01-01 12:00:00")
        assert await browser.hears() == "2030-01-01T12:00:00Z"

    _watch(scenario)


def test_a_busy_warehouse_is_asked_again(warehouse_copy, monkeypatch):
    last_build, answers = db.last_build, [db.WarehouseUnavailable("busy")] * 3

    def busy():
        if answers:
            raise answers.pop()
        return last_build()

    monkeypatch.setattr(db, "last_build", busy)

    async def scenario(browser):
        assert await browser.hears() == last_build()
        assert not answers

    _watch(scenario)


def test_a_page_that_is_closed_during_a_build_is_no_error(warehouse_copy, monkeypatch):
    browsers, last_build = [], db.last_build

    def meanwhile():
        browsers[0].gone = True
        return last_build()

    async def scenario(browser):
        browsers.append(browser)
        await _some_rounds()

    monkeypatch.setattr(db, "last_build", meanwhile)
    _watch(scenario)
