"""What the tests share."""

from datetime import datetime

import pytest

from bus.clock import TORONTO
from bus.live import City
from bus.places import Places
from bus.schedule import Schedule

from .city import build

# A Thursday morning.
NOON = datetime(2026, 12, 31, 12, tzinfo=TORONTO).timestamp()


@pytest.fixture(scope="session")
def schedule(tmp_path_factory):
    folder = tmp_path_factory.mktemp("city")
    build(folder)
    return Schedule(folder / "schedule.db")


@pytest.fixture
def city(schedule):
    return City(schedule)


@pytest.fixture(scope="session")
def places(schedule):
    return Places(schedule)
