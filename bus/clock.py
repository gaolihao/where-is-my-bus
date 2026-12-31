"""Toronto time, and the way a transit schedule counts it.

A schedule can say 25:10, which means ten past one the next morning. The bus still belongs to the
day before, so every scheduled time needs a service day to go with it.
"""

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

TORONTO = ZoneInfo("America/Toronto")


def day_start(day: date) -> float:
    """The moment 00:00 stands for on this service day.

    It's counted back from noon, as the schedule format asks, so it's right even on the two days
    a year when the clocks change.
    """
    noon = datetime(day.year, day.month, day.day, 12, tzinfo=TORONTO)
    return noon.timestamp() - 12 * 3600


def service_days(now: float) -> list[date]:
    """Yesterday and today, because last night's buses may still be running."""
    today = datetime.fromtimestamp(now, TORONTO).date()
    return [today - timedelta(days=1), today]


def seconds(text: str) -> int:
    """ "25:10:00" as seconds since the start of the service day."""
    hours, minutes, secs = text.split(":")
    return int(hours) * 3600 + int(minutes) * 60 + int(secs)


def clock(moment: float) -> str:
    """A time as people write it: 5:07 pm."""
    then = datetime.fromtimestamp(moment, TORONTO)
    return f"{then.hour % 12 or 12}:{then.minute:02d} {'am' if then.hour < 12 else 'pm'}"
