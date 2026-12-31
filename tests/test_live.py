"""Live times on top of the schedule."""

from datetime import datetime

from google.transit import gtfs_realtime_pb2 as pb

from bus import feed
from bus.clock import TORONTO
from bus.feed import Alert, Prediction, Snapshot, Vehicle

from .conftest import NOON


def see(city, *predictions, at=NOON, vehicles=()):
    city.update(Snapshot(at, list(vehicles), list(predictions)))


def queen(**times):
    return Prediction("q1", "501", "4400", {int(k[1:]): v for k, v in times.items()})


def test_without_live_news_it_uses_the_schedule(city):
    found = city.arrivals(["20"], NOON)
    assert [(a.trip, a.live, a.at - NOON) for a in found] == [
        ("q1", False, 600),
        ("q2", False, 1800),
    ]


def test_a_live_time_replaces_the_scheduled_one(city):
    see(city, queen(_2=NOON + 840, _3=NOON + 1100))
    first = city.arrivals(["20"], NOON)[0]
    assert (first.trip, first.live, first.at, first.late) == ("q1", True, NOON + 840, 240)
    assert first.vehicle == "4400"


def test_a_bus_that_already_passed_is_not_shown_at_its_old_time(city):
    # It has left stop 20 early and is on its way to stop 30.
    see(city, queen(_3=NOON + 60))
    assert [a.trip for a in city.arrivals(["20"], NOON)] == ["q2"]


def test_stop_numbers_in_the_live_feed_are_not_trusted(city):
    """The live feed's "40" is a different corner from the schedule's 40."""
    message = pb.FeedMessage()
    message.header.gtfs_realtime_version = "2.0"
    entity = message.entity.add(id="1")
    entity.trip_update.trip.trip_id = "q1"
    entity.trip_update.trip.route_id = "501"
    stop = entity.trip_update.stop_time_update.add(stop_sequence=2, stop_id="40")
    stop.arrival.time = int(NOON + 660)
    see(city, *feed.predictions(message.SerializeToString(), NOON))
    assert [a.trip for a in city.arrivals(["20"], NOON) if a.live] == ["q1"]
    assert [a.trip for a in city.arrivals(["40"], NOON) if a.live] == []


def test_a_forgotten_train_from_last_month_is_ignored():
    message = pb.FeedMessage()
    message.header.gtfs_realtime_version = "2.0"
    update = message.entity.add(id="1").trip_update
    update.trip.trip_id = "q1"
    update.stop_time_update.add(stop_sequence=1).arrival.time = int(NOON - 30 * 86400)
    update.stop_time_update.add(stop_sequence=2).arrival.time = int(NOON + 60)
    assert feed.predictions(message.SerializeToString(), NOON)[0].times == {2: NOON + 60}


def test_old_news_is_not_called_live(city):
    see(city, queen(_2=NOON + 840))
    assert city.arrivals(["20"], NOON + 60)[0].live
    assert not any(a.live for a in city.arrivals(["20"], NOON + 400))
    assert city.status("501", NOON + 400)["vehicles"] is None


def test_cancelled_trips_and_skipped_stops_are_left_out(city):
    see(city, Prediction("q1", "501", "", {}, cancelled=True))
    assert [a.trip for a in city.arrivals(["20"], NOON)] == ["q2"]
    see(city, Prediction("q1", "501", "", {2: NOON + 600}, skipped=frozenset({2})))
    assert [a.trip for a in city.arrivals(["20"], NOON)] == ["q2"]


def test_just_after_midnight_it_still_knows_last_nights_bus(city):
    # Friday, 00:25. The bus is on Thursday's schedule at 24:30.
    now = datetime(2027, 1, 1, 0, 25, tzinfo=TORONTO).timestamp()
    see(city, Prediction("late", "501", "1", {2: now + 420}), at=now)
    first = city.arrivals(["20"], now)[0]
    assert (first.trip, first.live, first.late) == ("late", True, 120)


def test_two_poles_at_one_corner_show_a_bus_once(city):
    assert [a.trip for a in city.arrivals(["10", "20"], NOON)] == ["q1", "q2"]


def test_only_the_route_asked_for(city):
    assert {a.route for a in city.arrivals(["20", "40"], NOON, {"510"})} == {"510"}


def test_route_status(city):
    city.alerts = [Alert("Detour via King", frozenset({"501"})), Alert("Else", frozenset({"29"}))]
    see(
        city,
        queen(_2=NOON + 900),
        vehicles=[Vehicle("4400", 43.6, -79.4, 90, NOON, "q1", "501", 2)],
    )
    assert city.status("501", NOON) == {
        "vehicles": 1,
        "typical_late": 300,
        "most_late": 300,
        "alerts": ["Detour via King"],
    }


def test_broken_gps_and_finished_alerts_are_dropped():
    message = pb.FeedMessage()
    message.header.gtfs_realtime_version = "2.0"
    message.entity.add(id="1").vehicle.position.latitude = 0
    message.entity[0].vehicle.position.longitude = 0
    assert feed.vehicles(message.SerializeToString())[1] == []
    for n, end in enumerate((NOON - 5, NOON + 5)):
        alert = message.entity.add(id=str(n + 2)).alert
        alert.active_period.add(start=int(NOON - 100), end=int(end))
        alert.description_text.translation.add(text=f"alert {n}")
    assert [a.text for a in feed.alerts(message.SerializeToString(), NOON)] == ["alert 1"]
