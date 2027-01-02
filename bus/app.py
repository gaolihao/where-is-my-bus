"""The web server."""

import asyncio
import json
import logging
import os
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager, suppress
from dataclasses import asdict
from datetime import date, datetime, timedelta
from functools import cached_property
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import feed, update
from .assistant import Assistant, Plan
from .clock import TORONTO, day_start
from .drawing import lines
from .live import City
from .local import LocalModel
from .measure import Recorder
from .model import Model
from .places import Places
from .rules import Rules
from .schedule import Schedule

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
EVERY = 15  # seconds between looks at the live feed
QUESTIONS = 20  # each visitor can ask this many a minute

log = logging.getLogger("bus")


class World:
    """Everything the server knows. Swapped for a new one when the schedule changes."""

    def __init__(self, data: Path, model: Model | None) -> None:
        self.schedule = Schedule(data / "schedule.db")
        self.city = City(self.schedule)
        self.places = Places(self.schedule)
        self.helper = Assistant(self.city, self.places, Rules.open(data / "rules.json"), model)

    @cached_property
    def drawing(self) -> bytes:
        stops = [[s.id, s.name, s.lat, s.lon] for s in self.places.stops]
        return json.dumps({"lines": lines(self.schedule), "stops": stops}).encode()


def prepare(data: Path, model: Model | None) -> World:
    world = World(data, model)
    _ = world.drawing  # made now, so nobody has to wait for it
    return world


async def watch(app: FastAPI) -> None:
    """Keep up with the live feeds. One bad reply is normal, so it just tries again."""
    checked, recorder = 0.0, Recorder(DATA / "history.db", share=8)
    async with httpx.AsyncClient(timeout=12) as client:
        while True:
            started = time.time()
            world: World = app.state.world
            try:
                news = await feed.snapshot(client)
                await asyncio.to_thread(world.city.update, news)
                await asyncio.to_thread(recorder.update, world.city, news)
                await asyncio.to_thread(world.helper.planner.get_ready, started)
                if started - checked > 60:
                    world.city.alerts = await feed.current_alerts(client, started)
                    checked = started
            except Exception as error:  # noqa: BLE001 - it must keep going whatever happens
                log.warning("no live news: %s", type(error).__name__)
            await asyncio.sleep(max(1, EVERY - (time.time() - started)))


async def wake(app: FastAPI) -> None:
    """Start the model on this computer. Questions can be asked while it's getting ready."""
    local: LocalModel = app.state.local
    if await local.start():
        app.state.model = Model(local.url, local.weights.stem)
        app.state.world.helper.model = app.state.model
        log.info("%s is ready", local.weights.stem)
    else:
        log.warning("The model on this computer didn't start, so it's not used.")


def dates(path: Path) -> tuple[str, str]:
    """The first and last day of a schedule file."""
    schedule = Schedule(path)
    schedule.db.close()
    return schedule.first_day, schedule.last_day


def begins(first_day: str) -> float:
    """When to change to a schedule: early on its first morning, after last night's buses."""
    return day_start(date(int(first_day[:4]), int(first_day[4:6]), int(first_day[6:]))) + 4 * 3600


async def renew(app: FastAPI) -> None:
    """Get the next schedule before this one ends. It's often published days before it begins."""
    while True:
        now, wait, old = datetime.now(TORONTO), 6 * 3600, app.state.world
        if not old.schedule.covers(now.date() + timedelta(days=1)):
            try:
                fresh = DATA / "schedule.new.db"
                if not fresh.exists() or dates(fresh)[1] <= old.schedule.last_day:
                    async with httpx.AsyncClient(timeout=60, follow_redirects=True) as client:
                        fresh = await update.schedule(client, fresh.name)
                first, last = dates(fresh)
                if last > old.schedule.last_day:
                    left = begins(first) - now.timestamp()
                    if left <= 0:
                        old.schedule.db.close()
                        fresh.replace(DATA / "schedule.db")
                        app.state.world = await asyncio.to_thread(prepare, DATA, app.state.model)
                    else:
                        wait = min(wait, left + 1)
            except Exception as error:  # noqa: BLE001
                log.warning("no new schedule yet: %s", type(error).__name__)
        await asyncio.sleep(wait)


@asynccontextmanager
async def running(app: FastAPI):
    app.state.model = Model.from_settings()
    app.state.world = await asyncio.to_thread(prepare, DATA, app.state.model)
    app.state.asked = defaultdict(deque)
    app.state.local = LocalModel(DATA / "model")
    jobs = [asyncio.create_task(watch(app)), asyncio.create_task(renew(app))]
    if not app.state.model and app.state.local:
        jobs.append(asyncio.create_task(wake(app)))
    yield
    for job in jobs:
        job.cancel()
        with suppress(asyncio.CancelledError):
            await job
    if app.state.model:
        await app.state.model.close()
    app.state.local.stop()


app = FastAPI(title="Where is my bus?", lifespan=running, docs_url=None, redoc_url=None)
app.add_middleware(GZipMiddleware, minimum_size=1000)


class Before(BaseModel):
    kind: str = Field("arrivals", max_length=20)
    routes: list[str] = Field([], max_length=10)
    place: str = Field("", max_length=120)
    to: str = Field("", max_length=120)


class Question(BaseModel):
    text: str = Field(min_length=1, max_length=300)
    before: Before | None = None


def polite(request: Request) -> None:
    """Stop one visitor from taking up all the time there is."""
    now, asked = time.monotonic(), request.app.state.asked
    mine = asked[request.client.host if request.client else ""]
    while mine and now - mine[0] > 60:
        mine.popleft()
    if len(mine) >= QUESTIONS:
        raise HTTPException(429, "That's a lot of questions. Please wait a minute.")
    mine.append(now)
    if len(asked) > 5000:
        for who in [w for w, times in asked.items() if not times or now - times[-1] > 60]:
            del asked[who]


@app.post("/ask")
async def ask(question: Question, request: Request) -> dict:
    polite(request)
    b, places = question.before, request.app.state.world.places
    before = None
    if b:
        routes = tuple(r for r in b.routes if r in places.schedule.routes)
        spot = request.app.state.world.helper.spot
        place, to = (p if p and spot(p) else "" for p in (b.place, b.to))
        before = Plan(b.kind, routes, place, to=to)
    return asdict(await request.app.state.world.helper.answer(question.text, None, before))


@app.get("/map.json")
def drawing(request: Request) -> Response:
    body = request.app.state.world.drawing
    return Response(body, media_type="application/json", headers={"Cache-Control": "max-age=600"})


@app.get("/vehicles.json")
def vehicles(request: Request, response: Response) -> dict:
    city: City = request.app.state.world.city
    # A shared cache can give everybody the same copy for a moment. Browsers don't keep it.
    response.headers["Cache-Control"] = "max-age=0, s-maxage=10"
    return {
        "at": city.at,
        "fresh": city.fresh(time.time()),
        "vehicles": [
            [v.id, v.lat, v.lon, round(v.heading), v.route, city.late.get(v.trip), v.full]
            for v in city.vehicles
            if v.route  # the others are parked, or on their way to a garage
        ],
    }


@app.get("/stops/{stop}")
async def stop(stop: str, request: Request) -> dict:
    world: World = request.app.state.world
    if stop not in world.schedule.serves:
        raise HTTPException(404, "There's no such stop.")
    return asdict(await world.helper.answer(stop))


@app.get("/healthz")
def healthz(request: Request) -> dict:
    world: World = request.app.state.world
    return {
        "ok": True,
        "live": world.city.fresh(time.time()),
        "vehicles": len(world.city.vehicles),
        "schedule_ends": world.schedule.last_day,
        "model": app.state.model.used if app.state.model else None,
        "answers": world.helper.counts,
    }


app.mount("/", StaticFiles(directory=ROOT / "web", html=True))


def main() -> None:
    import uvicorn

    host, port = os.environ.get("HOST", "127.0.0.1"), int(os.environ.get("PORT", "8300"))
    uvicorn.run(app, host=host, port=port)


if __name__ == "__main__":
    main()
