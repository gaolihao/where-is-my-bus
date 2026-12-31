"""The city right now: the schedule and the live feeds put together.

The live feed numbers its stops differently from the schedule it belongs to. Most of those numbers
exist in both files but mean different places, so matching them directly gives a confident answer
about the wrong corner. A trip and a place in line mean the same thing in both, so that is what
connects them here.
"""

from collections import defaultdict
from dataclasses import dataclass
from statistics import median

from .clock import day_start, service_days
from .feed import Alert, Prediction, Snapshot, Vehicle
from .schedule import Schedule, Stop, Trip

LOOK_AHEAD = 3 * 3600
STALE = 180  # after this long without news, live times aren't live any more


@dataclass(frozen=True)
class Arrival:
    route: str
    sign: str
    stop: Stop
    at: float
    live: bool
    late: int | None = None  # seconds behind the schedule, below zero when early
    vehicle: str = ""
    trip: str = ""


@dataclass(frozen=True)
class _Tracked:
    at: float
    trip: Trip
    seq: int
    prediction: Prediction


class City:
    def __init__(self, schedule: Schedule) -> None:
        self.schedule = schedule
        self.at = 0.0
        self.vehicles: list[Vehicle] = []
        self.alerts: list[Alert] = []
        self.late: dict[str, int] = {}  # by trip
        self._following: set[str] = set()
        self._cancelled: set[str] = set()
        self._by_stop: dict[str, list[_Tracked]] = {}
        self._trips: dict[str, tuple[Trip, dict[int, tuple[str, int]]] | None] = {}

    def _trip(self, trip_id: str) -> tuple[Trip, dict[int, tuple[str, int]]] | None:
        if trip_id not in self._trips:
            trip = self.schedule.trip(trip_id)
            self._trips[trip_id] = (trip, self.schedule.calls_of(trip)) if trip else None
        return self._trips[trip_id]

    def update(self, news: Snapshot) -> None:
        by_stop: dict[str, list[_Tracked]] = defaultdict(list)
        late, following, cancelled = {}, set(), set()
        for p in news.predictions:
            if p.cancelled:
                cancelled.add(p.trip)
                continue
            known = self._trip(p.trip)
            if not known or not p.times:
                continue
            trip, calls = known
            following.add(p.trip)
            for seq, at in p.times.items():
                if seq in calls:
                    by_stop[calls[seq][0]].append(_Tracked(at, trip, seq, p))
            first = min((s for s in p.times if s in calls), default=None)
            if first is not None:
                late[p.trip] = self._lateness(p.times[first], calls[first][1])
        # Everything is swapped at once, so a question never sees half an update.
        self._by_stop, self.late = dict(by_stop), late
        self._following, self._cancelled = following, cancelled
        self.vehicles, self.at = news.vehicles, news.at
        live = following | {v.trip for v in news.vehicles}
        self._trips = {k: v for k, v in self._trips.items() if k in live}

    @staticmethod
    def _lateness(at: float, planned: int) -> int:
        # A time after midnight can belong to either day, so the closer one is meant.
        gaps = [at - (day_start(d) + planned) for d in service_days(at)]
        return round(min(gaps, key=abs))

    def fresh(self, now: float) -> bool:
        return now - self.at < STALE

    def news(self, now: float) -> tuple[dict[int, float], set[int]]:
        """How late each trip is running, and the ones that were cancelled, for planning a way."""
        if not self.fresh(now):
            return {}, set()
        known = self._trips
        late = {known[t][0].n: s for t, s in self.late.items() if known.get(t)}
        gone = {trip.n for t in self._cancelled if (trip := self.schedule.trip(t))}
        return late, gone

    def arrivals(
        self, stops: list[str], now: float, routes: set[str] | None = None, limit: int = 6
    ) -> list[Arrival]:
        """What reaches these stops next, soonest first. Live times win over the schedule."""
        found = []
        fresh = self.fresh(now)
        for stop_id in stops:
            stop = self.schedule.stops[stop_id]
            for t in self._by_stop.get(stop_id, []) if fresh else []:
                if (
                    t.at < now - 20
                    or t.seq == t.trip.last
                    or t.seq in t.prediction.skipped
                    or (routes and t.trip.route not in routes)
                ):
                    continue
                planned = self._trips[t.trip.id][1][t.seq][1] if t.trip.id in self._trips else None
                gap = self._lateness(t.at, planned) if planned is not None else None
                found.append(
                    Arrival(
                        t.trip.route,
                        t.trip.sign,
                        stop,
                        t.at,
                        True,
                        gap,
                        t.prediction.vehicle,
                        t.trip.id,
                    )
                )
            for day in service_days(now):
                start = now - day_start(day)
                for call in self.schedule.calls_at(stop_id, day, start, start + LOOK_AHEAD):
                    trip = call.trip
                    # A trip that is being followed has a live time, or has already gone past.
                    if fresh and (trip.id in self._following or trip.id in self._cancelled):
                        continue
                    if not routes or trip.route in routes:
                        found.append(
                            Arrival(
                                trip.route,
                                trip.sign,
                                stop,
                                day_start(day) + call.at,
                                False,
                                trip=trip.id,
                            )
                        )
        found.sort(key=lambda a: a.at)
        # Two poles at one corner can both see the same bus. Once is enough.
        seen, once = set(), []
        for a in found:
            if a.trip not in seen:
                seen.add(a.trip)
                once.append(a)
        return once[:limit]

    def status(self, route: str, now: float) -> dict:
        """How one route is doing."""
        trips = [v.trip for v in self.vehicles if v.route == route and v.trip]
        late = [self.late[t] for t in trips if t in self.late] if self.fresh(now) else []
        return {
            "vehicles": len(trips) if self.fresh(now) else None,
            "typical_late": round(median(late)) if late else None,
            "most_late": max(late) if late else None,
            "alerts": [a.text for a in self.alerts if route in a.routes],
        }
