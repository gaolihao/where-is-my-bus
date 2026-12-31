"""Measuring how good the predictions were."""

from bus.feed import Prediction, Snapshot, Vehicle
from bus.measure import Recorder, report

from .conftest import NOON


def news(now, heading_for, guess):
    bus = Vehicle("4400", 43.6, -79.4, 0, now, "q1", "501", heading_for)
    return Snapshot(now, [bus], [Prediction("q1", "501", "4400", {2: guess})])


def test_a_prediction_is_compared_with_what_happened(city):
    # It's scheduled at 12:10. Five minutes ahead the TTC says 12:12, and it comes at 12:12:40.
    recorder = Recorder(":memory:")
    recorder.update(city, news(NOON + 420, 2, NOON + 720))
    recorder.update(city, news(NOON + 440, 2, NOON + 755))  # only the first guess counts
    recorder.update(city, news(NOON + 750, 2, NOON + 760))
    recorder.update(city, news(NOON + 770, 3, NOON + 9999))
    assert report(recorder.db) == [
        {
            "ahead": 5,
            "arrivals": 1,
            "live": 40,
            "schedule": 160,
            "live_within_minute": 100,
            "schedule_within_minute": 0,
        }
    ]


def test_a_long_silence_is_not_used(city):
    recorder = Recorder(":memory:")
    recorder.update(city, news(NOON + 420, 2, NOON + 720))
    recorder.update(city, news(NOON + 770, 3, NOON + 9999))
    assert report(recorder.db) == []
