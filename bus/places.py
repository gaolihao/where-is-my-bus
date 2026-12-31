"""Working out which stops and routes somebody means.

People write "queen and spadina". The schedule writes "Queen St West at Spadina Ave".
"""

import math
import re
from difflib import get_close_matches

from .schedule import Schedule, Stop

SAME = {
    "street": "st",
    "avenue": "ave",
    "av": "ave",
    "road": "rd",
    "drive": "dr",
    "boulevard": "blvd",
    "saint": "st",
    "stn": "station",
    "w": "west",
    "e": "east",
    "n": "north",
    "s": "south",
}
# Famous places that no stop is named after.
LANDMARKS = {
    "cn tower": (43.6426, -79.3871), "rogers centre": (43.6414, -79.3894),
    "scotiabank arena": (43.6435, -79.3791), "eaton centre": (43.6544, -79.3807),
    "casa loma": (43.6780, -79.4094), "royal ontario museum": (43.6677, -79.3948),
    "rom": (43.6677, -79.3948), "art gallery of ontario": (43.6536, -79.3925),
    "ago": (43.6536, -79.3925), "distillery district": (43.6503, -79.3596),
    "kensington market": (43.6547, -79.4005), "st lawrence market": (43.6487, -79.3716),
    "university of toronto": (43.6629, -79.3957), "u of t": (43.6629, -79.3957),
    "york university": (43.7741, -79.4998), "city hall": (43.6525, -79.3835),
}  # fmt: skip
NICKNAMES = {
    "the airport": "pearson airport", "airport": "pearson airport", "the zoo": "toronto zoo",
    "stc": "scarborough town centre", "yonge and bloor": "bloor station",
    "bloor yonge": "bloor station", "bloor and yonge": "bloor station",
}  # fmt: skip
# True of so many stops that they say nothing about which one is meant.
WEAK = {
    "st", "ave", "rd", "dr", "blvd", "cres", "crt", "pkwy", "at", "and", "the", "side", "stop",
    "corner", "of", "to", "in", "on", "near", "from", "please", "toronto", "intersection",
}  # fmt: skip
SIDES = {"north", "south", "east", "west"}


def words(text: str) -> list[str]:
    plain = text.lower().replace("’", "'").replace("'", "")
    return [SAME.get(w, w) for w in re.findall(r"[a-z0-9]+", plain)]


def metres(a: Stop, b: Stop) -> float:
    across = (a.lon - b.lon) * math.cos(math.radians(a.lat))
    return math.hypot(a.lat - b.lat, across) * 111_320


class Places:
    def __init__(self, schedule: Schedule) -> None:
        self.schedule = schedule
        # Only stops something calls at. The file also lists doors, stairs and lifts.
        self.stops = [s for s in schedule.stops.values() if s.id in schedule.serves]
        self._words = {s.id: set(words(s.name)) for s in self.stops}
        counts: dict[str, int] = {}
        for found in self._words.values():
            for w in found:
                counts[w] = counts.get(w, 0) + 1
        self._counts = counts
        self._known = [w for w in counts if len(w) > 3]

    def _meant(self, text: str) -> list[str]:
        """The words that say where, with small spelling mistakes put right."""
        meant = []
        for w in words(text):
            if w in WEAK:
                continue
            if w not in self._counts and len(w) > 3:
                near = get_close_matches(w, self._known, 1, 0.8)
                w = near[0] if near else w
            meant.append(w)
        return meant

    def find(self, text: str, routes: set[str] | None = None) -> list[Stop]:
        """The stops at the place somebody describes, or nothing if it isn't clear."""
        text = text.strip()
        if text in self.schedule.serves:  # the number on the pole
            return [self.schedule.stops[text]]
        # "Dundas West station" is a name of its own, not any stop on the west part of Dundas.
        # Someone who only says "Finch" also means the station.
        said = " ".join(w for w in words(text) if w not in WEAK - {"st"} and w != "station")
        named = [
            s
            for s in self.stops
            if said
            and f" {' '.join(words(s.name))} ".find(f" {said} station ") >= 0
            and (not routes or self.schedule.serves[s.id] & routes)
        ]
        if named:
            starts = [s for s in named if " ".join(words(s.name)).startswith(f"{said} station")]
            if whole := self._together(starts or named):
                return whole
        meant = self._meant(text)
        must = [w for w in meant if w not in SIDES]
        if not must or any(w not in self._counts for w in must):
            return []
        found = [
            s
            for s in self.stops
            if all(w in self._words[s.id] for w in must)
            and (not routes or self.schedule.serves[s.id] & routes)
        ]
        # "Queen St East" and "Queen St West" are far apart, but "going west" isn't in stop names,
        # so a side only narrows the search if it leaves something.
        sided = [s for s in found if all(w in self._words[s.id] for w in meant)]
        found = sided or found
        if not found:
            return []
        # The first street in a stop's name is the one the bus is on. Prefer the exact corner to
        # a longer name that happens to contain the same words.
        shortest = min(len(self._words[s.id] - WEAK - SIDES) for s in found)
        return self._together(
            [s for s in found if len(self._words[s.id] - WEAK - SIDES) <= shortest + 1]
        )

    @staticmethod
    def _together(found: list[Stop], reach: float = 260) -> list[Stop]:
        """Stops within a short walk of each other. If the matches are spread out, it isn't one
        place, and guessing would send somebody to the wrong part of the city."""
        groups = []
        for s in found:
            groups.append([o for o in found if metres(s, o) <= reach])
        best = max(groups, key=len)
        return best if len(best) * 2 > len(found) else []

    def nearby(self, stop: Stop, reach: float = 450) -> list[Stop]:
        close = [(metres(stop, s), s) for s in self.stops]
        return [s for d, s in sorted(close, key=lambda c: c[0]) if d <= reach]

    def kind_in(self, text: str) -> str:
        """ "Next train" means the subway, and "next streetcar" isn't a bus."""
        said = set(words(text))
        for kind, names in (
            ("subway", {"train", "trains", "subway"}),
            ("streetcar", {"streetcar"}),
        ):
            if said & names:
                return kind
        return ""

    def routes_in(self, text: str) -> list[str]:
        """The routes named in a question: "501", "the 29", "Line 1" or "Spadina streetcar"."""
        routes = self.schedule.routes
        found = []
        # A time, a price or an amount isn't a route: "5 pm", "$3", "10 minutes".
        for m in re.finditer(r"(?<![\d:$.])(\d{1,3})([a-z])?\b(?![:.]\d)", text.lower()):
            after = text[m.end() :].lower()
            if re.match(r"\s*(am|pm|a\.m|p\.m|min|hour|hr|sec|o'?clock|dollar|cent|%|year)", after):
                continue
            if m[1] in routes and m[1] not in found:
                found.append(m[1])
        if not found:
            for kind in ("streetcar", "subway", "bus"):
                m = re.search(rf"([a-z .]+?)\s+{kind}", text.lower())
                if not m:
                    continue
                said = words(m[1])
                named = [
                    r
                    for r in routes.values()
                    if r.kind == kind
                    and (name := words(r.name))
                    and said[-len(name) :] == name
                    # Night buses share names with day routes, and people mean the day one.
                    and not 300 <= int(r.id) <= 399
                ]
                if named:
                    # The most exact name, then the ordinary route over its express version.
                    best = max(named, key=lambda r: (len(words(r.name)), -int(r.id)))
                    found.append(best.id)
                    break
        return found
