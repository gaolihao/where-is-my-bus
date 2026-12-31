"""Reading the TTC's live feeds: where the vehicles are, when they'll arrive, and what's wrong."""

import asyncio
from dataclasses import dataclass, field

import httpx
from google.transit import gtfs_realtime_pb2 as pb

LIVE = "https://bustime.ttc.ca/gtfsrt"
SUBWAY = "https://gtfsrt.ttc.ca/trips/subway?format=binary"
ALERTS = "https://gtfsrt.ttc.ca/alerts/all?format=binary"

TOO_OLD = 120  # the subway feed has kept a train from a month ago, so the past is thrown away


@dataclass(frozen=True)
class Vehicle:
    id: str
    lat: float
    lon: float
    heading: float
    seen: float
    trip: str = ""
    route: str = ""
    next_seq: int = 0
    full: str = ""


@dataclass(frozen=True)
class Prediction:
    """When one trip expects to reach each stop, by the stop's place in line."""

    trip: str
    route: str
    vehicle: str
    times: dict[int, float]
    cancelled: bool = False
    skipped: frozenset[int] = frozenset()


@dataclass(frozen=True)
class Alert:
    text: str
    routes: frozenset[str] = frozenset()
    stops: frozenset[str] = frozenset()


@dataclass
class Snapshot:
    at: float = 0
    vehicles: list[Vehicle] = field(default_factory=list)
    predictions: list[Prediction] = field(default_factory=list)


FULLNESS = {
    "EMPTY": "empty",
    "MANY_SEATS_AVAILABLE": "many seats",
    "FEW_SEATS_AVAILABLE": "few seats",
    "STANDING_ROOM_ONLY": "standing room only",
    "CRUSHED_STANDING_ROOM_ONLY": "very full",
    "FULL": "full",
}


def _message(raw: bytes) -> pb.FeedMessage:
    message = pb.FeedMessage()
    message.ParseFromString(raw)
    return message


def vehicles(raw: bytes) -> tuple[float, list[Vehicle]]:
    message = _message(raw)
    found = []
    for v in (e.vehicle for e in message.entity if e.HasField("vehicle")):
        # A parked bus with a broken GPS reports 0, 0, which is in the ocean off Africa.
        if abs(v.position.latitude) < 1:
            continue
        found.append(
            Vehicle(
                id=v.vehicle.id,
                lat=round(v.position.latitude, 5),
                lon=round(v.position.longitude, 5),
                heading=v.position.bearing,
                seen=v.timestamp,
                trip=v.trip.trip_id,
                route=v.trip.route_id,
                next_seq=v.current_stop_sequence,
                full=FULLNESS.get(pb.VehiclePosition.OccupancyStatus.Name(v.occupancy_status), "")
                if v.HasField("occupancy_status")
                else "",
            )
        )
    return message.header.timestamp, found


def predictions(raw: bytes, now: float) -> list[Prediction]:
    found = []
    trip_kinds, stop_kinds = pb.TripDescriptor, pb.TripUpdate.StopTimeUpdate
    for u in (e.trip_update for e in _message(raw).entity if e.HasField("trip_update")):
        # The stop numbers in here belong to another TTC file, so they are left out on purpose.
        # `live.py` works the stop out from the trip and its place in line instead.
        times, skipped = {}, set()
        for s in u.stop_time_update:
            moment = s.arrival.time or s.departure.time
            if s.schedule_relationship == stop_kinds.SKIPPED:
                skipped.add(s.stop_sequence)
            elif moment >= now - TOO_OLD:
                times[s.stop_sequence] = float(moment)
        found.append(
            Prediction(
                trip=u.trip.trip_id,
                route=u.trip.route_id,
                vehicle=u.vehicle.id,
                times=times,
                cancelled=u.trip.schedule_relationship == trip_kinds.CANCELED,
                skipped=frozenset(skipped),
            )
        )
    return found


def alerts(raw: bytes, now: float) -> list[Alert]:
    found: dict[str, Alert] = {}
    for a in (e.alert for e in _message(raw).entity if e.HasField("alert")):
        periods = a.active_period
        if periods and not any(p.start <= now and (not p.end or now <= p.end) for p in periods):
            continue
        texts = a.description_text.translation or a.header_text.translation
        text = " ".join(texts[0].text.split()) if texts else ""
        if text:
            old = found.get(text, Alert(text))
            found[text] = Alert(
                text,
                old.routes | {i.route_id for i in a.informed_entity if i.route_id},
                old.stops | {i.stop_id for i in a.informed_entity if i.stop_id},
            )
    return list(found.values())


async def snapshot(client: httpx.AsyncClient) -> Snapshot:
    where, when, under = await asyncio.gather(
        client.get(f"{LIVE}/vehicles"),
        client.get(f"{LIVE}/trips"),
        client.get(SUBWAY),
        return_exceptions=True,
    )
    # The buses are the point, so losing them is a failure. Losing the subway isn't.
    for reply in (where, when):
        if isinstance(reply, BaseException):
            raise reply
        reply.raise_for_status()
    at, found = vehicles(where.content)
    times = predictions(when.content, at)
    if not isinstance(under, BaseException) and under.status_code == 200:
        times += [p for p in predictions(under.content, at) if p.times]
    return Snapshot(at, found, times)


async def current_alerts(client: httpx.AsyncClient, now: float) -> list[Alert]:
    reply = await client.get(ALERTS)
    reply.raise_for_status()
    return alerts(reply.content, now)
