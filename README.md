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

**Live data goes wrong.** The feeds have kept a train from a month ago, and buses can report they're
in the ocean. Old news is never called live, and the answer says so when it falls back to the
schedule.

## Is it accurate?

While it runs, the server writes down each prediction and when the vehicle really came.
`python -m bus.measure` shows the result. This is from one night, so rush hour may be different:

| Minutes ahead | Arrivals | Live times are usually off by | The schedule is usually off by |
|---|---|---|---|
| 2 | 3,647 | 27 seconds | 162 seconds |
| 5 | 3,121 | 46 seconds | 162 seconds |
| 10 | 2,602 | 70 seconds | 156 seconds |
| 15 | 2,169 | 85 seconds | 152 seconds |

`python -m bus.evaluate` asks it questions with known answers, with and without the language model.
The new questions were written after the others had shaped the program, and these are the results
from the first time it saw them:

| New questions | Without the model | With the model |
|---|---|---|
| Understanding what's meant | 9 of 17 | 14 of 17 |
| Finding the rule | 6 of 12 | 10 of 12 |

Those mistakes were then used to improve it, so its later scores on them say less.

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
| `bus/places.py` | Works out which stop or route is meant |
| `bus/rules.py` | Searches the TTC's pages |
| `bus/assistant.py`, `model.py`, `local.py` | Answers questions, and runs the language model |
| `bus/evaluate.py` | Scores the answers |
| `bus/measure.py` | Compares predictions with real arrivals |
| `bus/app.py`, `drawing.py` | The web server, and the lines on the map |
| `web/` | The page |

## What it can't do

- Plan a trip from one place to another, or find the last bus of the night.
- Show where subway trains are. The TTC only shares some of their arrival times.
- Answer every question about rules. It only knows the pages it has read, and nothing about pets.
- Answer quickly when it needs the model. That takes about 3 to 13 seconds without a graphics card.

Contains information licensed under the Open Government Licence – Toronto. The font is Jost, under
the SIL Open Font License.
