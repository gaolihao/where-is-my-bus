"""Answering a question.

1. Work out what is being asked. Plain questions are understood by simple rules in under a
   millisecond. Only the unclear ones go to the language model.
2. Look up the facts.
3. Write the answer. The model never writes facts. This file writes the live times. For questions
   about rules, the model finds the right lines on the TTC's pages, and people read those.
"""

import asyncio
import json
import re
import time
from collections import OrderedDict, defaultdict
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from difflib import get_close_matches
from itertools import pairwise

from .clock import TORONTO, clock, day_start
from .journey import WALK, Journey, Planner, Spot, choose
from .live import Arrival, City
from .model import Model, ModelError
from .places import LANDMARKS, NICKNAMES, SIDES, WEAK, Places, metres, words
from .reading import (
    DAYS,
    ENDS,
    OTHERS,
    RULES,
    STATUS,
    TIME,
    TRIP,
    WHEN,
    at_time,
    day_in,
    from_to,
    place_in,
    sign,
    tidy,
)  # fmt: skip
from .rules import ASKED, TOPICS, Passage, Rules, defined, pieces, plain, terms
from .schedule import Stop

LOST = (
    "I couldn't tell which stop or route you mean. Try two streets, "
    "such as “next 510 at Spadina and Queen”."
)

KINDS = ["arrivals", "status", "others", "trip", "rules", "none"]
SHAPE = {
    "type": "object",
    "properties": {
        "kind": {
            "type": "string",
            "enum": KINDS,
        },
        "routes": {"type": "array", "items": {"type": "string"}},
        "place": {"type": "string"},
        "to": {"type": "string"},
    },
    "required": ["kind", "routes", "place", "to"],
    "additionalProperties": False,
}
PLAN = """You sort questions about public transit in Toronto. Reply with JSON only.
kind: "arrivals" for when something comes to a stop, "status" for delays or detours on a route,
"others" for other routes near a stop, "trip" for getting from one place to another,
"rules" for fares, bikes, pets, passes, washrooms, lost
things and other policies. A corner or station with no other question means "arrivals".
"none" for anything that isn't about riding transit.
routes: route numbers that were said, such as ["501"]. Never guess one.
place: the corner or station that was said, in as few words as possible, or "". For a trip, it's
where they start.
to: for a trip, the place they're going to, or ""."""
PICKED = {
    "type": "object",
    "properties": {
        "pieces": {"type": "array", "items": {"type": "integer"}, "maxItems": 2},
    },
    "required": ["pieces"],
    "additionalProperties": False,
}
PICK = """Below are numbered pieces of the Toronto transit website, then a question.
Reply with JSON: the number of the piece that answers the question, or the two best ones if both
are needed. If no piece answers it, reply {"pieces": []}."""


FITTING = {
    "type": "object",
    "properties": {"answers": {"type": "boolean"}},
    "required": ["answers"],
    "additionalProperties": False,
}
FITS = """Below is part of the Toronto transit website, then a question. Is the text about the same
thing as the question, so that it tells the person what they asked? Reply with JSON:
{"answers": true} or {"answers": false}."""


@dataclass(frozen=True)
class Plan:
    kind: str
    routes: tuple[str, ...] = ()
    place: str = ""
    when: float | None = None
    vehicle: str = ""  # "subway" or "streetcar", when only those are wanted
    to: str = ""  # the end of a trip
    by: bool = False  # `when` is when to be there, not when to leave


@dataclass
class Answer:
    text: str
    title: str = ""
    rows: list[dict] = field(default_factory=list)  # the same arrivals as in `text`, for the board
    notes: list[str] = field(default_factory=list)
    by: str = "server"  # for rules: "model" or "page", by what found the lines
    kind: str = ""
    links: list[dict] = field(default_factory=list)
    stops: list[str] = field(default_factory=list)
    vehicles: list[str] = field(default_factory=list)
    routes: list[str] = field(default_factory=list)
    place: str = ""
    to: str = ""
    ways: list[dict] = field(default_factory=list)  # for a trip, the same as in `text`
    saved: bool = False  # an earlier answer to the same question
    ms: int = 0


def short(alert: str, limit: int = 230) -> str:
    """The first sentences of an alert. Some of them are as long as a letter."""
    if len(alert) <= limit:
        return alert
    end = alert.rfind(". ", 0, limit)
    return alert[: end + 1] if end > 60 else alert[:limit].rsplit(" ", 1)[0] + "…"


def _list(items: list[str]) -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def _minutes(seconds: float) -> str:
    n = max(0, round(seconds / 60))
    return "now" if n == 0 else f"in {n} min"


def _lateness(late: int | None) -> str:
    if late is None or abs(late) < 90:
        return ""
    n = round(abs(late) / 60)
    return f"{n} min {'late' if late > 0 else 'early'}"


class Assistant:
    def __init__(
        self, city: City, places: Places, rules: Rules, model: Model | None = None
    ) -> None:
        self.city, self.places, self.rules, self.model = city, places, rules, model
        self._saved: OrderedDict[str, Answer] = OrderedDict()
        self._planner: Planner | None = None
        self.counts: dict[str, int] = defaultdict(int)

    @property
    def planner(self) -> Planner:
        if self._planner is None:
            self._planner = Planner(self.places.schedule)
        return self._planner

    def spot(self, text: str) -> Spot | None:
        """A corner, a station or a famous place."""
        name = " ".join(re.findall(r"[a-z0-9']+", text.lower()))
        name = NICKNAMES.get(name, name).removeprefix("the ")
        if at := LANDMARKS.get(name):
            stops = (Stop("", name, *at),)
            return Spot(self._corner(name), stops, True)
        stops = self.places.find(name)
        if not stops:
            return None
        return Spot(self._corner(name) if len(stops) > 1 else tidy(stops[0].name), tuple(stops))

    # Step 1: what is being asked?

    def _trip_plan(self, text: str, now: float, before: Plan | None) -> Plan | None:
        low = text.lower()
        if re.search(RULES, low) and not re.search(r"\bget\b|\bgo\b|\bway\b", low):
            return None
        if self.places.routes_in(text) and re.search(STATUS, low):
            return None
        start, end = from_to(text)
        by = bool(re.search(rf"\b(?:by|before|(?:arriv\w*|there) (?:at|by))\s*{TIME}", low))
        when = at_time(text, now)
        if before and before.kind == "trip" and before.to and not before.place and not end:
            # "Where are you starting from?" "Union."
            start = re.sub(r"^(?:from|i'?m (?:at|in)|at)\s+", "", low).strip(" ?.!,")
            if self.spot(start):
                return Plan("trip", (), start, when, to=before.to, by=by)
        if not end or not (re.search(TRIP, low) or (self.spot(start) and self.spot(end))):
            return None
        return Plan("trip", (), start, when, to=end, by=by)

    def _ends_plan(self, text: str, now: float, before: Plan | None) -> Plan | None:
        low = text.lower()
        m = re.search(ENDS, low)
        routes = tuple(self.places.routes_in(text))
        if not m:
            # "Where would you catch the last one?" "At Union."
            if before and before.kind in ("first", "last") and not before.place:
                place = re.sub(r"^(?:at|from)\s+", "", low).strip(" ?.!,")
                if self.places.find(place):
                    return Plan(before.kind, routes or before.routes, place)
            return None
        place = place_in(re.sub(rf"\b(?:on )?(?:{'|'.join(DAYS)})s?\b", "", low))
        if not self.places.find(place):
            small = "bus|train|streetcar|subway|tonight|today|tomorrow|line|does|is|the"
            rest = re.sub(rf"{ENDS}|{WHEN}|{STATUS}|\b(?:{small}|{'|'.join(DAYS)})\b", " ", low)
            rest = " ".join(re.sub(r"\b\d+\b", " ", rest).split()).strip(" ?.!,")
            place = rest if self.places.find(rest) else ""
        if not place and before and before.place:
            place, routes = before.place, routes or before.routes
        kind = "first" if m["first"] or m["start"] else "last"
        return Plan(kind, routes, place, day_in(text, now))

    def quick_plan(self, text: str, now: float, before: Plan | None = None) -> Plan | None:
        if found := self._ends_plan(text, now, before) or self._trip_plan(text, now, before):
            return found
        low = text.lower()
        routes = tuple(self.places.routes_in(text))
        place, when = place_in(text), at_time(text, now)
        if m := re.search(rf"([a-z']+) at {re.escape(place)}", low) if place else None:
            # "501, queen at bathurst": the word before "at" can be the other street.
            place = f"{m[1]} and {place}" if self.places.find(f"{m[1]} and {place}") else place
        there = bool(place and self.places.find(place))
        if not there and routes and re.search(STATUS, low):
            return Plan("status", routes)
        if not there and not re.search(RULES, low):
            # "king and bathurst" on its own, or "504 king and bathurst".
            rest = re.sub(r"\b(?:at\s+)?\d{1,2}(?::\d\d)?\s*[ap]\.?m\b\.?|\btomorrow\b", " ", low)
            rest = re.sub(r"\b\d{1,3}[a-z]?\b", " ", rest)
            rest = re.sub(rf"{WHEN}|{STATUS}|\b(?:is|the|bus|streetcar|a|will|there)\b", " ", rest)
            if self.places.find(rest):
                place, there = rest.strip(" ?.!,"), True
        if there and re.search(r"elevator|escalator|\blift", low):
            return Plan("lifts", (), place)
        others = re.search(OTHERS, low)
        if there:
            if re.search(RULES, low) and not routes and not re.search(WHEN, low):
                return Plan("rules")
            return Plan("others" if others else "arrivals", routes, place, when)
        if re.search(RULES, low) and not re.search(r"\bnext\b|arriv", low):
            return Plan("rules")
        if routes and not place and re.search(STATUS, low):
            return Plan("status", routes)
        if before and not place:
            # A follow-up: "and the 510?" or "what else is near there?"
            if before.place and (others or routes or re.search(WHEN, low) or when):
                kind = "others" if others else "arrivals"
                return Plan(kind, routes or (() if others else before.routes), before.place, when)
            if before.routes and re.search(STATUS, low):
                return Plan("status", before.routes)
        # "the 29?" is about how it's doing. A longer sentence could be about anything.
        if routes and not place and len(words(text)) <= 4:
            return Plan("status", routes)
        return None

    async def plan(self, text: str, now: float, before: Plan | None) -> tuple[Plan | None, bool]:
        if quick := self.quick_plan(text, now, before):
            return replace(quick, vehicle=self.places.kind_in(text)), False
        if not self.model:
            return None, False
        try:
            said = json.loads(await self.model.say(PLAN, text, SHAPE, 90))
            kind, place, to = said["kind"], str(said["place"]), str(said.get("to", ""))
            # The model may only pass on a route that was really said.
            routes = tuple(r for r in self.places.routes_in(text) if r in map(str, said["routes"]))
        except (ModelError, ValueError, KeyError, TypeError):
            return None, True
        if kind == "trip":
            if not to or not self._said(to, text) or (place and not self._said(place, text)):
                return None, True
            return Plan("trip", (), place, at_time(text, now), to=to), True
        if kind == "none" or (kind in ("arrivals", "others") and not self._said(place, text)):
            return None, True
        if kind == "status" and not routes:
            return None, True
        return Plan(kind, routes, place, at_time(text, now), self.places.kind_in(text)), True

    def _said(self, place: str, text: str) -> bool:
        """The model once made up a corner that nobody had mentioned."""
        typed = words(text)
        said = [w for w in words(place) if w not in WEAK and w not in SIDES]
        real = all(get_close_matches(w, typed, 1, 0.75) for w in said)
        return real and bool(self.places.find(place) or self.spot(place))

    # Steps 2 and 3: look it up, and say it.

    async def answer(
        self, text: str, now: float | None = None, before: Plan | None = None
    ) -> Answer:
        now = time.time() if now is None else now
        started = time.perf_counter()
        text = " ".join(text.split())[:300]
        plan, asked = await self.plan(text, now, before)
        if not plan:
            found = Answer(LOST, kind="none")
        elif plan.kind == "rules":
            found = await self.about_rules(text)
        elif plan.kind == "lifts":
            found = self.about_lifts(plan)
        elif plan.kind == "trip":
            found = await asyncio.to_thread(self.about_trip, plan, now)
        elif plan.kind in ("first", "last"):
            found = self.about_ends(plan, now)
        elif plan.kind == "status":
            found = self.about_routes(plan, now)
        else:
            found = self.about_stop(plan, now)
        if asked:
            self.counts["sorted by the model"] += 1
        found.ms = round((time.perf_counter() - started) * 1000)
        self.counts[f"{found.kind}, written by the {found.by}"] += 1
        self.counts["saved"] += found.saved
        return found

    def about_trip(self, plan: Plan, now: float) -> Answer:
        base = {"kind": "trip", "place": plan.place, "to": plan.to}
        start, end = self.spot(plan.place) if plan.place else None, self.spot(plan.to)
        if not end:
            text = f"I couldn't find “{plan.to}”. Try a station or two streets."
            return Answer(text, kind="none")
        if not start:
            wrong = f"I couldn't find “{plan.place}”. " if plan.place else ""
            text = f"{wrong}Where are you starting from? A station or two streets works best."
            return Answer(text, **{**base, "place": ""})
        when = max(plan.when or now, now)
        if not self.places.schedule.covers(datetime.fromtimestamp(when, TORONTO).date()):
            return Answer("The TTC hasn't published the schedule for that day yet.", **base)
        title = f"{start.name} to {end.name}"
        near = min(metres(a, b) for a in start.stops for b in end.stops) / WALK
        if near < 90:
            return Answer(f"{start.name} and {end.name} are right beside each other.", **base)
        late, gone = self.city.news(now) if when - now < 3600 else ({}, set())
        if plan.by:
            ways = self.planner.arriving(start, end, when, late=late, gone=gone)
            ways = [w for w in ways if w.leaves >= now - 60]
        else:
            ways = self.planner.search(start, end, when, late, gone)
        ways = choose(ways)
        on_foot = f"It's about a {round(near / 60)} minute walk."
        if not ways or near <= ways[0].arrives - when and near < 600:
            if near < 2400:
                here = [s.id for s in end.stops if s.id]
                return Answer(f"{title}: {on_foot}", stops=here, **base)
            why = f"in time for {clock(when)}" if plan.by else "in the next 5 hours"
            return Answer(f"I can't find a way from {title} {why}.", **base)
        ways = [self.planner.drawn(w) for w in ways]
        lines = [f"{title}:"]
        for i, way in enumerate(ways):
            lines.append(("" if not i else "Or, with fewer changes: ") + self._way(way))
        used = {r.route for w in ways for r in w.rides}
        notes = [f"Note: {a}" for a in self._alerts(used)[:2]] if when - now < 3600 else []
        return Answer(
            "\n".join(lines + notes),
            title=title,
            ways=[self._drawn(w) for w in ways],
            notes=notes,
            routes=[],
            **base,
        )

    def _way(self, way: Journey) -> str:
        took = round((way.arrives - way.leaves) / 60)
        said = [f"leave at {clock(way.leaves)}, arrive at {clock(way.arrives)} ({took} min)."]
        for r in way.rides:
            if r.walk >= 90:
                said.append(f"Walk {round(r.walk / 60)} min.")
            side, end = sign(r.sign)
            name = f"**{r.route}**{f' {side}' if side else ''}{f' to {end}' if end else ''}"
            said.append(
                f"{clock(r.leaves)}: take the {name} from {tidy(r.start.name)} "
                f"to {tidy(r.end.name)}, {clock(r.arrives)}."
            )
        if way.walk >= 90:
            said.append(f"Walk {round(way.walk / 60)} min.")
        return " ".join(said)

    def _drawn(self, way: Journey) -> dict:
        rides = []
        for r in way.rides:
            side, end = sign(r.sign)
            rides.append(
                {
                    "route": r.route,
                    "kind": self.places.schedule.routes[r.route].kind,
                    "side": side,
                    "to": end,
                    "walk": round(r.walk / 60),
                    "from": tidy(r.start.name),
                    "off": tidy(r.end.name),
                    "leaves": r.leaves,
                    "arrives": r.arrives,
                    "stops": r.stops,
                    "live": r.live,
                    "path": r.path,
                }
            )
        end = round(way.walk / 60)
        return {"leaves": way.leaves, "arrives": way.arrives, "walk": end, "rides": rides}

    def about_ends(self, plan: Plan, now: float) -> Answer:
        """The first or last one at a stop. A night is the longest gap in the small hours."""
        if not plan.place:
            which = f"the {plan.kind} {'one' if not plan.routes else plan.routes[0]}"
            text = f"Where would you catch {which}? It's at a different time at each stop."
            return Answer(text, kind=plan.kind, routes=list(plan.routes))
        routes = set(plan.routes)
        if plan.vehicle and not routes:
            every = self.places.schedule.routes.values()
            routes = {r.id for r in every if r.kind == plan.vehicle}
        stops = self.places.find(plan.place, routes or None) or self.places.find(plan.place)
        corner = self._corner(plan.place)
        today = datetime.fromtimestamp(plan.when or now, TORONTO).date()
        if not self.places.schedule.covers(today):
            return Answer("The TTC hasn't published the schedule for that day yet.", kind=plan.kind)
        # The last one tonight is before the gap that follows today, and the first one tomorrow is
        # after it. At 1 am, last night isn't over yet.
        one = timedelta(days=1)
        if plan.kind == "last":
            nights = [today] if plan.when else [today - one, today]
        else:
            nights = [today - one] if plan.when else [today - one, today]
        rows, lines, all_night = [], [], []
        for (route, _), calls in self._calls([s.id for s in stops], nights, routes).items():
            for night in nights:
                gap = self._gap(calls, night)
                if gap is None:
                    all_night.append(route)
                    break
                found = gap[plan.kind == "first"]
                if found and (plan.when or found.at >= now - 60):
                    rows.append(self._row(route, [found], True))
                    lines.append(self._line(route, [found], now, True))
                    break
        order = sorted(range(len(rows)), key=lambda i: (rows[i]["at"], rows[i]["route"]))[:10]
        rows, lines = [rows[i] for i in order], [lines[i] for i in order]
        notes = []
        if all_night:
            names = sorted(set(all_night), key=int)
            verb = "runs" if len(names) == 1 else "run"
            notes.append(f"The {_list(names)} {verb} all night here.")
        base = {"kind": plan.kind, "stops": [s.id for s in stops], "place": plan.place}
        base["routes"] = sorted(plan.routes)
        if not rows:
            text = "\n".join(notes) or f"I can't find a {plan.kind} one at {corner} on that day."
            return Answer(text, **base)
        day = f"{datetime.fromtimestamp(rows[0]['at'] - 4 * 3600, TORONTO):%A}"
        # "Thursday, 1:18 am" could mean early on Thursday.
        after = datetime.fromtimestamp(rows[-1]["at"], TORONTO).hour < 4
        day += " night" if plan.kind == "last" and after else ""
        title = f"{plan.kind.capitalize()} at {corner}, {day}"
        text = "\n".join([f"{title}:", *lines, *notes])
        return Answer(text, title=title, rows=rows, notes=notes, **base)

    def _calls(
        self, stops: list[str], nights: list[date], routes: set[str]
    ) -> dict[tuple[str, str], list[Arrival]]:
        """Everything planned at some stops on these nights, by route and direction."""
        found: dict[tuple[str, str], dict[str, Arrival]] = defaultdict(dict)
        days = {n + timedelta(days=d) for n in nights for d in (0, 1)}
        for day in sorted(days):
            begin = day_start(day)
            for stop in stops:
                for c in self.places.schedule.calls_at(stop, day, 0, 40 * 3600):
                    if routes and c.trip.route not in routes:
                        continue
                    where = self.places.schedule.stops[stop]
                    a = Arrival(c.trip.route, c.trip.sign, where, begin + c.at, False)
                    key = a.route, sign(a.sign)[0] or a.sign
                    found[key].setdefault(f"{day}{c.trip.id}", a)
        return {k: sorted(v.values(), key=lambda a: a.at) for k, v in found.items()}

    @staticmethod
    def _gap(calls: list[Arrival], night: date) -> tuple[Arrival | None, Arrival | None] | None:
        """The last one before the night's longest gap and the first one after it, or None if there
        is always another one within an hour and a quarter."""
        midnight = day_start(night) + 24 * 3600
        begin, end = midnight - 24 * 3600, midnight + 24 * 3600
        calls = [a for a in calls if begin <= a.at <= end]
        if not calls:
            return None, None
        small = midnight + 3600, midnight + 6 * 3600  # 1 am to 6 am
        ends = [None, *calls, None]
        gaps = []
        for a, b in pairwise(ends):
            begins, stops = a.at if a else begin, b.at if b else end
            if begins < small[1] and stops > small[0]:
                gaps.append((stops - begins, a, b))
        longest = max(gaps, key=lambda g: g[0])
        return None if longest[0] <= 75 * 60 else longest[1:]

    def about_stop(self, plan: Plan, now: float) -> Answer:
        routes = set(plan.routes) if plan.kind == "arrivals" else set()
        if plan.vehicle and not routes and plan.kind == "arrivals":
            every = self.places.schedule.routes.values()
            routes = {r.id for r in every if r.kind == plan.vehicle}
        stops = self.places.find(plan.place, routes or None) or self.places.find(plan.place)
        when = plan.when or now
        here = [s.id for s in stops]
        later = when - now > 120
        found = self.city.arrivals(here, when, routes or None, 24)
        base = {
            "kind": plan.kind,
            "stops": here,
            "routes": sorted(plan.routes),
            "place": plan.place,
        }
        corner = self._corner(plan.place)
        if not found:
            what = f"the {_list(sorted(routes))}" if plan.routes else "anything"
            text = f"I don't see {what} at {corner} in the next 3 hours."
            if routes and not self.places.find(plan.place, routes):
                what = f"The {_list(sorted(routes))}" if plan.routes else f"The {plan.vehicle}"
                text = f"{what} doesn't stop at {corner}."
                also = sorted(
                    {r for s in stops for r in self.places.schedule.serves[s.id]}, key=int
                )
                text += f" These do: {_list(also)}."
            return Answer(text, **base)
        groups: dict[tuple[str, str], list[Arrival]] = defaultdict(list)
        for a in found:
            groups[a.route, sign(a.sign)[0] or a.sign].append(a)
        title = f"{corner}{f', from {clock(when)}' if later else ''}"
        lines, rows, notes = [f"At {title}:"], [], []
        for (route, _), coming in list(groups.items())[:8]:
            lines.append(self._line(route, coming, when, later))
            rows.append(self._row(route, coming, later))
        if not later and not self.city.fresh(now):
            notes.append("The TTC's live times aren't available right now, so these are scheduled.")
        for alert in self._alerts({r for r, _ in groups} if routes else set())[:2]:
            notes.append(f"Note: {alert}")
        seen = [g[0].vehicle for g in groups.values() if g[0].live and g[0].vehicle]
        text = "\n".join(lines + notes)
        return Answer(text, title=title, rows=rows, notes=notes, vehicles=seen[:6], **base)

    def _row(self, route: str, coming: list[Arrival], later: bool) -> dict:
        first = coming[0]
        side, end = sign(first.sign)
        info = self.places.schedule.routes[route]
        return {
            "route": route,
            "kind": info.kind,
            "side": side,
            "to": end,
            "at": first.at,
            "live": first.live,
            "later": later,
            "late": _lateness(first.late),
            "then": [a.at for a in coming[1:3]],
            "vehicle": first.vehicle,
        }

    def _line(self, route: str, coming: list[Arrival], when: float, later: bool) -> str:
        first = coming[0]
        side, end = sign(first.sign)
        name = f"**{route}**{f' {side}' if side else ''}{f' to {end}' if end else ''}"
        # Nobody wants to work out what "in 125 min" means.
        far = later or first.at - when > 3600
        soon = clock(first.at) if far else f"{_minutes(first.at - when)} ({clock(first.at)})"
        notes = [] if later else ["live" if first.live else "scheduled, not tracked"]
        if gap := _lateness(first.late):
            notes.append(gap)
        line = f"{name}: {soon}{f', {_list(notes)}' if notes else ''}"
        after = [clock(a.at) for a in coming[1:3]]
        return f"{line}. Then {_list(after)}." if after else f"{line}."

    def _corner(self, place: str) -> str:
        small = {"and", "at", "of", "the"}
        if place.isdigit():
            return self.places.schedule.stops[place].name
        loud = {"tmu", "rom", "ago", "cn"}
        return " ".join(
            w if w in small else w.upper() if w in loud else w.capitalize() for w in place.split()
        )

    def _alerts(self, routes: set[str]) -> list[str]:
        return [short(a.text) for a in self.city.alerts if a.routes & routes]

    def about_lifts(self, plan: Plan) -> Answer:
        """Elevators and escalators. Their alerts start with the station's name."""
        name = [w for w in words(plan.place) if w != "station"]
        broken = [
            short(a.text)
            for a in self.city.alerts
            if re.search("elevator|escalator", a.text.lower())
            and words(a.text.partition(":")[0].lower().replace("station", "")) == name
        ]
        corner = self._corner(plan.place)
        text = "\n".join(broken) or f"The TTC has no elevator or escalator alerts for {corner}."
        stops = [s.id for s in self.places.find(plan.place)]
        return Answer(text, kind="lifts", stops=stops, place=plan.place)

    def about_routes(self, plan: Plan, now: float) -> Answer:
        lines, seen = [], []
        for route in plan.routes[:3]:
            info = self.places.schedule.routes[route]
            now_is = self.city.status(route, now)
            label = f"**{route} {info.name}**" if info.kind != "subway" else f"**Line {route}**"
            count, usual = now_is["vehicles"], now_is["typical_late"]
            if count is None:
                line = f"{label}: the TTC's live times aren't available right now."
            elif info.kind == "subway":
                line = f"{label}: I can only see alerts, not where the trains are."
            elif not count:
                line = f"{label}: I can't see any vehicles on it right now."
            else:
                gap = _lateness(usual)
                more = "" if count == 1 else "es" if info.kind == "bus" else "s"
                line = f"{label}: {count} {info.kind}{more} out"
                line += f", typically {gap}." if gap else ", mostly on time."
                if (now_is["most_late"] or 0) >= max(300, (usual or 0) + 180):
                    line += f" The latest one is {_lateness(now_is['most_late'])}."
            lines.append(line)
            lines += [short(a) for a in now_is["alerts"][:3]] or ["No alerts from the TTC."]
            seen += [v.id for v in self.city.vehicles if v.route == route]
        routes = list(plan.routes)
        return Answer("\n".join(lines), kind="status", vehicles=seen, routes=routes)

    async def about_rules(self, text: str) -> Answer:
        """The TTC's own words that answer a question about the rules.

        The model used to write these answers. It once said yes to a bike on the 5 pm subway, from
        a page that says no, so now it only points at the lines and people read them for themselves.
        """
        # Rules change slowly, so an earlier answer is still right. Arrival times never come here.
        key = " ".join(sorted(set(words(text))))
        if key in self._saved:
            self._saved.move_to_end(key)
            return replace(self._saved[key], saved=True)
        nothing = Answer("I couldn't find that on the TTC's pages.", kind="rules")
        found = self.rules.search(text, 4)
        if not found:
            return nothing
        choices: list[tuple[Passage, str]] = []
        for passage in found:
            for piece in pieces(passage.text):
                if sum(len(c[1]) for c in choices) + len(piece) < 2000:
                    choices.append((passage, piece))
        picked = await self._pick(text, choices) if self.model else None
        if picked is None:
            # Without a model, show the piece that shares the most words with the question.
            asked = {ASKED.get(w, w) for w in terms(text)}
            asked = {TOPICS.get(w, w) for w in asked}
            best = [c for c in choices if c[0] is found[0]] or choices
            shown, by = [max(best, key=lambda c: len(asked & set(terms(c[1]))))], "page"
        elif not picked or not await self._fits(text, [choices[i][1] for i in picked]):
            shown, by = [], "model"
        else:
            shown, by = [choices[i] for i in picked], "model"
            # Small models read tables badly. If somebody wants a price and the passage it chose
            # has a table of them, that's what to show.
            if "$" in {ASKED.get(w, w) for w in terms(text)}:
                title = shown[0][0].title
                tables = [c for c in choices if c[0].title == title and "$" in c[1] and "|" in c[1]]
                shown = tables[:1] or shown
        answer = nothing
        if shown:
            page = shown[0][0]
            links = {p.link: {"title": p.title, "link": p.link} for p, _ in shown}
            quote = "\n".join(piece for _, piece in shown)
            text = f"From the TTC's page “{page.title}”:\n{quote}"
            if extra := defined(quote, [p for p in self.rules.passages if p.link == page.link]):
                text += f"\n{extra}"
            answer = Answer(text, by=by, kind="rules", links=list(links.values()))
        if picked is not None:
            self._saved[key] = answer
            if len(self._saved) > 500:
                self._saved.popitem(last=False)
        return answer

    async def _fits(self, text: str, shown: list[str]) -> bool:
        """A second look. Asked for the best piece, a small model likes to pick something."""
        try:
            question = "\n".join([*map(plain, shown), "", f"Question: {text}"])
            return bool(json.loads(await self.model.say(FITS, question, FITTING, 10))["answers"])
        except (ModelError, ValueError, KeyError, TypeError):
            return True

    async def _pick(self, text: str, choices: list[tuple[Passage, str]]) -> list[int] | None:
        """Which pieces answer the question. None when the model couldn't be asked."""
        lines, title = [], ""
        for i, (passage, piece) in enumerate(choices, 1):
            if passage.title != title:
                title = passage.title
                lines.append(f"## {title}")
            lines.append(f"[{i}] {plain(piece)}")
        try:
            question = "\n".join([*lines, "", f"Question: {text}"])
            numbers = json.loads(await self.model.say(PICK, question, PICKED, 30))["pieces"]
            return list(dict.fromkeys(n - 1 for n in numbers if 0 < n <= len(choices)))[:2]
        except (ModelError, ValueError, KeyError, TypeError):
            return None
