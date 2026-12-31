"""Finding a way across the city, checked against a slower search that is too simple to get wrong."""

import random
from datetime import date, datetime

import pytest

from bus.clock import TORONTO, day_start
from bus.journey import CHANGE, LONGEST, NEVER, Planner, Spot, choose
from bus.schedule import Stop, Trip

DAY = date(2026, 12, 30)
START = day_start(DAY)


class RandomCity:
    """Made-up stops and trips, with the few things a planner asks a schedule for."""

    def __init__(self, seed):
        r = random.Random(seed)
        self.stops = {
            str(i): Stop(str(i), f"Stop {i}", 43.7 + r.uniform(0, 0.05), -79.4 + r.uniform(0, 0.05))
            for i in range(40)
        }
        self.serves, self.rows, self.trips = {s: {"1"} for s in self.stops}, [], {}
        for route in range(12):
            line = r.sample(list(self.stops), r.randint(3, 9))
            hops = [r.randint(30, 900) for _ in line]
            steady = r.random() < 0.6  # every trip takes as long, so only a delay lets one overtake
            for _ in range(r.randint(1, 8)):
                n, at = len(self.trips), r.randint(28800, 36000)
                self.trips[n] = Trip(n, f"t{n}", str(route), "x", "", len(line))
                for stop, hop in zip(line, hops, strict=True):
                    self.rows.append((n, str(route), stop, at))
                    at += hop if steady else r.randint(30, 900)

    def covers(self, day):
        return True

    def day(self, day):
        return self.rows if day == DAY else []

    def trip_number(self, n):
        return self.trips[n]


def slowly(planner, rows, start, end, leaving, late):
    """Go through every hop between two stops in order of time. Nothing clever."""
    hops, before = [], None
    for n, _, stop, at in rows:
        at = START + at + late.get(n, 0)
        if before and before[0] == n:
            hops.append((before[2], at, n, before[1], stop))
        before = (n, stop, at)
    hops.sort()
    ready = {planner.stops[i].id: leaving + w for i, w in planner._walks(start).items()}
    to = {planner.stops[i].id: w for i, w in planner._walks(end).items()}
    aboard, best = set(), NEVER
    for leaves, arrives, n, a, b in hops:
        if n in aboard or ready.get(a, NEVER) <= leaves:
            aboard.add(n)
            best = min(best, arrives + to.get(b, NEVER))
            for o, walk in planner.near[planner.number[b]]:
                name = planner.stops[o].id
                ready[name] = min(ready.get(name, NEVER), arrives + CHANGE + walk)
    return best if best < leaving + LONGEST else NEVER


@pytest.mark.parametrize("seed", range(40))
@pytest.mark.parametrize("delays", [False, True])
def test_it_agrees_with_the_slow_search(seed, delays):
    city, r = RandomCity(seed), random.Random(seed)
    planner = Planner(city)
    late = {n: r.randint(-300, 1500) for n in city.trips if delays and r.random() < 0.5}
    for _ in range(6):
        a, b = (Spot(s, (city.stops[s],)) for s in r.sample(list(city.stops), 2))
        leaving = START + r.randint(28800, 34000)
        ways = planner.search(a, b, leaving, late, vehicles=20)
        right = slowly(planner, city.rows, a, b, leaving, late)
        assert (ways[-1].arrives if ways else NEVER) == pytest.approx(right)
        for way in ways:
            possible(way, leaving)


def possible(way, leaving):
    """Every connection can really be made."""
    now = leaving
    for i, ride in enumerate(way.rides):
        assert now + ride.walk + (CHANGE if i else 0) <= ride.leaves + 0.01
        assert ride.leaves <= ride.arrives
        now = ride.arrives
    assert now + way.walk == pytest.approx(way.arrives)


def test_each_extra_vehicle_has_to_be_worth_it():
    city = RandomCity(3)
    planner, several = Planner(city), 0
    for a in city.stops.values():
        for b in city.stops.values():
            ways = planner.search(Spot("a", (a,)), Spot("b", (b,)), START + 28800)
            times = [w.arrives for w in ways]
            assert times == sorted(times, reverse=True)
            several += len(ways) > 1
            if ways:
                assert 1 <= len(choose(ways)) <= 2
    assert several


def test_a_cancelled_trip_is_never_used():
    city = RandomCity(5)
    planner = Planner(city)
    a, b = Spot("a", (city.stops[city.rows[0][2]],)), Spot("b", (city.stops[city.rows[2][2]],))
    way = planner.search(a, b, START + 28000)[-1]
    used = int(way.rides[0].trip[1:])
    for other in planner.search(a, b, START + 28000, gone={used}):
        assert all(ride.trip != f"t{used}" for ride in other.rides)


def test_arriving_by_a_time(schedule):
    planner = Planner(schedule)
    a, b = Spot("a", (schedule.stops["10"],)), Spot("b", (schedule.stops["30"],))
    by = datetime(2026, 12, 31, 12, 38, tzinfo=TORONTO).timestamp()
    [way] = choose(planner.arriving(a, b, by))
    assert [r.trip for r in way.rides] == ["q2"]
    assert way.arrives == by - 180
    [way] = choose(planner.arriving(a, b, by - 600))
    assert [r.trip for r in way.rides] == ["q1"]


def test_last_nights_bus_after_midnight(schedule):
    planner = Planner(schedule)
    a, b = Spot("a", (schedule.stops["10"],)), Spot("b", (schedule.stops["30"],))
    leaving = datetime(2027, 1, 1, 0, 10, tzinfo=TORONTO).timestamp()
    [way] = choose(planner.search(a, b, leaving))
    assert way.rides[0].trip == "late" and way.arrives == leaving + 25 * 60


def test_no_walking_back_along_the_line():
    # The bus passes stop 0, then stop 1, right beside us. It could be caught at either.
    city = RandomCity(0)
    city.stops = {
        str(i): Stop(str(i), f"Stop {i}", 43.7 + step, -79.4)
        for i, step in enumerate((0, 0.004, 0.05))
    }
    city.serves = {s: {"1"} for s in city.stops}
    city.trips = {0: Trip(0, "t0", "1", "x", "", 3)}
    city.rows = [(0, "1", str(i), 30000 + 300 * i) for i in range(3)]
    here = Spot("here", (city.stops["1"],))
    for late in ({}, {0: 60}):
        there = Spot("there", (city.stops["2"],))
        [way] = Planner(city).search(here, there, START + 28800, late)
        assert way.rides[0].start.name == "Stop 1" and way.rides[0].walk < 60
