# Clinical Agent Harness

A small LangGraph agent that reads a patient's chart and places orders through a FHIR server, tested on
[MedAgentBench v2](https://github.com/ericoericochen/medagentbenchv2).

On 205 tasks held out until the end, using the same model (`gpt-4.1`):

| | This harness | The benchmark's own agent |
|---|---|---|
| **Tasks passed** | **93.7%** (192 of 205) | **78.4%** (160 of 204) |
| Passed, when an order was needed | 95 of 99 | 71 of 98 |
| Stopped without an answer | 0 | 23 |
| Orders placed when none was needed\* | 5 | 1 |
| Cost per task | $0.054 | $0.041 |

\* Leaving out 3 tasks where the grader disagrees with the chart. This is where the harness is worse; see
[Limitations](#limitations).

## How it works

```mermaid
flowchart TD
    S([Task]) --> route["Router: route"]
    route --> routed["routed"]
    routed -->|needs the chart| reader["Chart reader: search"]
    routed -->|direct instruction| supervisor
    reader --> read["read: run the search"]
    read -->|search result| reader
    read -->|notepad written| decide["Supervisor: decide"]
    decide --> decided["decided"]
    decided -->|decision recorded| supervisor["Supervisor: act"]
    supervisor --> act["act"]
    act -->|finish| E([Answer])
    act -->|read_chart| reader
    act -->|request_order| writer["Order writer"]
    writer --> write["write: order check, then place"]
    write -->|blocked once: fix it| writer
    write -->|placed, blocked twice or rejected| supervisor
```

Each box is a LangGraph node, and each arrow is a `Command(goto=...)` in `harness/team.py`. The named roles call the
model; the boxes after them run the tool it chose. Not drawn: a bad tool call is retried by the same role, and any
role can end the task when the 20-call limit is reached.

- **Router:** sends "record this" and "order this" straight to the supervisor. Everything else goes to the reader.
- **Reader:** searches the chart and writes a short notepad. It cannot place orders.
- **Supervisor:** decides whether an order is needed, requests it, and gives the answer.
- **Writer:** places the one order it was given.
- **Order check:** plain rules, no model. Blocks the wrong patient, missing fields, duplicates, and any code or
  measurement that is not in the task.

Tool errors go back to the model to fix, a reply without a tool call gets a nudge, and the state is saved to
SQLite after every step. With `--approve`, a person confirms each order before it is placed.

## What I learned

- **Reading failed traces beat adding agents.** Recording a blood pressure passed 6 of 30 times, because the new
  value was noted as if it were already on the chart. Adding the router took it to 30 of 30.
- **Not letting the model stop early matters most.** 22 of the 37 test tasks won over the benchmark's agent are
  ones where it described its next step and then stopped.
- **The team's own value is less certain.** On 90 development tasks a plain loop passed 66, the loop with error
  recovery 72, and the full team 77. The last gap is too small to be sure of.
- **Small numbers hide problems.** One fix made the agent order blood tests nobody asked for. That showed up once
  in development and 4 times in the test.

All the numbers are in [RESULTS.md](RESULTS.md).

## Limitations

This is a benchmark project, not something to use on patients.

- It sometimes orders tests when the results a protocol needs are missing.
- It twice stopped a heart drug (amiodarone) that the task did not name.
- It can run out of its 20 model calls when a patient has many drugs to stop.
- The approval step has only been tested with a scripted model.
- Each test result is a single run.

## Run it

You need [uv](https://docs.astral.sh/uv/), [Podman](https://podman.io) with about 6 GB of memory, and an OpenAI key.

```bash
# The benchmark is not included in this repo
git clone https://github.com/ericoericochen/medagentbenchv2 vendor/medagentbenchv2
git -C vendor/medagentbenchv2 checkout 46c93f39bd8679af35790eaaa5dd41bc067024a0
echo "OPENAI_API_KEY=..." > vendor/medagentbenchv2/medagentbench_v2/.env

podman build -t medagentbench-native fhir/   # the FHIR server, about 5 GB
uv sync
uv run pytest                                # no key or server needed

uv run python -m eval.run harness --smoke    # 5 tasks, about $0.20
uv run python -m eval.run harness --dev      # 395 tasks, about $16
```

Each run starts a fresh server on port 8080 and saves a trace per task in `runs/`. Add `--langsmith` to send the
traces, chart data included, to LangSmith (needs `LANGSMITH_API_KEY` in `.env`).

## Code

| Path | What it does |
|---|---|
| `harness/team.py` | The graph |
| `harness/prompts.py`, `handoffs.py` | The prompts, and what the roles pass to each other |
| `harness/check.py` | The order check |
| `harness/search.py` | Two chart searches that return every result |
| `harness/core.py` | State, retries and limits |
| `harness/loop.py` | The plain loop used as a baseline |
| `eval/` | Runs agents, grades them, and records traces and costs |
