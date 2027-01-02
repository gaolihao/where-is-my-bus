"""The published schedule, kept in one SQLite file.

The TTC publishes 6.4 million scheduled stops as text. Loading them takes about a minute and
looking them up in the text would take seconds, so they are loaded once and indexed two ways: by
stop, for "what's next here?", and by trip, to work out which stop a live bus means.
"""

import csv
import io
import os
import sqlite3
import zipfile
from collections.abc import Iterable, Iterator
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .clock import seconds

KINDS = {0: "streetcar", 1: "subway", 3: "bus"}

# Safe here, because a half-built file is never used.
QUICK = "PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF; PRAGMA cache_size=-400000;"

TABLES = """
CREATE TABLE about (first_day TEXT, last_day TEXT, version TEXT);
CREATE TABLE stops (id TEXT PRIMARY KEY, name TEXT, lat REAL, lon REAL);
CREATE TABLE routes (id TEXT PRIMARY KEY, name TEXT, kind TEXT, colour TEXT);
CREATE TABLE trips (
    n INTEGER PRIMARY KEY, id TEXT UNIQUE, route TEXT, service TEXT, sign TEXT, shape TEXT,
    last INTEGER);
CREATE TABLE shapes (id TEXT, seq INTEGER, lat REAL, lon REAL);
CREATE TABLE days (service TEXT, first TEXT, last TEXT, week TEXT);
CREATE TABLE changes (service TEXT, day TEXT, runs INTEGER);
CREATE TABLE calls (
    trip INTEGER, seq INTEGER, stop TEXT, at INTEGER, PRIMARY KEY (trip, seq)) WITHOUT ROWID;
"""

# The rows arrive in trip order, which is how the table keeps them. Sorting them by stop once at the
# end is many times faster than putting each one in its place as it arrives.
FINISH = """
CREATE INDEX calls_by_stop ON calls (stop, at, trip, seq);
UPDATE trips SET last = (SELECT max(seq) FROM calls WHERE trip = trips.n);
CREATE TABLE serves AS
    SELECT DISTINCT calls.stop, trips.route FROM calls JOIN trips ON trips.n = calls.trip;
CREATE INDEX serves_stop ON serves (stop);
CREATE INDEX shapes_id ON shapes (id, seq);
"""


@dataclass(frozen=True)
class Stop:
    id: str
    name: str
    lat: float
    lon: float


@dataclass(frozen=True)
class Route:
    id: str
    name: str
    kind: str
    colour: str


@dataclass(frozen=True)
class Trip:
    n: int
    id: str
    route: str
    service: str
    sign: str
    last: int  # the place in line of its final stop, where nobody can get on


@dataclass(frozen=True)
class Call:
    """One scheduled visit to one stop."""

    stop: str
    at: int  # seconds since the start of the service day
    trip: Trip


def _rows(archive: zipfile.ZipFile, name: str) -> Iterator[dict[str, str]]:
    if name not in archive.namelist():
        return
    with archive.open(name) as raw:
        yield from csv.DictReader(io.TextIOWrapper(raw, "utf-8-sig"))


def _calls(archive: zipfile.ZipFile, numbers: dict[str, int]) -> Iterator[tuple]:
    # The big one. Reading plain lists is about three times faster than reading dictionaries.
    with archive.open("stop_times.txt") as raw:
        rows = csv.reader(io.TextIOWrapper(raw, "utf-8-sig"))
        head = next(rows)
        trip, stop, seq, at = (
            head.index(c) for c in ("trip_id", "stop_id", "stop_sequence", "arrival_time")
        )
        for row in rows:
            if row[at] and row[trip] in numbers:
                yield numbers[row[trip]], int(row[seq]), row[stop], seconds(row[at])


def load(zipped: Path, target: Path) -> None:
    """Build the schedule file. The old one keeps working until the new one is complete."""
    building = target.with_suffix(".building")
    building.unlink(missing_ok=True)
    with closing(sqlite3.connect(building)) as db, zipfile.ZipFile(zipped) as archive:
        db.executescript(
            "PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF; PRAGMA cache_size=-400000;" + TABLES
        )

        def add(table: str, rows: Iterable[tuple], width: int) -> None:
            db.executemany(f"INSERT INTO {table} VALUES ({','.join('?' * width)})", rows)

        add(
            "about",
            (
                (r["feed_start_date"], r["feed_end_date"], r["feed_version"])
                for r in _rows(archive, "feed_info.txt")
            ),
            3,
        )
        add(
            "stops",
            (
                (r["stop_id"], r["stop_name"], float(r["stop_lat"]), float(r["stop_lon"]))
                for r in _rows(archive, "stops.txt")
                if r["stop_lat"] and r["stop_lon"]  # one real stop has only half a place
            ),
            4,
        )
        add(
            "routes",
            (
                (
                    r["route_id"],
                    r["route_long_name"],
                    KINDS.get(int(r["route_type"]), "bus"),
                    r.get("route_color") or "",
                )
                for r in _rows(archive, "routes.txt")
            ),
            4,
        )
        numbers: dict[str, int] = {}

        def trips() -> Iterator[tuple]:
            for n, r in enumerate(_rows(archive, "trips.txt")):
                numbers[r["trip_id"]] = n
                sign, shape = r["trip_headsign"], r.get("shape_id")
                yield n, r["trip_id"], r["route_id"], r["service_id"], sign, shape, None

        add("trips", trips(), 7)
        add(
            "shapes",
            (
                (
                    r["shape_id"],
                    int(r["shape_pt_sequence"]),
                    float(r["shape_pt_lat"]),
                    float(r["shape_pt_lon"]),
                )
                for r in _rows(archive, "shapes.txt")
            ),
            4,
        )
        week = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
        add(
            "days",
            (
                (r["service_id"], r["start_date"], r["end_date"], "".join(r[d] for d in week))
                for r in _rows(archive, "calendar.txt")
            ),
            4,
        )
        add(
            "changes",
            (
                (r["service_id"], r["date"], int(r["exception_type"] == "1"))
                for r in _rows(archive, "calendar_dates.txt")
            ),
            3,
        )
        add("calls", _calls(archive, numbers), 4)
        db.executescript(FINISH)
        db.commit()
    os.replace(building, target)


class Schedule:
    def __init__(self, path: Path) -> None:
        # Only ever read, and by several threads.
        self.db = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, check_same_thread=False)
        self.first_day, self.last_day, self.version = self.db.execute(
            "SELECT * FROM about"
        ).fetchone() or ("", "", "")
        self.stops = {r[0]: Stop(*r) for r in self.db.execute("SELECT * FROM stops")}
        self.routes = {r[0]: Route(*r) for r in self.db.execute("SELECT * FROM routes")}
        self.serves: dict[str, set[str]] = {}
        for stop, route in self.db.execute("SELECT stop, route FROM serves"):
            self.serves.setdefault(stop, set()).add(route)
        self._running: dict[date, set[str]] = {}

    def covers(self, day: date) -> bool:
        return self.first_day <= f"{day:%Y%m%d}" <= self.last_day

    def running(self, day: date) -> set[str]:
        """The services that run on this day, with holidays taken into account."""
        if day not in self._running:
            text = f"{day:%Y%m%d}"
            found = {
                service
                for service, first, last, week in self.db.execute("SELECT * FROM days")
                if first <= text <= last and week[day.weekday()] == "1"
            }
            for service, runs in self.db.execute(
                "SELECT service, runs FROM changes WHERE day = ?", (text,)
            ):
                (found.add if runs else found.discard)(service)
            self._running[day] = found
        return self._running[day]

    def trip(self, trip_id: str) -> Trip | None:
        row = self.db.execute(
            "SELECT n, id, route, service, sign, last FROM trips WHERE id = ?", (trip_id,)
        ).fetchone()
        return Trip(*row) if row else None

    def trip_number(self, n: int) -> Trip:
        return Trip(
            *self.db.execute(
                "SELECT n, id, route, service, sign, last FROM trips WHERE n = ?", (n,)
            ).fetchone()
        )

    def shape_of(self, trip_id: str) -> list[tuple[float, float]]:
        """The line a trip follows on the map."""
        return self.db.execute(
            "SELECT lat, lon FROM shapes WHERE id = (SELECT shape FROM trips WHERE id = ?) "
            "ORDER BY seq",
            (trip_id,),
        ).fetchall()

    def day(self, day: date) -> Iterator[tuple[int, str, str, int]]:
        """Every visit to every stop on one service day: trip, route, stop and time."""
        services = sorted(self.running(day))
        marks = ",".join("?" * len(services))
        # CROSS JOIN keeps SQLite from starting with the 6.4 million calls.
        return self.db.execute(
            "SELECT t.n, t.route, c.stop, c.at FROM trips t CROSS JOIN calls c ON c.trip = t.n "
            f"WHERE t.service IN ({marks}) ORDER BY t.n, c.seq",
            services,
        )

    def calls_of(self, trip: Trip) -> dict[int, tuple[str, int]]:
        """Every stop of one trip: its place in line, then the stop and the time."""
        rows = self.db.execute("SELECT seq, stop, at FROM calls WHERE trip = ?", (trip.n,))
        return {seq: (stop, at) for seq, stop, at in rows}

    def calls_at(self, stop: str, day: date, start: float, end: float) -> list[Call]:
        """What's scheduled at a stop between two times of one service day, soonest first."""
        services = self.running(day)
        rows = self.db.execute(
            "SELECT c.at, c.seq, t.n, t.id, t.route, t.service, t.sign, t.last FROM calls c "
            "JOIN trips t ON t.n = c.trip WHERE c.stop = ? AND c.at BETWEEN ? AND ? ORDER BY c.at",
            (stop, start, end),
        )
        # Nobody can get on at the end of the line, so a trip's last stop isn't an arrival to wait
        # for.
        return [Call(stop, r[0], Trip(*r[2:])) for r in rows if r[5] in services and r[1] != r[7]]
