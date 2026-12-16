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

![The Team graph](docs/team_graph.png)

Drawn by LangGraph from `harness/team.py`. Each step is a pair of nodes: `_llm` asks the model, and `_tool` runs
the tool it chose and picks the next node with `Command(goto=...)`. Dotted arrows are those `goto`s. A failed tool
call is retried through the arrow back up to its step's `_llm` node. Left out of the picture: the nudge (an `_llm`
node asking the model again after a reply without a tool call) and the 20-call limit, which lets any `_llm` node
end the task.

- **Router** (`route_*`): sends "record this" and "order this" straight to the supervisor. Everything else goes to the reader.
- **Chart reader** (`read_*`): searches the chart and writes a short notepad. It cannot place orders.
- **Supervisor** (`decide_*`, then `act_*`): decides whether an order is needed, requests it, and gives the answer.
- **Order writer** (`write_*`): places the one order it was given.
- **Order check** (in `write_tool`): plain rules, no model. Blocks the wrong patient, missing fields, duplicates, and any code or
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
