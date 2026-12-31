"""How good are the live times?

While the server runs, it writes down what the TTC predicted 2, 5, 10 and 15 minutes ahead, and
later when the vehicle really got there. `python -m bus.measure` compares the two, and shows how
far off the printed schedule was for the same buses, at each time of day.

"Really got there" means the vehicle itself reported moving on to its next stop. It reports about
every 20 seconds, so each time is right to within half of that.
"""

import sqlite3
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from statistics import median
from zlib import crc32

from .clock import TORONTO
from .feed import Snapshot
from .live import City

AHEAD = (2, 5, 10, 15)  # minutes
# Which hours belong together, on a weekday.
TIMES = {
    "morning rush (7 to 9:30)": (7, 9.5),
    "midday (9:30 to 3)": (9.5, 15),
    "afternoon rush (3 to 7)": (15, 19),
    "evening (7 to 11)": (19, 23),
}
GAP = 45  # a longer silence between two reports is too vague to use


class Recorder:
    def __init__(self, path: Path | str, share: int = 1) -> None:
        """With a share of 8, it follows one trip in every 8. All of them would be over 100 MB a
        day, and wouldn't say much more."""
        self.share = share
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS guesses (route TEXT, trip TEXT, seq INTEGER, "
            "ahead INTEGER, guess REAL, late_by_plan REAL, arrived REAL)"
        )
        self._guesses: dict[tuple[str, int], dict[int, float]] = defaultdict(dict)
        self._seen: dict[str, tuple[float, int]] = {}

    def _follows(self, trip: str) -> bool:
        return crc32(trip.encode()) % self.share == 0

    def update(self, city: City, news: Snapshot) -> None:
        rows, seen = [], {}
        for v in news.vehicles:
            if not v.trip or not v.next_seq or not self._follows(v.trip):
                continue
            seen[v.trip] = (v.seen, v.next_seq)
            before, stop = self._seen.get(v.trip, (0, 0))
            # It was heading for one stop, and now it's heading for the one after.
            if v.next_seq != stop + 1 or not 0 < v.seen - before <= GAP:
                continue
            arrived = (before + v.seen) / 2
            known = city._trip(v.trip)
            planned = known[1].get(stop) if known else None
            if planned:
                late = city._lateness(arrived, planned[1])
                for ahead, guess in self._guesses.pop((v.trip, stop), {}).items():
                    rows.append((v.route, v.trip, stop, ahead, guess, late, arrived))
        self._seen = seen
        for p in news.predictions:
            if not self._follows(p.trip):
                continue
            for seq, at in p.times.items():
                for ahead in AHEAD:
                    if abs(at - news.at - ahead * 60) <= 15:
                        self._guesses[p.trip, seq].setdefault(ahead, at)
        # Forget the ones whose vehicle disappeared.
        self._guesses = defaultdict(
            dict, {k: g for k, g in self._guesses.items() if max(g.values()) > news.at - 3600}
        )
        if rows:
            with self.db:
                self.db.executemany("INSERT INTO guesses VALUES (?, ?, ?, ?, ?, ?, ?)", rows)


def time_of_day(moment: float) -> str:
    then = datetime.fromtimestamp(moment, TORONTO)
    if then.weekday() >= 5:
        return "weekend"
    hour = then.hour + then.minute / 60
    return next((name for name, (a, b) in TIMES.items() if a <= hour < b), "night (11 to 7)")


def by_time(db: sqlite3.Connection, ahead: int = 5) -> list[tuple[str, int, int, int]]:
    """For each part of the day: arrivals, and the usual error of the live times and the plan."""
    groups: dict[str, list[tuple[float, float]]] = defaultdict(list)
    for arrived, guess, late in db.execute(
        "SELECT arrived, guess, late_by_plan FROM guesses WHERE ahead = ?", (ahead,)
    ):
        groups[time_of_day(arrived)].append((abs(arrived - guess), abs(late)))
    return [
        (name, len(rows), *(round(median(column)) for column in zip(*rows, strict=True)))
        for name in [*TIMES, "night (11 to 7)", "weekend"]
        if (rows := groups.get(name))
    ]


def report(db: sqlite3.Connection) -> list[dict]:
    """For each time ahead: the usual error, and how often it was within a minute."""
    found = []
    for ahead in AHEAD:
        rows = db.execute(
            "SELECT abs(arrived - guess), abs(late_by_plan) FROM guesses WHERE ahead = ?", (ahead,)
        ).fetchall()
        if rows:
            live, plan = [r[0] for r in rows], [r[1] for r in rows]
            found.append(
                {
                    "ahead": ahead,
                    "arrivals": len(rows),
                    "live": round(median(live)),
                    "schedule": round(median(plan)),
                    "live_within_minute": round(100 * sum(e <= 60 for e in live) / len(live)),
                    "schedule_within_minute": round(100 * sum(e <= 60 for e in plan) / len(plan)),
                }
            )
    return found


def main() -> None:
    path = Path(__file__).resolve().parent.parent / "data" / "history.db"
    if not path.exists():
        sys.exit("Nothing recorded yet. Leave the server running for a while first.")
    db = sqlite3.connect(path)
    print("minutes ahead | arrivals | usually off by: live, schedule | within a minute")
    for r in report(db):
        print(
            f"{r['ahead']:>13} | {r['arrivals']:>8} | {r['live']:>12} s, {r['schedule']:>6} s      "
            f"| {r['live_within_minute']}% and {r['schedule_within_minute']}%"
        )
    print("\nFive minutes ahead, by time of day:")
    found = by_time(db)
    for name, count, live, plan in found:
        print(f"{name:>26} | {count:>8} | {live:>12} s, {plan:>6} s")
    if missing := [n for n in TIMES if n not in {f[0] for f in found}]:
        print(f"Nothing recorded yet for: {', '.join(missing)}.")


if __name__ == "__main__":
    main()
