"""The web server, with the made-up city and no internet."""

import asyncio
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bus import app as server
from bus.clock import TORONTO
from bus.drawing import thin
from bus.rules import Rules

from .conftest import NOON


@pytest.fixture
def site(schedule, tmp_path, monkeypatch):
    source = schedule.db.execute("PRAGMA database_list").fetchone()[2]
    (tmp_path / "schedule.db").write_bytes(Path(source).read_bytes())
    Rules([]).save(tmp_path / "rules.json")

    async def nothing(app):
        return

    monkeypatch.setattr(server, "DATA", tmp_path)
    monkeypatch.setattr(server, "watch", nothing)
    monkeypatch.setattr(server, "renew", nothing)
    monkeypatch.setattr("bus.assistant.time.time", lambda: NOON)
    with TestClient(server.app) as client:
        yield client


def test_asking(site):
    found = site.post("/ask", json={"text": "next 501 at queen and spadina"}).json()
    assert found["rows"][0]["route"] == "501"
    before = {"kind": "arrivals", "routes": ["501"], "place": "queen and spadina"}
    found = site.post("/ask", json={"text": "and the 510", "before": before}).json()
    assert [r["route"] for r in found["rows"]] == ["510"]


def test_strange_requests(site):
    assert site.post("/ask", json={"text": ""}).status_code == 422
    assert site.post("/ask", json={"text": "x" * 301}).status_code == 422
    odd = {"kind": "x", "routes": ["'; DROP TABLE stops"], "place": "%%%"}
    assert site.post("/ask", json={"text": "and later?", "before": odd}).status_code == 200
    assert site.get("/stops/nope").status_code == 404
    assert site.get("/../pyproject.toml").status_code == 404


def test_one_visitor_cannot_take_over(site):
    codes = [site.post("/ask", json={"text": "queen and spadina"}).status_code for _ in range(22)]
    assert codes == [200] * 20 + [429] * 2


def test_the_map(site):
    drawing = site.get("/map.json").json()
    assert {line["id"] for line in drawing["lines"]} == {"501", "510"}
    assert len(drawing["stops"]) == 6  # not the broken one, or any that nothing serves
    assert site.get("/vehicles.json").json()["vehicles"] == []
    assert site.get("/healthz").json()["ok"]
    assert "Where is my bus?" in site.get("/").text
    assert json.loads(site.get("/city.json").text)


def test_thinning_keeps_the_corners():
    line = [(0, 0), (0, 1), (0.001, 2), (0, 3), (3, 3)]
    assert thin(line, 0.01) == [(0, 0), (0, 3), (3, 3)]


def test_the_next_schedule_waits_for_its_first_day(schedule, tmp_path, monkeypatch):
    source = Path(schedule.db.execute("PRAGMA database_list").fetchone()[2])
    (tmp_path / "schedule.db").write_bytes(source.read_bytes())
    monkeypatch.setattr(server, "DATA", tmp_path)
    last = datetime.strptime(schedule.last_day, "%Y%m%d").replace(hour=21, tzinfo=TORONTO)
    downloads, waits = [], []

    async def download(client, name):
        downloads.append(name)
        fresh = tmp_path / name
        fresh.write_bytes(source.read_bytes())
        begins = f"{last + timedelta(days=1):%Y%m%d}"
        with closing(sqlite3.connect(fresh)) as db, db:
            db.execute("UPDATE about SET first_day = ?, last_day = '20270301'", (begins,))
        return fresh

    class Clock(datetime):
        @classmethod
        def now(cls, zone=None):
            return last + timedelta(seconds=sum(waits))

    class Stop(Exception):
        pass

    async def sleep(seconds):
        waits.append(seconds)
        if server.app.state.world.schedule.last_day == "20270301":
            raise Stop
        assert len(waits) < 5

    monkeypatch.setattr(server.update, "schedule", download)
    monkeypatch.setattr(server, "datetime", Clock)
    monkeypatch.setattr(server.asyncio, "sleep", sleep)
    server.app.state.model = None
    server.app.state.world = server.World(tmp_path, None)
    with pytest.raises(Stop):
        asyncio.run(server.renew(server.app))
    assert downloads == ["schedule.new.db"]  # only once
    assert 7 * 3600 <= sum(waits[:-1]) < 7 * 3600 + 5  # 9 pm until 4 am


def test_the_next_schedule_takes_over_by_itself(schedule, tmp_path, monkeypatch):
    source = Path(schedule.db.execute("PRAGMA database_list").fetchone()[2])
    (tmp_path / "schedule.db").write_bytes(source.read_bytes())
    monkeypatch.setattr(server, "DATA", tmp_path)
    ends = ["20270103", "20270213"]

    async def download(client, name):
        fresh = tmp_path / name
        fresh.write_bytes(source.read_bytes())
        with closing(sqlite3.connect(fresh)) as db, db:
            db.execute("UPDATE about SET last_day = ?", (ends.pop(0),))
        return fresh

    class LastDay(datetime):
        @classmethod
        def now(cls, zone=None):
            return cls(2027, 2, 13, 9, tzinfo=zone)

    class Stop(Exception):
        pass

    async def sleep(_):
        if not ends:
            raise Stop

    monkeypatch.setattr(server.update, "schedule", download)
    monkeypatch.setattr(server, "datetime", LastDay)
    monkeypatch.setattr(server.asyncio, "sleep", sleep)
    server.app.state.model = None
    server.app.state.world = server.World(tmp_path, None)
    with pytest.raises(Stop):
        asyncio.run(server.renew(server.app))
    world = server.app.state.world
    assert world.schedule.last_day == "20270213"
    assert asyncio.run(world.helper.answer("queen and spadina", NOON)).rows
