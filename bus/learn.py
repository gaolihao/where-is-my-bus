"""Can we do better than the TTC's own predictions?

`python -m bus.learn` trains a model on what the server wrote down, and compares it with the TTC on
later arrivals that it never saw. It needs `pip install -e ".[learn]"`.

The model doesn't start from nothing. It predicts how wrong the TTC's guess will turn out to be,
from the route, the time, how late the bus seems, and how wrong the TTC was a few minutes ago.
"""

import random
import sqlite3
import sys
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from statistics import median

from .clock import TORONTO

DAYS = 14  # fewer than this can't show how weekdays, weekends and weather differ
RECENT = 20 * 60


@dataclass(frozen=True)
class Example:
    trip: str
    asked: float  # when the guess was made
    arrived: float
    error: float  # how many seconds later than the guess it came
    facts: tuple[float, ...]


def examples(db: sqlite3.Connection, most: int = 400_000) -> list[Example]:
    rows = db.execute(
        "SELECT route, trip, seq, ahead, guess, late_by_plan, arrived FROM guesses "
        "ORDER BY arrived DESC LIMIT ?",
        (most,),
    ).fetchall()
    rows = sorted((guess - ahead * 60, route, trip, seq, ahead, guess, late, arrived)
                  for route, trip, seq, ahead, guess, late, arrived in rows)  # fmt: skip
    finished = sorted((r[7], r[1], r[7] - r[5]) for r in rows)
    lately: dict[str, deque] = defaultdict(deque)
    done, found = 0, []

    def usual(name: str, now: float) -> float:
        """How wrong the TTC has been in the last 20 minutes, counting only finished arrivals."""
        while lately[name] and lately[name][0][0] < now - RECENT:
            lately[name].popleft()
        errors = [e for _, e in lately[name]]
        return sum(errors) / (len(errors) + 5)  # a few arrivals don't prove much

    for asked, route, trip, seq, ahead, guess, late, arrived in rows:
        while done < len(finished) and finished[done][0] < asked:
            at, line, error = finished[done]
            lately[line].append((at, error))
            done += 1
        then = datetime.fromtimestamp(asked, TORONTO)
        planned = arrived - late
        facts = (
            float(route) if route.isdigit() else 0.0,
            ahead,
            then.hour + then.minute / 60,
            then.weekday(),
            seq,
            guess - planned,
            usual(route, asked),
        )
        found.append(Example(trip, asked, arrived, arrived - guess, facts))
    return found


def split(found: list[Example]) -> tuple[list[Example], list[Example]]:
    """Learn from the first three quarters of the time, and test on the rest.

    Mixing them up at random would let the model learn from the future."""
    found = sorted(found, key=lambda e: e.asked)
    border = found[len(found) * 3 // 4].asked
    learned = {e.trip for e in found if e.asked < border}
    return (
        [e for e in found if e.arrived < border],
        # Another stop of a trip it already knows would be too easy.
        [e for e in found if e.asked >= border and e.trip not in learned],
    )


def gain(test: list[Example], errors: list[float], rounds: int = 400) -> tuple[float, float]:
    """The range the improvement most likely lies in, in seconds. Arrivals of one bus go wrong
    together, so whole trips are drawn again, not single arrivals."""
    trips: dict[str, list[tuple[float, float]]] = defaultdict(list)
    for e, mine in zip(test, errors, strict=True):
        trips[e.trip].append((abs(e.error), abs(mine)))
    groups, r, gains = list(trips.values()), random.Random(1), []
    for _ in range(rounds):
        drawn = [pair for g in r.choices(groups, k=len(groups)) for pair in g]
        gains.append(median(a for a, _ in drawn) - median(b for _, b in drawn))
    gains.sort()
    return gains[rounds // 40], gains[-rounds // 40]


def main() -> None:
    try:
        from sklearn.ensemble import HistGradientBoostingRegressor
    except ImportError:
        sys.exit('This needs scikit-learn: pip install -e ".[learn]"')
    path = Path(__file__).resolve().parent.parent / "data" / "history.db"
    if not path.exists():
        sys.exit("Nothing recorded yet. Leave the server running for a while first.")
    found = examples(sqlite3.connect(path))
    if len(found) < 2000:
        sys.exit("There's too little to learn from yet. Leave the server running for longer.")
    days = {datetime.fromtimestamp(e.arrived, TORONTO).date() for e in found}
    train, test = split(found)
    print(f"{len(found):,} guesses from {len(days)} day(s).")
    print(f"Learning from {len(train):,}, testing on {len(test):,} later ones from other trips.\n")
    if len(train) < 1000 or len(test) < 200:
        sys.exit("That's too few to compare.")
    model = HistGradientBoostingRegressor(
        loss="absolute_error", learning_rate=0.05, max_iter=300, min_samples_leaf=60,
        early_stopping=True, categorical_features=None, random_state=1,
    )  # fmt: skip
    model.fit([e.facts for e in train], [e.error for e in train])
    guessed = model.predict([e.facts for e in test])
    shift = median(e.error for e in train)
    ways = {
        "The TTC": [e.error for e in test],
        "The TTC, moved by its usual error": [e.error - shift for e in test],
        "Our model": [e.error - g for e, g in zip(test, guessed, strict=True)],
    }
    print(f"{'':>34} | usually off by | within a minute")
    for name, errors in ways.items():
        off = [abs(e) for e in errors]
        close = 100 * sum(e <= 60 for e in off) / len(off)
        print(f"{name:>34} | {median(off):>12.0f} s | {close:.0f}%")
    low, high = gain(test, ways["Our model"])
    print(f"\nOur model is better by {low:.0f} to {high:.0f} seconds (95% likely range).")
    if len(days) < DAYS:
        print(f"That proves little so far: it needs {DAYS} days, and has {len(days)}.")
    elif low > 0:
        print("It beats the TTC, so it's worth using.")
    else:
        print("It doesn't clearly beat the TTC, so the TTC's times should stay.")


if __name__ == "__main__":
    main()
