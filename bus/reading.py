"""Reading what somebody typed, and the names the TTC uses. Plain rules, no model."""

import re
from datetime import datetime, timedelta

from .clock import TORONTO

STATUS = (
    r"delay|late\b|on time|detour|running|problem|issue|status|closed|disrupt|alert|how is|how's"
)
WHEN = r"next|when|arriv|how long|how soon|coming|minutes|\bdue\b|\bwait\b|where"
OTHERS = (
    r"instead|alternative|another way|besides|other than|apart from|other (?:bus|route|option)|"
    r"else can|what else|nearby\b|near (?:here|there|me)\b|what's near"
)
RULES = (
    r"fare|cost|price|\bpay|how much(?! longer)|presto|transfer\b|bike|bicycle|scooter|\bpets?\b|"
    r"dog|stroller|refund|monthly|pass\b|senior|student|child|kids?\b|wheelchair|elevator|lost\b|"
    r"left my|forgot my|washroom|bathroom|toilet|parking|smok|alcohol|\bfood|\beat(?:ing)?\b|"
    r"luggage|allowed|\brules?\b|credit card|debit|cash|wi-?fi"
)
TRIP = (
    r"how (?:do|can|would|should) (?:i|we|you) (?:get|go)\b|directions|(?:way|route) to\b|"
    r"(?:fastest|quickest|best) way|commute|need to (?:be|get)|"
    r"\b(?:get|get me|go|going|take me|travel|trip) (?:to|from)\b|"
    r"how long .*(?:from|to) "
)
ENDS = (
    r"\b(?P<first>first|earliest)\b(?! time| come)|"
    r"\b(?P<last>last|final|latest)\b(?! night| week| month| time| stop\b)|"
    r"\b(?P<start>start|begin|open)s?\b|"
    r"\b(?P<stop>(?:stop|end|finish|close)s? running|closes?\b(?! to| by)|still run\w*|"
    r"run\w* (?:until|after midnight|all night|overnight))"
)
TIME = r"\d{1,2}(?::\d\d)?\s*(?:am\b|pm\b|a\.m\.?|p\.m\.?)"
DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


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


def from_to(text: str) -> tuple[str, str]:
    """The two ends of a trip, as they were typed. Either can be missing."""
    text = re.sub(
        rf"\b(?:(?:leaving|departing|arriving|there)\s+)?(?:at|by|before|around|after)?\s*{TIME}",
        " ",
        text.lower(),
    )
    text = re.sub(
        r"\b(?:tomorrow|today|tonight|right now|now|please|arriving|leaving|departing|if i leave|"
        r"and (?:arrive|be there)|by (?:bus|ttc|transit|subway|train|streetcar)|"
        r"on (?:the )?(?:ttc|transit))\b",
        " ",
        text,
    )
    text = " ".join(re.sub(r"-+>|→", " to ", text).split()).strip(" ?.!,")
    for pattern in (
        # "I live near A and work at B", "I'm at A and need to be at B"
        r"\b(?:live|am|i'?m|im|work) (?:at|near|in|by) (?P<a>.+?),? (?:and|but) "
        r"(?=(?:i )?(?:need|want|have|work|live|must|'ve)).*?\b"
        r"(?:be|get|work|go|school|live|is) (?:at|to|near|in) (?P<b>.+?)(?=[?,.]|$)",
        r"\bfrom (?P<a>.+?) to (?P<b>.+?)(?=[?,.]|$)",
        r"\bto (?P<b>.+?) from (?P<a>.+?)(?=[?,.]|$)",
        r"\b(?:get|go|going|way|route|directions|me|travel|trip) to (?P<b>.+?)(?P<a>)(?=[?,.]|$)",
        r"^(?P<a>.+?) to (?P<b>.+?)(?=[?,.]|$)",
    ):
        if m := re.search(pattern, text):
            return m["a"], m["b"]
    return "", ""


def day_in(text: str, now: float) -> float | None:
    """Noon on the day somebody names, if they name one."""
    today = datetime.fromtimestamp(now, TORONTO).replace(hour=12, minute=0, second=0, microsecond=0)
    if "tomorrow" in text.lower():
        return (today + timedelta(days=1)).timestamp()
    for i, name in enumerate(DAYS):
        if re.search(rf"\b{name}s?\b", text.lower()):
            return (today + timedelta(days=(i - today.weekday()) % 7)).timestamp()
    return None


def tidy(stop: str) -> str:
    """A stop's name without the parts that only matter to the TTC."""
    name = re.sub(r"\s+", " ", stop)
    name = re.sub(r" (?:North|South|East|West) Side$", "", name)
    name = re.sub(r"(Station) - (?:\w+bound|Subway) Platform.*", r"\1", name)
    name = re.sub(r"(Station) at Bus Bay", r"\1, bay", name)
    return re.sub(r"(Station) Streetcar Platform", r"\1, streetcar platform", name)


def sign(text: str) -> tuple[str, str]:
    """ "West - 501 Queen towards Humber" as ("west", "Humber")."""
    side, _, rest = text.partition(" - ")
    _, found, end = re.sub(r"\s+", " ", rest or text).partition(" towards ")
    if not found:
        _, found, end = (rest or text).partition(" Towards ")
    return (side.lower() if side.lower() in ("north", "south", "east", "west") else ""), end
