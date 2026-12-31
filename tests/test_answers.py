"""Questions in, answers out. The language model here is a stand-in that says what it's told to."""

import asyncio
import json

import pytest

from bus.assistant import Assistant, Plan, at_time, place_in, short, sign
from bus.check import made_up
from bus.clock import clock
from bus.feed import Alert, Prediction, Snapshot, Vehicle
from bus.model import ModelError
from bus.rules import Passage, Rules, split

from .conftest import NOON

RULES = Rules(
    [
        Passage(
            "Fares: Pay as you go",
            "https://ttc/fares",
            "| Pay with | Adult\n| Cash | $3.35\n| Card | $3.30",
        ),
        Passage(
            "Bikes", "https://ttc/bikes", "Bikes are allowed from 10 a.m. to 3 p.m. on weekdays."
        ),
        Passage(
            "Transfers", "https://ttc/transfer", "A transfer lasts two hours if you tap a card."
        ),
    ]
)


class Pretend:
    """A model that gives these replies in order, and remembers what it was asked."""

    def __init__(self, *replies):
        self.replies, self.asked = list(replies), []

    async def say(self, system, user, shape=None, limit=0):
        self.asked.append(user)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return json.dumps(reply) if isinstance(reply, dict) else reply


@pytest.fixture
def ask(city, places):
    def _ask(text, *replies, now=NOON, before=None, model=None):
        model = model or (Pretend(*replies) if replies else None)
        helper = Assistant(city, places, RULES, model)
        return asyncio.run(helper.answer(text, now, before))

    return _ask


def test_when_is_the_next_one(ask):
    found = ask("When is the next 501 at Queen and Spadina?")
    assert found.text == (
        "At Queen and Spadina:\n"
        "**501** east to Neville Park: in 10 min (12:10 pm), scheduled, not tracked. Then 12:30 pm.\n"
        "The TTC's live times aren't available right now, so these are scheduled."
    )
    assert found.rows[0]["route"] == "501" and found.rows[0]["at"] == NOON + 600
    assert found.by == "server"


def test_live_times_lateness_and_the_vehicle_to_show(ask, city):
    late = Prediction("q1", "501", "4400", {2: NOON + 840})
    city.update(Snapshot(NOON, [Vehicle("4400", 43.6, -79.4, 0, NOON, "q1", "501", 2)], [late]))
    city.alerts = [Alert("501 Queen: Detour via King", frozenset({"501"}))]
    found = ask("next 501 at queen & spadina")
    assert "in 14 min (12:14 pm), live and 4 min late" in found.text
    assert "Note: 501 Queen: Detour via King" in found.text
    assert found.vehicles == ["4400"]


@pytest.mark.parametrize(
    ("text", "plan"),
    [
        ("queen and spadina", Plan("arrivals", (), "queen and spadina")),
        ("510 spadina and queen", Plan("arrivals", ("510",), "spadina and queen")),
        ("how long until the streetcar at dundas west station?", Plan("arrivals", (), "dundas west station")),
        ("is the 501 late", Plan("status", ("501",))),
        ("what else is near queen and spadina", Plan("others", (), "queen and spadina")),
        ("how much is a fare", Plan("rules")),
        ("can I bring a bike at 5 pm", Plan("rules")),
        ("is the queen streetcar on detour", Plan("status", ("501",))),
        ("dundas west station at 8:30 pm", Plan("arrivals", (), "dundas west station", NOON + 30600)),
        ("is the elevator working at dundas west station?", Plan("lifts", (), "dundas west station")),
        ("will mine ever come", None),
    ],
)  # fmt: skip
def test_plain_questions_need_no_model(city, places, text, plan):
    assert Assistant(city, places, RULES).quick_plan(text, NOON) == plan


def test_a_follow_up_keeps_the_place(ask):
    before = Plan("arrivals", ("501",), "queen and spadina")
    found = ask("and the 510?", before=before)
    assert "**510** south" in found.text
    assert found.place == "queen and spadina"


def test_asking_about_later(ask):
    found = ask("501 at queen and spadina at 12:20 pm")
    assert found.text.startswith("At Queen and Spadina, from 12:20 pm:\n**501** east to Neville")
    assert "12:30 pm" in found.text and "tracked" not in found.text


def test_a_route_that_does_not_stop_there(ask):
    assert ask("next 1 at queen and spadina").text == (
        "The 1 doesn't stop at Queen and Spadina. These do: 501 and 510."
    )


def test_it_says_when_it_does_not_know(ask):
    assert "couldn't tell which stop" in ask("will mine ever come").text
    assert "can't plan a whole trip" in ask("how do I get to the zoo").text
    assert "can't plan a whole trip" in ask("what bus goes from finch to union").text
    assert "last trip of the day" in ask("when is the last 501").text
    assert ask("are dogs allowed").text == "I couldn't find that on the TTC's pages."


def test_broken_elevators(ask, city):
    assert "no elevator or escalator alerts" in ask("elevator at dundas west station").text
    city.alerts = [
        Alert("Dundas West: Elevator out of service."),
        Alert("Dundas: Elevator out of service at the other one."),
    ]
    found = ask("elevator at dundas west station")
    assert found.text == "Dundas West: Elevator out of service."


def test_long_alerts_are_cut_at_a_sentence():
    text = "The 504 goes another way because of work on King Street West until spring. " * 9
    cut = short(text)
    assert text.startswith(cut) and cut.endswith("until spring.") and 100 < len(cut) <= 230
    assert short("Detour via King.") == "Detour via King."


def test_the_model_helps_with_an_unclear_question(ask):
    plan = {"kind": "arrivals", "routes": [], "place": "queen and spadina"}
    found = ask("I'm by the corner where Spadina crosses Queen, will mine ever come", plan)
    assert found.text.startswith("At Queen and Spadina:")
    assert found.by == "server"  # it found the place, but the times aren't its own


def test_a_route_the_model_guessed_is_ignored(ask):
    plan = {"kind": "status", "routes": ["501"], "place": ""}
    assert "couldn't tell" in ask("will mine ever come", plan).text


@pytest.mark.parametrize("bad", ["not json", ModelError("down"), {"kind": "arrivals"}, "[]"])
def test_a_broken_model_never_breaks_the_answer(ask, bad):
    assert "couldn't tell" in ask("will mine ever come", bad).text


def test_the_model_writes_about_rules_from_the_page(ask):
    found = ask("how much is a fare", "Cash costs $3.35, or $3.30 with a card.")
    assert (found.by, found.thrown_away) == ("model", False)
    assert found.links[0]["link"] == "https://ttc/fares"


def test_a_made_up_price_is_thrown_away(ask):
    found = ask("how much is a fare", "An adult fare is $3.25.")
    assert (found.by, found.thrown_away) == ("page", True)
    assert "$3.25" not in found.text and "$3.35" in found.text


def test_only_checked_rules_answers_are_saved(city, places):
    model = Pretend("An adult fare is $9.", "Cash costs $3.35.", "never used")
    helper = Assistant(city, places, RULES, model)

    def go(text):
        return asyncio.run(helper.answer(text, NOON))

    assert go("how much is a fare").thrown_away
    assert not go("how much is a fare").saved
    assert go("How much is a FARE?").saved
    assert len(model.asked) == 2
    assert not go("next 501 at queen and spadina").saved
    assert not go("next 501 at queen and spadina").saved


@pytest.mark.parametrize(
    ("answer", "facts", "wrong"),
    [
        ("It comes at 4:05 pm.", "at 4:05 pm", set()),
        ("It comes at 4:05.", "at 4:05 pm", set()),
        ("It comes at 4:05 am.", "at 4:05 pm", {"4:05am"}),
        ("In five minutes.", "in 5 min", set()),
        ("In six minutes.", "in 5 min", {"6"}),
        ("From 10 a.m.", "from 10 am", set()),
        ("It's $3.", "It's $3.35", {"3"}),
        ("Children ride free.", "Children ride free.", set()),
    ],
)
def test_checking_numbers(answer, facts, wrong):
    assert made_up(answer, facts) == wrong


def test_times_places_and_signs():
    assert clock(at_time("at 5 pm", NOON)) == "5:00 pm"
    assert at_time("at 9 am", NOON) > NOON  # it's past nine, so tomorrow
    assert at_time("in 5 min", NOON) is None
    assert place_in("When's the 501 at Queen and Spadina at 5 pm?") == "queen and spadina"
    assert place_in("how long until the bus from Union Station") == "union station"
    assert sign("West - 501 Queen towards Humber") == ("west", "Humber")
    assert sign("Line 1 (Yonge-University) towards Finch Station") == ("", "Finch Station")


def test_reading_a_page():
    page = """<nav>Menu</nav><h1>Fares</h1><p>How much it costs to ride, and how to pay for it.</p>
    <h2>Prices</h2><table><tr><th>Cash</th><td>$3.35</td></tr><tr><th>Card</th><td>$3.30 with a
    tap of your card</td></tr></table><script>no()</script><p>Cookies help us improve</p>"""
    first, second = split(page, "link")
    assert (first.title, second.title) == ("Fares", "Fares: Prices")
    assert "Cash | $3.35" in second.text
    assert "no()" not in second.text and "Cookies" not in second.text
