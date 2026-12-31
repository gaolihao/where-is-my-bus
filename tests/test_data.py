"""The schedule and the clock."""

from datetime import date, datetime

from bus.clock import TORONTO, clock, day_start, seconds, service_days


def test_a_time_after_midnight_belongs_to_the_day_before():
    then = day_start(date(2026, 12, 30)) + seconds("25:10:00")
    assert datetime.fromtimestamp(then, TORONTO) == datetime(2026, 12, 31, 1, 10, tzinfo=TORONTO)
    assert clock(then) == "1:10 am"


def test_noon_is_noon_on_the_days_the_clocks_change():
    for day in (date(2026, 3, 8), date(2026, 11, 1)):
        assert clock(day_start(day) + seconds("12:00:00")) == "12:00 pm"


def test_last_nights_service_counts_too():
    one_am = datetime(2026, 12, 31, 1, tzinfo=TORONTO).timestamp()
    assert service_days(one_am) == [date(2026, 12, 30), date(2026, 12, 31)]


def test_holidays_change_what_runs(schedule):
    assert schedule.running(date(2026, 12, 24)) == {"week"}
    assert schedule.running(date(2026, 12, 25)) == set()
    assert schedule.running(date(2026, 12, 31)) == {"week", "party"}
    assert schedule.running(date(2027, 1, 7)) == set()  # after this schedule ends
    assert not schedule.covers(date(2027, 1, 7))


def test_the_end_of_the_line_is_not_somewhere_to_wait(schedule):
    day = date(2026, 12, 31)
    assert [c.trip.id for c in schedule.calls_at("20", day, 0, 30 * 3600)] == ["q1", "q2", "late"]
    assert schedule.calls_at("30", day, 0, 30 * 3600) == []


def test_a_stop_with_half_a_location_is_left_out(schedule):
    assert "99" not in schedule.stops
