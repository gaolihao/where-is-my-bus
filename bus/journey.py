"""Finding the way from one place to another.

This is RAPTOR (Delling, Pajor and Werneck, 2012), a search made for timetables. Round 1 finds every
stop that one vehicle can reach, and when. Round 2 adds the stops that a second vehicle can reach
from those, and so on. That's quick, and it shows whether a faster way is worth an extra change.

Trips that share a route and all their stops are kept together as one pattern. Inside a pattern no
trip overtakes another, so the first one that hasn't left yet is always the best one to catch.
"""

import math
import threading
from array import array
from bisect import bisect_left
from collections import OrderedDict, defaultdict
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta

from .clock import TORONTO, day_start
from .places import metres
from .schedule import Schedule, Stop

WALK = 1.2 / 1.3  # metres a second, a little slower because streets aren't straight lines
REACH = 400  # metres to walk between two vehicles
FAR = 900  # metres to walk at the start and the end
CHANGE = 60  # seconds to get off one vehicle and be ready for the next
VEHICLES = 5
LONGEST = 5 * 3600
EARLY = 900  # vehicles are hardly ever further ahead of the schedule than this
NEVER = float("inf")


@dataclass(frozen=True)
class Spot:
    """Where somebody starts or wants to go: some stops, or a point on the map."""

    name: str
    stops: tuple[Stop, ...]
    point: bool = False  # the stops are near the place, rather than being the place


@dataclass(frozen=True)
class Ride:
    route: str
    sign: str
    start: Stop
    end: Stop
    leaves: float
    arrives: float
    stops: int
    live: bool
    walk: int  # seconds on foot before it
    trip: str
    path: tuple[tuple[float, float], ...] = ()


@dataclass(frozen=True)
class Journey:
    leaves: float
    arrives: float
    rides: tuple[Ride, ...]
    walk: int  # seconds on foot at the end


class Pattern:
    __slots__ = ("route", "stops", "times", "trips")

    def __init__(self, route: str, stops: tuple[int, ...]) -> None:
        self.route, self.stops = route, stops
        self.times: list[array] = []  # for each stop, the time of every trip
        self.trips: list[int] = []


class Timetable:
    """One service day, arranged for searching."""

    def __init__(self, schedule: Schedule, day: date, number: dict[str, int]) -> None:
        self.day, self.start = day, day_start(day)
        self.patterns: list[Pattern] = []
        self.at_stop: list[list[tuple[int, int]]] = [[] for _ in number]
        self.home: dict[int, tuple[int, int]] = {}  # trip -> its pattern and place in it
        together: dict[tuple, list[tuple[list[int], int]]] = defaultdict(list)
        for n, route, stops, times in self._trips(schedule, day, number):
            together[route, stops].append((times, n))
        for (route, stops), trips in together.items():
            if len(stops) > 1:
                self._add(route, stops, sorted(trips))
        for p, pattern in enumerate(self.patterns):
            for i, stop in enumerate(pattern.stops[:-1]):
                self.at_stop[stop].append((p, i))
            for t, n in enumerate(pattern.trips):
                self.home[n] = p, t

    @staticmethod
    def _trips(schedule: Schedule, day: date, number: dict[str, int]):
        now, route, stops, times = None, "", [], []
        for n, line, stop, at in schedule.day(day):
            if n != now:
                if now is not None:
                    yield now, route, tuple(stops), times
                now, route, stops, times = n, line, [], []
            if stop in number:
                stops.append(number[stop])
                times.append(at)
        if now is not None:
            yield now, route, tuple(stops), times

    def _add(self, route: str, stops: tuple[int, ...], trips: list) -> None:
        lanes: list[list] = []
        for times, n in trips:
            for lane in lanes:
                if all(a <= b for a, b in zip(lane[-1][0], times, strict=True)):
                    lane.append((times, n))
                    break
            else:  # it overtakes something in every lane, so it needs its own
                lanes.append([(times, n)])
        for lane in lanes:
            pattern = Pattern(route, stops)
            pattern.times = [
                array("i", column) for column in zip(*(t for t, _ in lane), strict=True)
            ]
            pattern.trips = [n for _, n in lane]
            self.patterns.append(pattern)


@dataclass
class _Day:
    """A timetable as one search sees it: with its own clock, and today's delays."""

    table: Timetable
    offset: float  # what to add to its times
    late: dict[int, dict[int, float]] = field(default_factory=dict)

    def catch(self, p: int, i: int, ready: float) -> int:
        """The first trip of a pattern to reach stop i once somebody is ready there, or -1.

        Late trips aren't in order any more, so the search looks at each of those by itself.
        """
        column = self.table.patterns[p].times[i]
        t = bisect_left(column, ready - self.offset)
        late = self.late.get(p, ())
        while t in late:
            t += 1
        return t if t < len(column) else -1

    def at(self, p: int, i: int, t: int) -> float:
        late = self.late.get(p)
        return self.table.patterns[p].times[i][t] + self.offset + (late.get(t, 0) if late else 0)


# How somebody got somewhere, as a chain that never changes once it's made.
# Reached on foot: (seconds, ride before it or None). Reached by vehicle:
# (day, pattern, trip, from stop i, to stop j, the walk before it).


class Planner:
    def __init__(self, schedule: Schedule) -> None:
        self.schedule = schedule
        self.stops = [s for s in schedule.stops.values() if s.id in schedule.serves]
        self.number = {s.id: i for i, s in enumerate(self.stops)}
        self._cells: dict[tuple[int, int], list[int]] = defaultdict(list)
        for i, s in enumerate(self.stops):
            self._cells[self._cell(s.lat, s.lon)].append(i)
        self.near = [
            [(o, round(d / WALK)) for o, d in self.around(s.lat, s.lon, REACH)] for s in self.stops
        ]
        self._tables: OrderedDict[date, Timetable] = OrderedDict()
        self._building = threading.Lock()

    @staticmethod
    def _cell(lat: float, lon: float) -> tuple[int, int]:
        return math.floor(lat * 100), math.floor(lon * 80)

    def around(self, lat: float, lon: float, reach: float) -> list[tuple[int, float]]:
        """The stops within this many metres. One cell is about a kilometre wide."""
        here, (y, x) = Stop("", "", lat, lon), self._cell(lat, lon)
        found = []
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                for i in self._cells.get((y + dy, x + dx), ()):
                    if (d := metres(here, self.stops[i])) <= reach:
                        found.append((i, d))
        return found

    def table(self, day: date) -> Timetable:
        with self._building:
            if day not in self._tables:
                self._tables[day] = Timetable(self.schedule, day, self.number)
                while len(self._tables) > 3:
                    self._tables.popitem(last=False)
            self._tables.move_to_end(day)
            return self._tables[day]

    @staticmethod
    def _dates(leaving: float) -> list[date]:
        """Last night's buses still run in the early morning, and a late trip can need tomorrow."""
        then = datetime.fromtimestamp(leaving, TORONTO)
        dates = [then.date()]
        if then.hour < 8:
            dates.append(then.date() - timedelta(days=1))
        if then.hour >= 21:
            dates.append(then.date() + timedelta(days=1))
        return dates

    def get_ready(self, now: float) -> None:
        """Load the days that are needed next, so nobody has to wait for that."""
        for day in self._dates(now + 600):
            if self.schedule.covers(day):
                self.table(day)

    def _days(self, leaving: float, late: dict[int, float], gone: set[int]) -> list[_Day]:
        found = []
        for d in self._dates(leaving):
            if not self.schedule.covers(d):
                continue
            table = self.table(d)
            day = _Day(table, table.start)
            # A trip has the same number every day it runs, so the news only fits one of the days.
            for n, seconds in {**late, **dict.fromkeys(gone, NEVER)}.items():
                if n in table.home and self._today(table, n, leaving):
                    p, t = table.home[n]
                    day.late.setdefault(p, {})[t] = seconds
            found.append(day)
        return found

    @staticmethod
    def _today(table: Timetable, n: int, moment: float) -> bool:
        p, t = table.home[n]
        times = table.patterns[p].times
        since = moment - table.start
        return times[0][t] - 2 * 3600 <= since <= times[-1][t] + 2 * 3600

    def _walks(self, spot: Spot) -> dict[int, int]:
        """Every stop somebody can walk to from a place, and how long that takes."""
        found: dict[int, int] = {}
        for s in spot.stops:
            for i, d in self.around(s.lat, s.lon, FAR):
                walk = round(d / WALK)
                if walk < found.get(i, 1 << 30):
                    found[i] = walk
        return found

    def search(
        self,
        start: Spot,
        end: Spot,
        leaving: float,
        late: dict[int, float] | None = None,
        gone: set[int] | None = None,
        vehicles: int = VEHICLES,
    ) -> list[Journey]:
        """The soonest arrival with one vehicle, with two if that's sooner, and so on."""
        days = self._days(leaving, late or {}, gone or set())
        to = self._walks(end)
        count = len(self.stops)
        ready, how = [NEVER] * count, [None] * count
        best = [NEVER] * count
        limit = leaving + LONGEST
        marked = []
        for i, walk in self._walks(start).items():
            ready[i], how[i] = leaving + walk, (walk, None)
            marked.append(i)
        found = []
        for _ in range(vehicles):
            arrived: dict[int, tuple] = {}
            goal = None

            def reach(s: int, at: float, *ride) -> None:
                nonlocal limit, goal
                best[s], arrived[s] = at, ride  # noqa: B023 - used only inside this round
                if s in to and at + to[s] < limit:
                    limit = at + to[s]
                    goal = limit, ride, to[s]

            for day in days:
                offset = day.offset
                first: dict[int, int] = {}
                for s in marked:
                    for p, i in day.table.at_stop[s]:
                        if i < first.get(p, 1 << 30):
                            first[p] = i
                for p, i0 in first.items():
                    pattern = day.table.patterns[p]
                    stops, times, last = pattern.stops, pattern.times, len(pattern.stops) - 1
                    trip, on = -1, 0
                    for i in range(i0, last + 1):
                        s, at = stops[i], NEVER
                        if trip >= 0:
                            at = times[i][trip] + offset
                            if at < best[s] and at < limit:
                                reach(s, at, day, p, trip, on, i, how[stops[on]])
                        if ready[s] <= at and ready[s] < NEVER and i < last:
                            t = day.catch(p, i, ready[s])
                            if t >= 0 and (
                                trip < 0
                                or times[i][t] < times[i][trip]
                                # Why walk to a stop the same bus was coming from?
                                or (t == trip and how[s][0] < how[stops[on]][0])
                            ):
                                trip, on = t, i
                    for t, seconds in day.late.get(p, {}).items():
                        shift, aboard = offset + seconds, False
                        if times[i0][t] + shift > limit or times[last][t] + shift < leaving:
                            continue  # not yet, already gone, or cancelled
                        for i in range(i0, last + 1):
                            s, at = stops[i], times[i][t] + shift
                            if aboard and at < best[s] and at < limit:
                                reach(s, at, day, p, t, on, i, how[stops[on]])
                            if ready[s] <= at and (not aboard or how[s][0] < how[stops[on]][0]):
                                aboard, on = True, i
            if goal:
                found.append(self._journey(goal, leaving))
            marked = []
            for s, ride in arrived.items():
                at = best[s] + CHANGE
                for o, walk in self.near[s]:
                    if at + walk < ready[o] and at + walk < limit:
                        ready[o], how[o] = at + walk, (walk, ride)
                        marked.append(o)
            if not marked:
                break
        return found

    def _journey(self, goal: tuple, leaving: float) -> Journey:
        arrives, ride, last_walk = goal
        chain = []
        while ride:
            day, p, trip, on, off, (walk, before) = ride
            chain.append([day, p, trip, on, off, walk])
            ride = before
        chain.reverse()
        # Everybody would rather wait at home than in the cold, so take the last trip that still
        # makes the next connection.
        for a, b in zip(reversed(chain[:-1]), reversed(chain[1:]), strict=True):
            day, p, trip, on, off, _ = a
            latest = b[0].at(b[1], b[3], b[2]) - b[5] - CHANGE
            leaves, column = day.at(p, on, trip), day.table.patterns[p].times[off]
            for t in range(trip + 1, len(column)):
                if column[t] + day.offset - EARLY > latest:
                    break
                # When buses are late, the one planned for later can come first.
                if day.at(p, off, t) <= latest and day.at(p, on, t) >= leaves:
                    a[2], leaves = t, day.at(p, on, t)
        rides = tuple(self._ride(*link) for link in chain)
        return Journey(rides[0].leaves - rides[0].walk, arrives, rides, last_walk)

    def _ride(self, day: _Day, p: int, t: int, on: int, off: int, walk: int) -> Ride:
        pattern = day.table.patterns[p]
        n = pattern.trips[t]
        trip = self.schedule.trip_number(n)
        return Ride(
            pattern.route,
            trip.sign,
            self.stops[pattern.stops[on]],
            self.stops[pattern.stops[off]],
            day.at(p, on, t),
            day.at(p, off, t),
            off - on,
            t in day.late.get(p, {}),
            walk,
            trip.id,
        )

    def arriving(self, start: Spot, end: Spot, by: float, **news) -> list[Journey]:
        """The latest way that still arrives in time. Leaving later never gets you there sooner,
        so the best time to leave can be found by halving."""
        early, late_ = by - LONGEST, by
        found: list[Journey] = []
        while late_ - early > 60:
            middle = (early + late_) / 2
            ways = [j for j in self.search(start, end, middle, **news) if j.arrives <= by]
            if ways:
                found, early = ways, max(middle, ways[-1].leaves)
            else:
                late_ = middle
        return found

    def drawn(self, journey: Journey) -> Journey:
        """The same journey, with the line each vehicle follows on the map."""
        return replace(journey, rides=tuple(replace(r, path=self._path(r)) for r in journey.rides))

    def _path(self, ride: Ride) -> tuple[tuple[float, float], ...]:
        shape = self.schedule.shape_of(ride.trip)

        def closest(stop: Stop, points: list) -> int:
            gaps = [metres(stop, Stop("", "", *at)) for at in points]
            return min(range(len(gaps)), key=gaps.__getitem__) if gaps else 0

        a = closest(ride.start, shape)
        b = a + closest(ride.end, shape[a:])
        middle = shape[a : b + 1]
        ends = (ride.start.lat, ride.start.lon), (ride.end.lat, ride.end.lon)
        return tuple(middle) if len(middle) > 1 else ends


def choose(ways: list[Journey]) -> list[Journey]:
    """The fastest way, and an easier one if it isn't much slower."""
    if not ways:
        return []
    fastest = ways[-1]
    easier = next(
        (
            w
            for w in ways
            if len(w.rides) < len(fastest.rides) and w.arrives - fastest.arrives <= 15 * 60
        ),
        None,
    )
    if easier and easier.arrives - fastest.arrives <= 180:
        return [easier]  # nobody changes vehicles to save three minutes
    return [fastest, easier] if easier else [fastest]
