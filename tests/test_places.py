"""Understanding where somebody means."""

import pytest


@pytest.mark.parametrize(
    ("said", "stops"),
    [
        ("queen and spadina", {"20", "40"}),
        ("Queen St. W. at Spadina Avenue", {"20", "40"}),
        ("quen & spadna", {"20", "40"}),
        ("dundas west station", {"60"}),
        ("dundas and spadina", {"70"}),
        ("20", {"20"}),
        ("queen", set()),  # it runs right across the city
        ("somewhere nice", set()),
        ("", set()),
    ],
)
def test_finding_a_place(places, said, stops):
    assert {s.id for s in places.find(said)} == stops


def test_only_stops_the_route_serves(places):
    assert {s.id for s in places.find("queen and spadina", {"510"})} == {"40"}


@pytest.mark.parametrize(
    ("said", "routes"),
    [
        ("when is the next 501", ["501"]),
        ("501A to Neville Park", ["501"]),
        ("spadina streetcar", ["510"]),  # not the night one, 310
        ("is line 1 running", ["1"]),
        ("I have 1 hour, it's 5:10", []),
        ("$1 fare", []),
        ("the 777", []),
    ],
)
def test_finding_routes(places, said, routes):
    assert places.routes_in(said) == routes
