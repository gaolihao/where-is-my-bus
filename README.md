# Where is my bus?

[![Test](https://github.com/gaolihao/where-is-my-bus/actions/workflows/test.yml/badge.svg)](https://github.com/gaolihao/where-is-my-bus/actions/workflows/test.yml)

Ask about any bus, streetcar or subway in Toronto in plain words, and see it on a live map.

- "When is the next streetcar at Queen and Spadina?"
- "How do I get from Union to the zoo by 6:30?"
- "When is the last 510 at Spadina and Queen?"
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
    C --> J[Trip planner] --> L
    S --> L
    L -- live times --> W[The server writes the answer]
    L -- rules --> N[The model finds the lines<br>that answer it] --> T[Show the TTC's own words]
    W --> O[Answer and map]
    T --> O
    C --> H[Compare predictions<br>with real arrivals]
```

## What makes it hard

**The live feed numbers its stops differently from the schedule.** Matching the numbers directly
looks like it works, but in one check it named the wrong corner for 3,524 of 6,116 predictions.
This project matches the trip and its place in line instead, which agreed with the TTC's own stop
codes for 6,111 of them.

**A made-up answer leaves somebody standing in the cold.** So the language model never writes facts.
It works out unclear questions, and finds the lines on the TTC's pages that answer questions about
rules. At first it wrote those answers itself, and any number that wasn't on the page was caught.
That wasn't enough: it said yes to a bike on the 5 pm subway, from a page that says no, with every
number right. Now people read the TTC's own words.

**The fastest trip changes when buses run late.** The planner uses the RAPTOR method, which looks at
one more vehicle each round, over the whole day's schedule in about a tenth of a second. That method
assumes no bus passes another on the same route, but late buses do get passed, and the first version
missed a way that was 4 minutes faster. Late buses are now checked one by one. It then agreed with a
slow, simple search on every one of 130 real trips tried with random delays.

**Live data goes wrong.** The feeds have kept a train from a month ago, and buses can report they're
in the ocean. Old news is never called live, and the answer says so when it falls back to the
schedule.

## Is it accurate?

While it runs, the server writes down each prediction and when the vehicle really came.
`python -m bus.measure` shows the result. These are
from one winter night, and **it hasn't been measured at rush hour yet**:

| Minutes ahead | Arrivals | Live times are usually off by | The schedule is usually off by |
|---|---|---|---|
| 2 | 8,642 | 29 seconds | 140 seconds |
| 5 | 7,058 | 50 seconds | 140 seconds |
| 10 | 5,133 | 80 seconds | 139 seconds |
| 15 | 3,644 | 99 seconds | 141 seconds |

It also shows each time of day separately, so rush hour appears there once it has run through one.

**Can we do better than the TTC?** `python -m bus.learn` trains a model to guess how wrong each TTC
prediction will be, and tests it on later arrivals it never saw. It only counts as better if the
gain holds up over 14 days. After one night it looks promising, but the range is far too wide to
trust, so the answers still use the TTC's own times.

`python -m bus.evaluate` asks questions with known answers, with and without the language model.
Each new set was written after the program had been shaped by the ones before. These are the results
from the first time it saw them:

| New questions | Without the model | With the model |
|---|---|---|
| Understanding what's meant | 9 of 17 | 14 of 17 |
| Finding the rule | 6 of 12 | 10 of 12 |
| Trips, first and last buses | 6 of 14 | 7 of 14 |
| Finding the rule, second set | 4 of 10 | 6 of 10 |

Those mistakes were then used to improve it. On all 95 questions, old and new, it now gets 69 right without the
model and 91 with it. Scores on questions it was improved with say less than the table above.

## Try it

You need Python 3.12 or newer.

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python -m bus.update
.venv\Scripts\python -m bus.app
```

Then open http://localhost:8300. The update downloads up to 120 MB and builds a file of 200 to 330 MB. After
that, the server gets each new schedule by itself, and double-clicking `start.py` starts it again.

To run it in Docker, use `docker compose up --build`. To put it online, follow [DEPLOY.md](DEPLOY.md).

It works without a language model, but understands less. To run a free one on your own computer, put
these in `data/model`, and the server starts it by itself:

- [Qwen3-4B-Q4_K_M.gguf](https://huggingface.co/Qwen/Qwen3-4B-GGUF) (2.5 GB)
- [llama.cpp](https://github.com/ggml-org/llama.cpp/releases), unpacked into a folder called `llama`

Or set `BUS_MODEL_URL` and `BUS_MODEL` to any service with the common "chat completions" format, and
`BUS_MODEL_KEY` if it needs a key.

## Files

| File | What it does |
|---|---|
| `bus/feed.py` | Reads the live feeds |
| `bus/schedule.py`, `update.py` | Downloads and searches the schedule |
| `bus/live.py` | Puts the two together |
| `bus/journey.py` | Plans trips |
| `bus/places.py` | Works out which stop or route is meant |
| `bus/rules.py` | Searches the TTC's pages |
| `bus/assistant.py`, `reading.py` | Reads the question and writes the answer |
| `bus/model.py`, `local.py` | Runs the language model |
| `bus/evaluate.py` | Scores the answers |
| `bus/measure.py` | Compares predictions with real arrivals |
| `bus/app.py`, `drawing.py` | The web server, and the lines on the map |
| `bus/learn.py` | Tries to beat the TTC's predictions |
| `web/` | The page |
| `start.py` | Starts it and opens the page |
| `Dockerfile`, `compose.yaml`, `deploy/` | Run it on a server |
| `bus/cloud.py`, `bus/guard.py`, `deploy/aws/` | Run it on AWS Lambda without paying, and stop before it costs anything |

## What it can't do

- Plan a trip from an exact address. It knows stops, corners, stations and some well-known places.
- Know the real walk between two stops. It uses the straight distance plus some extra.
- Plan with GO trains or buses from other cities.
- Show where subway trains are. The TTC only shares some of their arrival times.
- Answer every question about rules. It only knows the pages it has read.
- Answer quickly when it needs the model. That takes about 3 to 13 seconds without a graphics card.

Contains information licensed under the Open Government Licence – Toronto. The font is Jost, under
the SIL Open Font License.
