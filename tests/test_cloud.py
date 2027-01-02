"""The version for AWS Lambda, with a pretend S3 and no internet."""

import asyncio
import base64
import gzip
import io
import json
import sqlite3
from collections import defaultdict, deque
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest

from bus import app as server
from bus import cloud, feed, guard
from bus.clock import TORONTO
from bus.live import City
from bus.rules import Rules

from .conftest import NOON


class Files:
    """As much of S3 as the app uses."""

    class exceptions:
        class ClientError(Exception):
            pass

    def __init__(self):
        self.kept = {}

    def list_objects_v2(self, Bucket, Prefix):
        found = sorted(k for k in self.kept if k.startswith(Prefix))
        return {"Contents": [{"Key": k} for k in found], "KeyCount": len(found)}

    def get_object(self, Bucket, Key):
        return {"Body": io.BytesIO(self.kept[Key])}

    def put_object(self, Bucket, Key, Body, **_):
        self.kept[Key] = Body

    def delete_object(self, Bucket, Key):
        del self.kept[Key]

    def upload_file(self, path, bucket, key):
        self.kept[key] = Path(path).read_bytes()

    def download_file(self, bucket, key, path):
        if key not in self.kept:
            raise self.exceptions.ClientError
        Path(path).write_bytes(self.kept[key])


@pytest.fixture
def source(schedule):
    return Path(schedule.db.execute("PRAGMA database_list").fetchone()[2])


@pytest.fixture
def files(monkeypatch, tmp_path, source, schedule):
    files = Files()
    first, last = schedule.first_day, schedule.last_day
    files.kept[cloud.key(first, last)] = gzip.compress(source.read_bytes())
    monkeypatch.setattr(cloud, "s3", files)
    monkeypatch.setattr(cloud, "HERE", tmp_path / "here")
    monkeypatch.setattr(server, "QUESTIONS", server.QUESTIONS)  # put back afterwards
    monkeypatch.setattr(cloud, "_checked", {"schedule": 0.0, "live": 0.0, "alerts": 0.0})
    monkeypatch.setattr(cloud.state, "world", None, raising=False)
    monkeypatch.setattr(cloud.state, "asked", defaultdict(deque), raising=False)
    monkeypatch.setattr(cloud.state, "model", None, raising=False)
    asyncio.set_event_loop(cloud.loop)
    monkeypatch.setattr(cloud.time, "time", lambda: NOON)
    yield files
    if cloud.state.world:
        cloud.state.world.schedule.db.close()


@pytest.fixture
def looks(monkeypatch):
    """Counts the looks at the live feeds."""
    looks = []

    async def snapshot(client):
        looks.append(1)
        return feed.Snapshot(NOON)

    async def alerts(client, now):
        return []

    monkeypatch.setattr(feed, "snapshot", snapshot)
    monkeypatch.setattr(feed, "current_alerts", alerts)
    return looks


def call(path, body=None):
    http = {"method": "POST" if body else "GET", "path": path, "sourceIp": "1.2.3.4"}
    event = {
        "version": "2.0",
        "rawPath": path,
        "rawQueryString": "",
        "headers": {"host": "x", "content-type": "application/json"},
        "requestContext": {"http": http, "domainName": "x", "stage": "$default"},
        "isBase64Encoded": bool(body),
    }
    if body:
        event["body"] = base64.b64encode(json.dumps(body).encode()).decode()
    reply = cloud.web(event, None)
    return reply["statusCode"], json.loads(reply["body"]), reply["headers"]


def test_it_answers_and_looks_only_once(files, looks):
    code, found, headers = call("/vehicles.json")
    assert code == 200 and found["fresh"]
    assert "s-maxage=10" in headers["cache-control"]
    code, found, _ = call("/ask", {"text": "next 501 at queen and spadina"})
    assert code == 200 and found["rows"][0]["route"] == "501"
    assert len(looks) == 1


def test_it_still_answers_without_live_news(files, monkeypatch):
    async def broken(*_):
        raise ConnectionError

    monkeypatch.setattr(feed, "snapshot", broken)
    monkeypatch.setattr(feed, "current_alerts", broken)
    assert not call("/vehicles.json")[1]["fresh"]
    assert call("/ask", {"text": "next 501 at queen and spadina"})[1]["rows"]


def test_a_schedule_waits_until_it_begins():
    two = [("20261220", "20270102"), ("20270103", "20270213")]
    at = lambda day, hour: datetime(2027, 1, day, hour, tzinfo=TORONTO).timestamp()  # noqa: E731
    assert cloud.best(two, at(2, 12)) == two[0]
    assert cloud.best(two, at(3, 2)) == two[0]  # last night's buses are still running
    assert cloud.best(two, at(3, 5)) == two[1]
    assert cloud.best(two[1:], at(1, 12)) == two[1]
    assert cloud.best([], at(1, 12)) is None


def test_a_running_copy_changes_to_the_next_schedule(files, source, schedule):
    cloud.prepare(NOON)
    first = cloud.state.world
    cloud.prepare(NOON + 60)
    assert cloud.state.world is first
    changed = cloud.HERE.parent / "next.db"
    changed.write_bytes(source.read_bytes())
    begins, ends = f"{int(schedule.last_day) + 1}", "20270301"
    with closing(sqlite3.connect(changed)) as db, db:
        db.execute("UPDATE about SET first_day = ?, last_day = ?", (begins, ends))
    files.kept[cloud.key(begins, ends)] = gzip.compress(changed.read_bytes())
    cloud.prepare(NOON + 120)
    assert cloud.state.world is first
    cloud.prepare(server.begins(begins) + 60)
    assert cloud.state.world.schedule.last_day == ends


def test_renewing(files, source, schedule, monkeypatch):
    downloads = []

    async def download(client, name, folder):
        downloads.append(name)
        (folder / name).write_bytes(source.read_bytes())
        return folder / name

    async def rules(client, folder):
        Rules([]).save(folder / "rules.json")

    monkeypatch.setattr(cloud.update, "schedule", download)
    monkeypatch.setattr(cloud.update, "rules", rules)
    have = (schedule.first_day, schedule.last_day)
    cloud.renew({}, None)
    assert not downloads  # tomorrow is covered already
    files.kept.clear()
    files.kept[cloud.key("20260101", "20260201")] = b"old"
    assert cloud.renew({}, None) == {"schedules": [have]}
    assert len(json.loads(gzip.decompress(files.kept[cloud.MAP]))["stops"]) == 6
    assert cloud.RULES in files.kept
    assert not cloud.HERE.exists()
    cloud.prepare(NOON)
    assert isinstance(cloud.state.world.city, City)


class Amazon:
    """The two Amazon services that the guard talks to."""

    def __init__(self, milliseconds=0, requests=0, allowed=None):
        self.sums = {"Duration": milliseconds, "Invocations": requests}
        self.allowed = allowed

    def get_metric_statistics(self, MetricName, StartTime, **_):
        assert StartTime == datetime(2027, 1, 1, tzinfo=UTC)
        if self.sums is None:
            raise ConnectionError
        return {"Datapoints": [{"Sum": self.sums[MetricName]}]}

    def get_function_concurrency(self, FunctionName):
        return {} if self.allowed is None else {"ReservedConcurrentExecutions": self.allowed}

    def put_function_concurrency(self, FunctionName, ReservedConcurrentExecutions):
        self.allowed = ReservedConcurrentExecutions

    def delete_function_concurrency(self, FunctionName):
        self.allowed = None


def look(amazon, copies="2"):
    settings = {"WEB": "web", "COPIES": copies, "FUNCTIONS": "web=1024"}
    return guard.check(amazon, amazon, settings, datetime(2027, 1, 20, tzinfo=UTC))["on"]


def test_the_guard_turns_the_app_off_before_it_costs_anything():
    fine = Amazon(milliseconds=199_000_000, requests=1000, allowed=2)
    assert look(fine) and fine.allowed == 2
    for much in (Amazon(milliseconds=200_000_000, allowed=2), Amazon(requests=500_000, allowed=2)):
        assert not look(much) and much.allowed == 0


def test_the_guard_turns_it_on_again_next_month():
    off = Amazon(allowed=0)
    assert look(off) and off.allowed == 2
    off = Amazon(allowed=0)
    assert look(off, copies="0") and off.allowed is None


def test_the_guard_stops_everything_when_it_cannot_see():
    blind = Amazon(allowed=2)
    blind.sums = None
    with pytest.raises(ConnectionError):
        look(blind)
    assert blind.allowed == 0


def test_the_guard_knows_how_big_each_function_is():
    text = (server.ROOT / "deploy/aws/template.yaml").read_text("utf-8")
    sizes = [int(line.split()[1]) for line in text.splitlines() if "MemorySize:" in line]
    said = next(line for line in text.splitlines() if "FUNCTIONS:" in line)
    assert [int(part.split("=")[1]) for part in said.split("!Sub ")[1].split(",")] == sizes
