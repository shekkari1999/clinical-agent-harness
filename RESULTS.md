# Results

Milestone 1 (eval runner and baselines) first, then milestone 2 (our harness).

# Milestone 1: eval runner and baselines

## How it works

| File | Job |
|---|---|
| `eval/run.py` | Command line, the run loop, and the scoring rules |
| `eval/agents.py` | The agents under test: do-nothing, theirs, and ours |
| `eval/recording.py` | Traces every model step and tool call; logs and retries API errors |
| `eval/grading.py` | The two task sets and their graders |
| `eval/server.py` | A fresh FHIR container for every run |
| `eval/trace.py`, `eval/report.py` | One JSONL trace per task; the metrics table |
| `eval/vendor.py` | The only file that imports from `vendor/` |

Output goes to `runs/<time>-<agent>-<size>/` (gitignored: traces contain chart data).

## Scoring rules

- **API or server failures are never graded.** They leave the pass-rate denominator and show under
  health. API errors that may clear up are tried up to 5 times; a bad key or empty quota is not retried.
- **Only a finished task can pass.** A crash or early stop counts as a fail, even where doing nothing was
  correct. Their script would pass it; the report counts how often the two differ.
- **Action success** covers the 182 new tasks the do-nothing agent fails. 30 of those (task3) ask for a
  number, not an order.
- **Wrong orders** are writes on tasks that need none: 148 new tasks and 220 original ones.
- Spread is min to max over 3 runs, each on a fresh server.

## Do-nothing agent, 2026-12-12 (600 tasks x 3, identical every run)

| Set | Overall | Pass rate by task type |
|---|---|---|
| New 300 | 39.3% (action success 0%) | task2 6.7, task4 70.0, task5 93.3, task6 90.0, task7 90.0, task8 33.3, task9 6.7, task10 3.3, others 0 |
| Original 300 | 23.3% | task5 93.3, task9 96.7, task10 43.3, others 0 |

## Their reference agent, 2026-12-12 (5 smoke tasks x 3, gpt-4.1)

Shows the runner works. Far too few tasks to judge the agent.

| Metric | Mean (min to max) |
|---|---|
| Action success (4 tasks) | 66.7% (50.0 to 75.0) |
| Overall (5 tasks) | 73.3% (60.0 to 80.0) |
| Wrong orders | 0 |
| Crashes / early stops / API errors | 0 / 1 / 0 per run |
| Cost per task | $0.025 ($0.022 to $0.031) |
| Input / output tokens per task | 14,522 / 679 |
| Steps / seconds per task | 3.3 / 7.5 |

task10_2 stopped early in all 3 runs. task3_1 failed once: it wrongly answered -1 after one search.
Results vary between runs even at temperature 0.

## Cost estimate: 600 tasks x 3 runs, gpt-4.1

Prices per 1M tokens: $2.00 input, $0.50 cached input, $8.00 output.

| Scenario | Original | New | Total |
|---|---|---|---|
| Expected, 40% of input cached (as in the smoke runs) | $28 | $43 | **$72** |
| Expected, nothing cached | $39 | $60 | **$99** |
| Two extra steps per task, nothing cached | $82 | $111 | **$193** |

Method: the size of every FHIR response was measured for all 600 tasks, assuming the shortest sensible
series of searches per task type, then replayed through a growing context. Tokens per character and
output per step come from the smoke traces. On the 5 smoke tasks it predicts 47% more input than was
used, so it leans high. Multiplying the smoke cost by 1,800 gives $45, but that misses patients with
large charts. No original task has been run with a model yet, so that column is the less certain one.

## Known limits

- Tasks within a run share one server, and 10 patients have two tasks that order the same CT. Since
  milestone 2 the runner deletes each task's orders once it is graded, so they cannot reach a later task.
- Their task1 grader uses today's date, not a task date.

# Milestone 2: LangGraph harness

## How it works

| File | Job |
|---|---|
| `harness/team.py` | Supervisor, chart reader and order writer |
| `harness/loop.py` | One agent with all the tools. With every flag off, this is the plain baseline |
| `harness/core.py` | Flags, graph state, one model step, one tool call with retries |
| `harness/check.py` | The order check: plain rules, no model |
| `harness/handoffs.py` | The fixed formats the team uses: notepad, decision, order request |
| `harness/prompts.py`, `harness/run.py` | Prompts; running one task with SQLite checkpoints |

```bash
uv run python -m eval.run loop --smoke
uv run python -m eval.run harness --smoke            # add --no-recovery, --no-check,
                                                     # --no-supervisor or --no-memory
```

Each task leaves a `.jsonl` trace and a `.sqlite` file with the graph state after every step.

## Design choices

- **Same tools as the reference agent**, unchanged, split by role. The reader gets search tools and the
  calculator, the writer gets the create tools, the supervisor gets `finish`. The team also needs four
  hand-off calls (`write_notepad`, `decide`, `read_chart`, `request_order`); none of them touch FHIR.
- **Their learned-lessons memory is left out.** In their paper, lessons from failed tasks are added to the
  system prompt. That is a separate feature from our per-task notepad, and no run here uses it. Compare
  our numbers with their no-memory result.
- **Prompts** keep their plan-and-reflect guidance. The single agent uses their prompt unchanged.
- **Step limit is 20 model calls per task** for the loop and the harness, all roles together. The
  reference agent keeps its own limit of 8.
- **The baseline has all four features off, including error recovery**, so it behaves like theirs.
- **Memory needs the supervisor.** With one agent there is nobody to share a notepad with, so
  `--no-supervisor` also turns memory off.
- **The order check** takes the patient ID from the task text, never from the grader's `eval_MRN` field. It
  matches duplicates on exact code or name: every medication on this server is marked active, so matching
  similar names would block orders the grader requires.

## Smoke results, 2026-12-12 (5 tasks x 3, gpt-4.1)

**These only show that every setup runs.** Five tasks cannot rank the setups, and most differences below
come from one or two task runs.

| Setup | Passed | task3_1 | task10_2 | Cost per task | Steps | Seconds |
|---|---|---|---|---|---|---|
| Reference agent (milestone 1) | 11/15 | 2/3 | 0/3 | $0.025 | 3.3 | 7.5 |
| Plain loop baseline | 11/15 | 2/3 | 0/3 | $0.021 | 3.3 | 8.0 |
| **Full harness** | 13/15 | 1/3 | 3/3 | $0.036 | 6.3 | 12.6 |
| No recovery | 12/15 | 1/3 | 2/3 | $0.033 | 5.9 | 12.3 |
| No check | 14/15 | 2/3 | 3/3 | $0.034 | 6.3 | 13.3 |
| No memory | 15/15 | 3/3 | 3/3 | $0.073 | 7.2 | 16.3 |
| No supervisor (and no memory) | 13/15 | 2/3 | 2/3 | $0.037 | 4.0 | 9.0 |

The other three tasks passed every time in every setup. There were no wrong orders, crashes or API errors.
The only unfinished tasks were early stops on task10_2: 3 each for the reference agent and the loop, 1
with no recovery.

## What to look at next

- **task3_1 looks for heart rate in the wrong place.** Corrected: this file first blamed the vitals search
  for returning only 20 results. That was wrong; see the vitals fix below. The `HEARTRATE` readings the
  task asks about (all 1,043 on the server) are filed as lab results, so a vitals search never returns
  them. Only `fhir_observation_search` with that code does. When the reader does not try it, it writes "no
  heart rate found", and the supervisor has only the notepad to go on.
- **The order check never blocked anything here**: all the orders it saw were valid. Only the unit tests
  have exercised it, so these runs say nothing about its value.
- **task10_2 is the early stop from milestones 0 and 1.** The full harness passed it 3/3.

## Vitals search fix, 2026-12-12

`harness/vitals.py` replaces their `fhir_vitals_search` in the harness only (`--no-all_vitals` turns it
off). It fetches every page, 200 at a time, and accepts a `start/end` date range. Above 500 results it
returns none and asks for a shorter range, because one patient has 39,467 vitals.

| Full harness, 5 tasks x 3 | Passed | task3_1 | task4_1 | Cost per task |
|---|---|---|---|---|
| Before the fix | 13/15 | 1/3 | 3/3 | $0.036 |
| With the fix | 12/15 | 1/3 | 2/3 | $0.035 |

- **It works, but does not help task3_1.** In all 3 runs the reader narrowed the range and got the complete
  list: 3 vitals, none of them heart rate. The run that passed also searched labs for `HEARTRATE`.
- **The task4_1 failure is unrelated.** The supervisor split the code `NUR1373` into system `NUR` and code
  `1373`, the writer copied it, and the order check let it through. The check does not yet compare codes
  with the task text.

## Code check and reader prompt, 2026-12-12

- **Order check:** an order is blocked if its code is not in the task text exactly as written, so `1373` no
  longer passes for `NUR1373`. Orders with no code are allowed, because some tasks only name a drug.
  Checked without a model: all 420 codes the graders require pass.
- **Reader prompt:** if a search by category finds nothing, search again with the code given in the task.
  This line came from a smoke task (task3_1), so judge it on other tasks.

| Full harness, 5 tasks x 3 | Passed | task3_1 | task4_1 | Cost per task |
|---|---|---|---|---|
| Before these two changes | 12/15 | 1/3 | 2/3 | $0.035 |
| With both | 15/15 | 3/3 | 3/3 | $0.035 |

No wrong orders, crashes, early stops or API errors.

- **The reader line changed behavior:** in all 3 task3_1 runs the reader went straight to the lab search by
  code. The line was written from this task, so this is not evidence that it helps elsewhere.
- **The code check did not cause the task4_1 gain.** All 9 orders had the right code, so it blocked nothing.
  The `NUR1373` split simply did not happen this time. Only unit tests have made the check block.
