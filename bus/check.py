"""Checking an answer before anybody sees it.

Every number in an answer has to come from the facts it was written from: times, minutes, prices
and route numbers. It can't prove that a sentence is true, but it does catch the mistake that
would leave somebody standing at a stop: a time that was made up.
"""

import re

WORDS = {
    w: str(n)
    for n, w in enumerate(
        [
            "two",
            "three",
            "four",
            "five",
            "six",
            "seven",
            "eight",
            "nine",
            "ten",
            "eleven",
            "twelve",
            "thirteen",
            "fourteen",
            "fifteen",
            "sixteen",
            "seventeen",
            "eighteen",
            "nineteen",
            "twenty",
        ],
        2,
    )
} | {"thirty": "30", "forty": "40", "fifty": "50", "sixty": "60"}


def numbers(text: str) -> set[str]:
    plain = re.sub(r"[a-z]+", lambda m: WORDS.get(m[0], m[0]), text.lower().replace(",", ""))
    found = set()
    for m in re.finditer(r"\d+(?::\d\d|\.\d+)?(?:\s*(?:a\.?m\b|p\.?m\b))?", plain):
        said = re.sub(r"[\s.](?=[ap]\.?m)|\.(?=m)", "", m[0])
        found.add(said)
    return found


def made_up(answer: str, facts: str) -> set[str]:
    """The numbers in an answer that the facts don't contain."""
    known = numbers(facts)
    # "4:05 pm" in the facts allows "4:05" in the answer, but not the other way round.
    known |= {n[:-2] for n in known if n.endswith(("am", "pm"))}
    return {n for n in numbers(answer) if n not in known and n.removesuffix(".00") not in known}
