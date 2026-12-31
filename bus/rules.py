"""The TTC's own pages about fares, bikes, transfers and so on, split up so they can be searched."""

import json
import math
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from html.parser import HTMLParser
from pathlib import Path

SITE = "https://www.ttc.ca"
# A short list, read slowly: their site refuses visitors that ask for too much.
PAGES = [
    "/Fares-and-passes",
    "/riding-the-ttc/Bike-and-ride",
    "/riding-the-ttc/Bike-and-ride/Taking-your-bike-on-TTC-Vehicles",
    "/riding-the-ttc/Service-to-the-airport",
    "/riding-the-ttc/Students",
    "/riding-the-ttc/Washrooms-at-TTC-subway-stations",
    "/riding-the-ttc/parking",
    "/riding-the-ttc/know-your-ttc",
    "/riding-the-ttc/Service-Information-FAQs",
    "/riding-the-ttc/Priority-Seating-on-TTC-vehicles",
    "/customer-service/lost-articles",
    "/by-law-no-1",
]

# What people say, and what the pages say.
ALSO = {
    "bicycle": "bike", "bicycles": "bike", "cycling": "bike", "bikes": "bike", "fares": "fare",
    "scooter": "scooters", "transfers": "transfer", "seniors": "senior", "students": "student",
    "kid": "children", "kids": "children", "child": "children", "cards": "card",
    "refunds": "refund", "bathroom": "washrooms", "bathrooms": "washrooms", "toilet": "washrooms",
    "washroom": "washrooms", "grandpa": "senior", "grandma": "senior", "grandparents": "senior",
    "elderly": "senior", "animals": "animal", "teen": "youth", "teens": "youth",
    "teenager": "youth", "beer": "alcohol", "wine": "alcohol", "fined": "fine",
}  # fmt: skip
# Only for questions. "How much" wants a passage with a price in it.
ASKED = {"much": "$", "cost": "$", "costs": "$", "price": "$", "pay": "fare", "ticket": "fare"}
# Things people ask about that need a passage about exactly that, or an honest "I don't know".
TOPICS = {
    "dog": "animal", "dogs": "animal", "pet": "animal", "pets": "animal", "cat": "animal",
    "puppy": "animal", "kitten": "animal",
    "stroller": "strollers", "smoking": "smoke", "vape": "smoke", "alcohol": "alcohol",
    "wifi": "wifi", "luggage": "luggage", "suitcase": "luggage", "eat": "food", "food": "food",
}  # fmt: skip
COMMON = set(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "can",
        "could",
        "do",
        "does",
        "for",
        "from",
        "have",
        "how",
        "i",
        "if",
        "in",
        "is",
        "it",
        "its",
        "me",
        "my",
        "of",
        "on",
        "or",
        "our",
        "should",
        "so",
        "take",
        "that",
        "the",
        "their",
        "there",
        "this",
        "to",
        "ttc",
        "was",
        "we",
        "what",
        "when",
        "where",
        "which",
        "who",
        "will",
        "with",
        "you",
        "your",
        "bring",
        "get",
        "use",
        "many",
        "long",
        "allowed",
        "need",
        "until",
        "still",
        "know",
    ]
)
# Pages for one group of people. Their versions of the rules may not fit everyone.
GROUPS = {"students": "student"}


@dataclass(frozen=True)
class Passage:
    title: str
    link: str
    text: str


class _Reader(HTMLParser):
    """Keeps the words of a page, one line for each heading, paragraph or table row."""

    def __init__(self) -> None:
        super().__init__()
        self.lines: list[tuple[str, str]] = []
        self.kind, self.words, self.skip, self.row = "p", [], 0, False

    def _end_line(self) -> None:
        text = " ".join(" ".join(self.words).split())
        if text:
            self.lines.append((self.kind, text))
        self.words, self.kind = [], "p"

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "nav", "header", "footer", "svg", "form"):
            self.skip += 1
        elif tag == "tr":
            self._end_line()
            self.row = True
        elif tag in ("td", "th") and self.words:
            self.words.append("|")
        elif re.fullmatch(r"h[1-6]|p|li|div", tag) and not self.row:
            self._end_line()
            self.kind = tag if tag[0] == "h" else "p"

    def handle_endtag(self, tag):
        if tag in ("script", "style", "nav", "header", "footer", "svg", "form"):
            self.skip = max(0, self.skip - 1)
        elif tag == "tr":
            self.row = False
            self._end_line()
        elif re.fullmatch(r"h[1-6]|p|li", tag) and not self.row:
            self._end_line()

    def handle_data(self, data):
        if not self.skip:
            self.words.append(data)


def split(html: str, link: str) -> list[Passage]:
    """One passage for each heading, and more if a part is long."""
    reader = _Reader()
    reader.feed(html)
    reader._end_line()
    page, title, lines, found = "", "", [], []

    def keep() -> None:
        text = "\n".join(lines)
        if len(text) > 40:
            name = title if title == page or not page else f"{page}: {title}"
            found.append(Passage(name, link, text))
        lines.clear()

    for kind, text in reader.lines:
        if text.startswith("Cookies help us"):
            break
        if kind == "h1":
            keep()
            page = title = text
        elif kind[0] == "h":
            keep()
            title = text
        elif page:
            if sum(map(len, lines)) > 900:
                keep()
            lines.append(text)
    keep()
    return found


def pieces(text: str) -> list[str]:
    """A passage in the smallest parts that still make sense by themselves.

    A table stays whole, and "only allowed at these times:" keeps the times that follow it.
    """
    found: list[str] = []
    kind = ""
    for line in text.split("\n"):
        table = " | " in line
        if re.match(r"\d+\.\d+ ", line):
            kind = ""  # "3.3 No person shall" starts the next rule
        if found and ((table and kind == "table") or (not table and kind == "list")):
            found[-1] += "\n" + line
        else:
            found.append(line)
            kind = "table" if table else ""
        if line.endswith(":"):
            kind = "list"
        elif kind == "list" and found[-1].count("\n") >= 6:
            kind = ""
    return found


def plain(piece: str) -> str:
    """A table as sentences, because small models lose track of which column is which."""
    # An empty box keeps its place, or every price after it would move one column over.
    rows = [[c.strip() for c in r.strip().strip("|").split("|")] for r in piece.split("\n")]
    rows = [row for row in rows if any(row)]
    if " | " not in piece or len(rows) < 2:
        return piece
    head, *rest = rows
    return "\n".join(
        f"{row[0]}: " + ", ".join(f"{h} {c}" for h, c in zip(head[1:], row[1:], strict=False) if c)
        for row in rest
    )


def defined(shown: str, passages: Iterable[Passage]) -> str:
    """The line that explains a term in a rule, such as what counts as "peak hours"."""
    for p in passages:
        for line in p.text.split("\n"):
            m = re.match(r"(?:\w\))?\s*([a-z ]{4,30}) means ", line)
            if m and m[1] in shown and line not in shown:
                return line
    return ""


def _age(m: re.Match) -> str:
    years = int(m[1])
    return (
        "children" if years <= 12 else "youth" if years <= 19 else "senior" if years >= 65 else ""
    )


def terms(text: str) -> list[str]:
    text = re.sub(r"\b(\d{1,3})[ -]years?[ -]olds?\b", _age, text.lower())
    text = re.sub(r"\bwhat(?:'?s| is| are) (?:the|a) (.{0,20}\bfares?\b)", r"how much \1", text)
    text = re.sub(r"^((?:\w+ ){0,2}fares? (?:in|with|by|for|on)\b)", r"how much \1", text)
    found = re.findall(
        r"\$|[a-z0-9]+",
        re.sub(
            r"\b([ap])\.m\.?",
            r"\1m",
            text.lower().replace("wi-fi", "wifi").replace("skate-b", "skateb"),
        ),
    )
    return [ALSO.get(w, w) for w in found if w not in COMMON]


class Rules:
    def __init__(self, passages: Iterable[Passage]) -> None:
        self.passages = list(passages)
        # The title counts double: it says what the whole passage is about.
        self._counts = [Counter(terms(p.title) * 2 + terms(p.text)) for p in self.passages]
        self._sizes = [sum(c.values()) for c in self._counts]
        self._usual = sum(self._sizes) / len(self._sizes) if self._sizes else 1
        self._in = Counter(w for c in self._counts for w in c)

    @classmethod
    def open(cls, path: Path) -> "Rules":
        if not path.exists():
            return cls([])
        return cls(Passage(**p) for p in json.loads(path.read_text("utf-8")))

    def save(self, path: Path) -> None:
        path.write_text(json.dumps([asdict(p) for p in self.passages], ensure_ascii=False), "utf-8")

    def search(self, question: str, limit: int = 3) -> list[Passage]:
        """The passages that share the most telling words with the question (the BM25 formula)."""
        asked = {ASKED.get(w, w) for w in terms(question)}
        topics = {TOPICS[w] for w in asked if w in TOPICS}
        if any(t not in self._in for t in topics):
            return []
        asked |= topics
        scores = []
        for i, counts in enumerate(self._counts):
            score, matched = 0.0, 0
            for w in asked & counts.keys():
                rare = math.log(1 + (len(self.passages) - self._in[w] + 0.5) / (self._in[w] + 0.5))
                size = 0.25 + 0.75 * self._sizes[i] / self._usual
                score += rare * counts[w] * 2.5 / (counts[w] + 1.5 * size)
                matched += 1
            group = self.passages[i].title.lower().split(":")[0]
            if group in GROUPS and GROUPS[group] not in asked:
                score *= 0.8
            if matched:
                scores.append((score, -i))
        return [self.passages[-i] for _, i in sorted(scores, reverse=True)[:limit]]
