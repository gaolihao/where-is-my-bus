"""The learning part must never peek at the future."""

import sqlite3

import pytest

from bus.learn import examples, gain, split
from bus.measure import Recorder

from .conftest import NOON


@pytest.fixture
def found():
    db = Recorder(":memory:").db
    for i in range(400):
        guess = NOON + 30 * i
        db.execute(
            "INSERT INTO guesses VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("501", f"t{i // 4}", i % 4, 5, guess, 100, guess + 50),
        )
    return examples(db)


def test_it_only_uses_what_was_known_then(found):
    assert found[0].facts[-1] == 0  # nothing had arrived yet
    later = found[200]
    known = [e for e in found if later.asked - 1200 <= e.arrived < later.asked]
    assert later.facts[-1] == pytest.approx(50 * len(known) / (len(known) + 5))


def test_it_learns_from_earlier_and_is_tested_on_later(found):
    train, test = split(found)
    assert max(e.arrived for e in train) < min(e.asked for e in test)
    assert not {e.trip for e in train} & {e.trip for e in test}


def test_the_range_of_the_gain(found):
    low, high = gain(found, [20.0] * len(found))
    assert low == high == 30


def test_an_empty_history():
    db = sqlite3.connect(":memory:")
    Recorder(":memory:")
    db.execute("CREATE TABLE guesses (route, trip, seq, ahead, guess, late_by_plan, arrived)")
    assert examples(db) == []
