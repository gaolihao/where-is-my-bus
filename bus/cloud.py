"""The same app on AWS Lambda, which costs nothing when nobody is using it.

Nothing runs between two requests there, so there is no background work. The live feeds are read
when somebody asks, and the schedule is fetched from S3 when a new copy of the app starts.

`web` answers the requests and `renew` gets the next schedule. `guard.py` watches the cost.
"""

import asyncio
import gzip
import logging
import math
import os
import shutil
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta
from pathlib import Path

import boto3
import httpx
from mangum import Mangum

from . import app as server
from . import feed, update
from .clock import TORONTO

BUCKET = os.environ.get("BUCKET", "")
HERE = Path("/tmp/data")  # the only place Lambda can write, and it holds 512 MB
SCHEDULES, RULES, MAP = "data/schedules/", "data/rules.json", "site/map.json"
EVERY = 15  # seconds between looks at the live feeds
RECHECK = 600  # seconds between looks for a newer schedule, when this one has ended

log = logging.getLogger("bus")
log.setLevel(logging.WARNING)
s3 = boto3.client("s3")
loop = asyncio.new_event_loop()
asyncio.set_event_loop(loop)  # Mangum uses it too
answer = Mangum(server.app, lifespan="off")
state = server.app.state
state.world, state.model, state.asked = None, None, defaultdict(deque)
_checked = {"schedule": 0.0, "live": 0.0, "alerts": 0.0}


def stored() -> list[tuple[str, str]]:
    """The first and last days of the schedules in S3, oldest first."""
    found = s3.list_objects_v2(Bucket=BUCKET, Prefix=SCHEDULES).get("Contents", [])
    names = (f["Key"].removeprefix(SCHEDULES).removesuffix(".db.gz") for f in found)
    return sorted(tuple(name.split("-")) for name in names)


def best(schedules: list[tuple[str, str]], now: float) -> tuple[str, str] | None:
    """The newest schedule that has begun, or the next one when none has."""
    begun = [s for s in schedules if server.begins(s[0]) <= now]
    return begun[-1] if begun else schedules[0] if schedules else None


def key(first: str, last: str) -> str:
    return f"{SCHEDULES}{first}-{last}.db.gz"


def prepare(now: float) -> None:
    """Load the schedule, or change to the next one when this one has ended."""
    world = state.world
    if world:
        today = datetime.fromtimestamp(now - 4 * 3600, TORONTO).date()
        if world.schedule.covers(today) or now - _checked["schedule"] < RECHECK:
            return
    _checked["schedule"] = now
    chosen = best(stored(), now)
    if not chosen:
        raise RuntimeError("There's no schedule in S3 yet.")
    if world:
        if chosen == (world.schedule.first_day, world.schedule.last_day):
            return
        world.schedule.db.close()  # there's no room for two
        state.world = None
    HERE.mkdir(parents=True, exist_ok=True)
    body = s3.get_object(Bucket=BUCKET, Key=key(*chosen))["Body"]
    with gzip.GzipFile(fileobj=body) as packed, (HERE / "schedule.db").open("wb") as out:
        shutil.copyfileobj(packed, out, 1 << 20)
    try:
        s3.download_file(BUCKET, RULES, str(HERE / "rules.json"))
    except s3.exceptions.ClientError:
        log.warning("no rules yet")
    state.world = server.World(HERE, None)
    _checked.update(live=0.0, alerts=0.0)


async def look(now: float) -> None:
    """Read the live feeds, unless that was just done. Without them, the schedule still answers."""
    if now - _checked["live"] < EVERY:
        return
    _checked["live"] = now
    city = state.world.city
    try:
        async with httpx.AsyncClient(timeout=8) as client:
            if now - _checked["alerts"] > 60:
                news, alerts = await asyncio.gather(
                    feed.snapshot(client), feed.current_alerts(client, now), return_exceptions=True
                )
                if not isinstance(alerts, BaseException):
                    city.alerts, _checked["alerts"] = alerts, now
                if isinstance(news, BaseException):
                    raise news
            else:
                news = await feed.snapshot(client)
        city.update(news)
    except Exception as error:  # noqa: BLE001 - one bad reply is normal
        log.warning("no live news: %s", type(error).__name__)


def web(event: dict, context: object) -> dict:
    # Every request seems to come from CloudFront, so the firewall counts each visitor's instead.
    server.QUESTIONS = math.inf
    now = time.time()
    prepare(now)
    loop.run_until_complete(look(now))
    return answer(event, context)


async def _renew(now: float) -> None:
    HERE.mkdir(parents=True, exist_ok=True)
    async with httpx.AsyncClient(timeout=60, follow_redirects=True) as client:
        have = stored()
        tomorrow = f"{datetime.fromtimestamp(now, TORONTO).date() + timedelta(days=1):%Y%m%d}"
        if not any(first <= tomorrow <= last for first, last in have):
            path = await update.schedule(client, "new.db", HERE)
            dates = server.dates(path)
            if dates not in have:
                world = server.World(path.rename(HERE / "schedule.db").parent, None)
                drawing = world.drawing
                world.schedule.db.close()
                packed = HERE / "schedule.db.gz"
                with (HERE / "schedule.db").open("rb") as plain, gzip.open(packed, "wb", 5) as out:
                    shutil.copyfileobj(plain, out, 1 << 20)
                s3.upload_file(str(packed), BUCKET, key(*dates))
                s3.put_object(
                    Bucket=BUCKET,
                    Key=MAP,
                    Body=gzip.compress(drawing),
                    ContentType="application/json",
                    ContentEncoding="gzip",
                    CacheControl="max-age=600",
                )
                have.append(dates)
        old = f"{datetime.fromtimestamp(now, TORONTO).date() - timedelta(days=3):%Y%m%d}"
        for dates in have:
            if dates[1] < old and dates != max(have):
                s3.delete_object(Bucket=BUCKET, Key=key(*dates))
        # The rules hardly ever change, and the TTC's site doesn't like being read often.
        if not s3.list_objects_v2(Bucket=BUCKET, Prefix=RULES).get("KeyCount"):
            await update.rules(client, folder=HERE)
            if (HERE / "rules.json").exists():
                s3.upload_file(str(HERE / "rules.json"), BUCKET, RULES)


def renew(event: dict, context: object) -> dict:
    """Get the next schedule from the TTC before this one ends, and tidy away the old ones."""
    shutil.rmtree(HERE, ignore_errors=True)
    try:
        loop.run_until_complete(_renew(time.time()))
    finally:
        shutil.rmtree(HERE, ignore_errors=True)
    return {"schedules": stored()}
