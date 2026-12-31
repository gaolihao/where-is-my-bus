"""Answering a question.

1. Work out what is being asked. Plain questions are understood by simple rules in under a
   millisecond. Only the unclear ones go to the language model.
2. Look up the facts.
3. Write the answer. Live times are always written by this file, never by the model. The model
   writes answers about rules, from the TTC's own pages, and `check.py` throws away any answer
   with a number that isn't in them.
"""

import json
import re
import time
from collections import OrderedDict, defaultdict
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta

from .check import made_up
from .clock import TORONTO, clock
from .live import Arrival, City
from .model import Model, ModelError
from .places import Places, words
from .rules import ASKED, Rules, terms

STATUS = (
    r"delay|late\b|on time|detour|running|problem|issue|status|closed|disrupt|alert|how is|how's"
)
WHEN = r"next|when|arriv|how long|how soon|coming|minutes|\bdue\b|\bwait\b|where"
OTHERS = (
    r"instead|alternative|another way|other (?:bus|route|option)|else can|what else|near(?:by)?\b"
)
RULES = (
    r"fare|cost|price|\bpay|how much|presto|transfer\b|bike|bicycle|scooter|\bpets?\b|dog|"
    r"stroller|refund|monthly|pass\b|senior|student|child|kids?\b|wheelchair|elevator|lost|"
    r"smok|alcohol|\bfood|\beat|luggage|allowed|\brules?\b|credit card|debit|cash|wi-?fi"
)
CANNOT = [
    (
        r"\b(?:last|first) (?:bus|train|streetcar|subway|one|\d+)",
        "I can't look up the first or last trip of the day yet. "
        "Ask me about a time instead, such as “510 at Spadina and Queen at 1 am”.",
    ),
    (
        r"how (?:do|can|would) i get (?:to|from)|directions|fastest way|\bfrom .+ to \w+",
        "I can't plan a whole trip yet. I can tell you what's coming at a stop, "
        "how a route is doing, and what the TTC's rules are.",
    ),
]
LOST = (
    "I couldn't tell which stop or route you mean. Try two streets, "
    "such as “next 510 at Spadina and Queen”."
)

SHAPE = {
    "type": "object",
    "properties": {
        "kind": {"type": "string", "enum": ["arrivals", "status", "others", "rules", "none"]},
        "routes": {"type": "array", "items": {"type": "string"}},
        "place": {"type": "string"},
    },
    "required": ["kind", "routes", "place"],
    "additionalProperties": False,
}
PLAN = """You sort questions about public transit in Toronto. Reply with JSON only.
kind: "arrivals" for when something comes to a stop, "status" for delays or detours on a route,
"others" for other routes near a stop, "rules" for fares, bikes, pets, passes and other policies,
"none" for anything else.
routes: route numbers that were said, such as ["501"]. Never guess one.
place: the corner or station in as few words as possible, such as "queen and spadina", or ""."""
WRITE = """You answer questions about riding the TTC in Toronto, using only the facts below.
Write one to three short, plain sentences. Copy numbers and prices exactly.
If the facts don't answer the question, say only: I couldn't find that on the TTC's pages."""


@dataclass(frozen=True)
class Plan:
    kind: str
    routes: tuple[str, ...] = ()
    place: str = ""
    when: float | None = None
    vehicle: str = ""  # "subway" or "streetcar", when only those are wanted


@dataclass
class Answer:
    text: str
    title: str = ""
    rows: list[dict] = field(default_factory=list)  # the same arrivals as in `text`, for the board
    notes: list[str] = field(default_factory=list)
    by: str = "server"  # who wrote it: "server", "model" or "page"
    kind: str = ""
    links: list[dict] = field(default_factory=list)
    stops: list[str] = field(default_factory=list)
    vehicles: list[str] = field(default_factory=list)
    routes: list[str] = field(default_factory=list)
    place: str = ""
    thrown_away: bool = False  # the model made a number up, so its answer wasn't used
    saved: bool = False  # an earlier answer to the same question
    ms: int = 0


def at_time(text: str, now: float) -> float | None:
    """The moment in "at 5 pm" or "tomorrow at 7:30 am", if there is one."""
    m = re.search(r"\b(\d{1,2})(?::(\d\d))?\s*(am|pm|a\.m|p\.m)", text.lower())
    if not m or not 1 <= int(m[1]) <= 12 or int(m[2] or 0) > 59:
        return None
    then = datetime.fromtimestamp(now, TORONTO).replace(
        hour=int(m[1]) % 12 + (12 if m[3][0] == "p" else 0),
        minute=int(m[2] or 0),
        second=0,
        microsecond=0,
    )
    if "tomorrow" in text.lower() or then.timestamp() < now - 60:
        then += timedelta(days=1)
    return then.timestamp()


def place_in(text: str) -> str:
    """The part of a question that says where."""
    text = re.sub(r"\b\d{1,2}(?::\d\d)?\s*(?:am|pm|a\.m\.?|p\.m\.?)", " ", text.lower())
    text = re.sub(
        r"\b(?:tomorrow|today|tonight|right now|now|please|going \w+|\w+bound)\b", " ", text
    )
    text = re.sub(r"[\s?.!,]+(?:at|by|around)?[\s?.!,]*$", "", text).strip()
    found = re.findall(r"\b(?:at|near|from|to|by|around|leaving|outside)\s+(.+?)(?=[?,.]|$)", text)
    # "how long until the bus at King and Bathurst": the last one is the place.
    return re.split(r"\b(?:at|near|from|by|around)\s+", found[-1])[-1].strip() if found else ""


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


def sign(text: str) -> tuple[str, str]:
    """ "West - 501 Queen towards Humber" as ("west", "Humber")."""
    side, _, rest = text.partition(" - ")
    _, found, end = re.sub(r"\s+", " ", rest or text).partition(" towards ")
    if not found:
        _, found, end = (rest or text).partition(" Towards ")
    return (side.lower() if side.lower() in ("north", "south", "east", "west") else ""), end


class Assistant:
    def __init__(
        self, city: City, places: Places, rules: Rules, model: Model | None = None
    ) -> None:
        self.city, self.places, self.rules, self.model = city, places, rules, model
        self._saved: OrderedDict[str, Answer] = OrderedDict()
        self.counts: dict[str, int] = defaultdict(int)

    # Step 1: what is being asked?

    def quick_plan(self, text: str, now: float, before: Plan | None = None) -> Plan | None:
        low = text.lower()
        routes = tuple(self.places.routes_in(text))
        place, when = place_in(text), at_time(text, now)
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
        if routes and not place:
            return Plan("status", routes)
        return None

    async def plan(self, text: str, now: float, before: Plan | None) -> tuple[Plan | None, bool]:
        if quick := self.quick_plan(text, now, before):
            return replace(quick, vehicle=self.places.kind_in(text)), False
        if not self.model:
            return None, False
        try:
            said = json.loads(await self.model.say(PLAN, text, SHAPE, 90))
            kind, place = said["kind"], str(said["place"])
            # The model may only pass on a route that was really said.
            routes = tuple(r for r in self.places.routes_in(text) if r in map(str, said["routes"]))
        except (ModelError, ValueError, KeyError, TypeError):
            return None, True
        if kind == "none" or (kind in ("arrivals", "others") and not self.places.find(place)):
            return None, True
        if kind == "status" and not routes:
            return None, True
        return Plan(kind, routes, place, at_time(text, now), self.places.kind_in(text)), True

    # Steps 2 and 3: look it up, and say it.

    async def answer(
        self, text: str, now: float | None = None, before: Plan | None = None
    ) -> Answer:
        now = time.time() if now is None else now
        started = time.perf_counter()
        text = " ".join(text.split())[:300]
        for pattern, reply in CANNOT:
            if re.search(pattern, text.lower()):
                found = Answer(reply, kind="none")
                break
        else:
            plan, asked = await self.plan(text, now, before)
            if not plan:
                found = Answer(LOST, kind="none")
            elif plan.kind == "rules":
                found = await self.about_rules(text)
            elif plan.kind == "lifts":
                found = self.about_lifts(plan)
            elif plan.kind == "status":
                found = self.about_routes(plan, now)
            else:
                found = self.about_stop(plan, now)
            if asked:
                self.counts["sorted by the model"] += 1
        found.ms = round((time.perf_counter() - started) * 1000)
        self.counts[f"{found.kind}, written by the {found.by}"] += 1
        self.counts["thrown away"] += found.thrown_away
        self.counts["saved"] += found.saved
        return found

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
        return " ".join(w if w in small else w.capitalize() for w in place.split())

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
        # Rules change slowly, so an earlier answer is still right. Arrival times never come here.
        key = " ".join(sorted(set(words(text))))
        if key in self._saved:
            self._saved.move_to_end(key)
            old = self._saved[key]
            return Answer(old.text, by=old.by, kind="rules", links=old.links, saved=True)
        found = self.rules.search(text, 4)
        if not found:
            return Answer("I couldn't find that on the TTC's pages.", kind="rules")
        links = list({p.link: {"title": p.title, "link": p.link} for p in found}.values())
        thrown_away = False
        if self.model:
            facts = "\n\n".join(f"{p.title}\n{p.text[:1100]}" for p in found)
            try:
                said = await self.model.say(WRITE, f"Facts:\n{facts}\n\nQuestion: {text}")
            except ModelError:
                said = ""
            # The question's own numbers are fine to repeat.
            thrown_away = bool(said and made_up(said, f"{facts}\n{text}"))
            if said and not thrown_away:
                answer = Answer(said, by="model", kind="rules", links=links)
                self._saved[key] = answer
                if len(self._saved) > 500:
                    self._saved.popitem(last=False)
                return answer
        # Without a model, point at the page and show the part of it that matches best.
        short = self._best_lines(found[0].text, text)
        return Answer(
            f"From the TTC's page “{found[0].title}”:\n{short}",
            by="page",
            kind="rules",
            links=links[:1],
            thrown_away=thrown_away,
        )

    @staticmethod
    def _best_lines(text: str, question: str) -> str:
        asked = {ASKED.get(w, w) for w in terms(question)}
        lines = text.split("\n")
        table = [line for line in lines if " | " in line]
        if "$" in asked and any("$" in row for row in table):
            return "\n".join(table[:5])
        scores = [len(asked & set(terms(line))) for line in lines]
        best = max(range(len(lines)), key=lambda i: scores[i])
        return "\n".join(lines[best : best + 2])[:420]
