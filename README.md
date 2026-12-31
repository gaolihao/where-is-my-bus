# Where is my bus?

Ask about any bus, streetcar or subway in Toronto in plain words, and see it on a live map.

- "When is the next streetcar at Queen and Spadina?"
- "Is the 29 delayed?"
- "How much is a fare for seniors?"

It uses the TTC's own live data. This isn't an official TTC project.

## How it fits together

```mermaid
flowchart LR
    A[TTC live feeds<br>every 15 seconds] --> C[The city right now]
    B[TTC schedule<br>6.4 million stops] --> C
    P[TTC pages about<br>fares and rules] --> S[Search]
    Q[Question] --> R{Is it plain?}
    R -- yes --> L[Look it up]
    R -- no --> M[Language model<br>works out what's meant] --> L
    C --> L
    S --> L
    L -- live times --> W[The server writes the answer]
    L -- rules --> N[The model writes the answer] --> K{Are all its numbers<br>on the TTC's page?}
    K -- yes --> O[Answer and map]
    K -- no --> T[Show the page's own words] --> O
    W --> O
    C --> H[Compare predictions<br>with real arrivals]
```

## What makes it hard

**The live feed numbers its stops differently from the schedule.** Matching the numbers directly
looks like it works, but in one check it named the wrong corner for 3,524 of 6,116 predictions.
This project matches the trip and its place in line instead, which agreed with the TTC's own stop
codes for 6,111 of them.

**A made-up time leaves somebody standing in the cold.** So the language model never writes live
times. It only works out unclear questions, and answers questions about rules from the TTC's pages.
If its answer has a number that isn't on the page, the answer is thrown away.

**Live data goes wrong.** The feeds have kept a train from a month ago, and buses can report they're
in the ocean. Old news is never called live, and the answer says so when it falls back to the
schedule.

## Is it accurate?

While it runs, the server writes down each prediction and when the vehicle really came.
`python -m bus.measure` shows the result.

## Try it

You need Python 3.12 or newer.

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python -m bus.update
.venv\Scripts\python -m bus.app
```

Then open http://localhost:8300. The update downloads about 120 MB and builds a 500 MB file. After
that, the server gets each new schedule by itself.

It works without a language model, but then it only understands plain questions, and shows parts of
the TTC's pages instead of writing answers about rules. To add one, set `BUS_MODEL_URL` and
`BUS_MODEL` to any service with the common "chat completions" format, and `BUS_MODEL_KEY` if it
needs a key.

## Files

| File | What it does |
|---|---|
| `bus/feed.py` | Reads the live feeds |
| `bus/schedule.py`, `update.py` | Downloads and searches the schedule |
| `bus/live.py` | Puts the two together |
| `bus/places.py` | Works out which stop or route is meant |
| `bus/rules.py` | Searches the TTC's pages |
| `bus/assistant.py`, `model.py`, `check.py` | Answers questions, and checks the answers |
| `bus/measure.py` | Compares predictions with real arrivals |
| `bus/app.py`, `drawing.py` | The web server, and the lines on the map |
| `web/` | The page |

## What it can't do

- Plan a trip from one place to another, or find the last bus of the night.
- Show where subway trains are. The TTC only shares some of their arrival times.
- Prove that a sentence is true. The check only covers numbers.

Contains information licensed under the Open Government Licence – Toronto. The font is Jost, under
the SIL Open Font License.
