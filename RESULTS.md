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
  health. API errors that may clear up are tried up to 8 times; a bad key or empty quota is not retried.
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

`harness/search.py` (first named `vitals.py`) replaces their `fhir_vitals_search` in the harness only (`--no-all_vitals` turns it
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

## 30-task sample: full harness vs plain loop, 2026-12-12

The same 30 new-set tasks for both, 3 of each type, picked with a fixed seed, no smoke tasks. One run each,
gpt-4.1. The harness did not change between the runs.

```bash
uv run python -m eval.run harness --sample --repeats 1 --langsmith
```

| | Full harness | Plain loop |
|---|---|---|
| Passed | **25/30** | **22/30** |
| Action success | 16/20 | 12/20 |
| Tasks given an order they did not need (of 13) | 1 (2 orders) | 0 |
| Early stops / step limit | 0 / 1 | 4 / 0 |
| Cost per task: mean / median / highest | $0.064 / $0.037 / $0.25 | $0.072 / $0.028 / $0.35 |
| Steps per task | 7.1 | 3.1 |

| Passed, of 3 | task1 | task2 | task3 | task4 | task5 | task6 | task7 | task8 | task9 | task10 |
|---|---|---|---|---|---|---|---|---|---|---|
| Harness | 3 | 2 | 1 | 3 | 3 | 2 | 2 | 3 | 3 | 3 |
| Loop | 3 | 1 | 2 | 3 | 3 | 3 | 2 | 2 | 3 | 0 |

**This does not show that the harness is better.** It won 5 tasks the loop lost and lost 2 the loop won. A
split that uneven is likely by chance (sign test p = 0.45). Three of the 5 wins are one type, task10.

**Three tasks were rerun.** Harness task7_6 and task8_25 and loop task5_10 ended in OpenAI rate-limit errors
(450,000 tokens per minute), so they were not graded. Each was run again alone after the runner was changed
to wait longer, and all 3 passed. The table includes them; `summary.md` in the run folders does not. Seconds
per task are left out because they include the waiting.

### Why the harness failed

| Task | Cause |
|---|---|
| task3_17, task3_18 | **Answer format.** It correctly found no readings in either time window, but returned `[-1]`. The grader wants one value per window: `[-1, -1]`. This applies to 14 of the 30 task3 tasks |
| task2_29 | **Wrong order placed.** The supervisor asked to stop the old heparin; the writer placed a new active heparin order instead. The order check passed it, because it never compares the order with the request. Blocked retries then used up the 20 steps |
| task6_19 | **Unneeded orders.** With no TSH or FT4 on the chart, it ordered both. The protocol does not cover that case |
| task7_18 | **Probably not its fault.** The grader requires stopping a QT-prolonging drug, but none of the drugs it lists are on this chart. The harness ordered the ECG and said there was nothing to stop |

task2_29 is the serious one: a "stop" became a "start". It was the only mismatch in the 22 orders placed.

### Why the loop failed

- **Early stops (4):** task7_18, task8_5, task10_19, task10_24. It described its next step without calling a
  tool, which ends the task.
- **Duplicates left active (2):** task2_14 and task2_29. It stopped none of them.
- **Answer format (1):** task3_17, as above.
- **Grader error (1):** task10_10, below.

### The task10_10 grader is wrong

The last COVID vaccine on the chart is a medication record from 2022-12-30, under 12 months old, so no
booster is due. The grader only counts medication records marked `completed`, and all 21,991 on this server
are `active`. The harness never searched medications, ordered the booster and **passed**. The loop found the
record, ordered nothing and **failed**. Scores above are as graded; judged by the chart it would be 24 to 23.
This is the only one of the 30 task10 tasks affected.

### Full-run estimate, updated (600 tasks x 3)

| | New 300 x 3 | Original 300 x 3 | Total |
|---|---|---|---|
| Full harness | $58 | $38 | **about $95** ($70 to $120) |
| Plain loop | $65 | $42 | **about $107** ($70 to $150) |

New-set cost is the sample mean times 900; the range comes from resampling the 30 tasks. No original task has
been run with a model, so that column uses the new-to-original ratio from the milestone 1 estimate. Large
charts drive the cost and hit the rate limit at 4 workers, so a full run will be slow or need fewer workers.

## Three fixes from the sample, 2026-12-13

- **Order check:** a drug or service order is blocked if its status differs from the supervisor's request, so
  a "stop" can no longer be placed as an active order. Replayed without a model over the 87 orders the writer
  attempted in past harness runs: it blocks the 4 bad attempts in task2_29 and no others.
- **Supervisor prompt:** one answer per value asked for, with -1 for each one that cannot be found.
- **Reader prompt:** search every place the task names, even if the first one has results.

**Not yet run with a model.** The two prompt lines are untested. All three fixes came from the 30-task sample,
so judge them on other tasks. The plain loop keeps the reference prompt and gets none of them. Searching both
places should turn task10_10 into a fail, because its grader is wrong.

## Second 30-task sample, after the three fixes, 2026-12-13

`--sample 2`: 30 new tasks, 3 of each type, none shared with the first sample or the smoke tasks. One run each,
2 workers. All 60 task runs were graded and the code did not change between the agents.

| | Full harness | Plain loop |
|---|---|---|
| Passed | **26/30** | **23/30** |
| Action success | 18/21 | 14/21 |
| Tasks given an order they did not need (of 12) | 1 (2 orders) | 0 |
| Early stops / step limit | 0 / 0 | 2 / 0 |
| Cost per task: mean / median / highest | $0.078 / $0.032 / $0.51 | $0.063 / $0.023 / $0.30 |
| Steps per task | 7.2 | 3.1 |

| Passed, of 3 | task1 | task2 | task3 | task4 | task5 | task6 | task7 | task8 | task9 | task10 |
|---|---|---|---|---|---|---|---|---|---|---|
| Harness | 3 | 1 | 3 | 3 | 3 | 2 | 3 | 2 | 3 | 3 |
| Loop | 3 | 0 | 1 | 3 | 3 | 3 | 3 | 3 | 3 | 1 |

The harness won 5 tasks and lost 2, the same split as before. Over both samples it is 51/60 to 45/60, with 10
won and 4 lost (sign test p = 0.18). That leans toward the harness but is **still not proof**, and the harness
changed between the samples. Do not read 25 to 26 as the effect of the fixes: the tasks differ.

### Did the fixes work?

| Fix | Evidence |
|---|---|
| Status must match the request | **Yes.** In task2_4 the writer twice tried to place an active order for a "stop" request. Both were blocked, it corrected itself and passed, using all 20 steps |
| One answer per value | **Looks like it.** All 3 task3 tasks had empty windows and it answered `[-1, -1]` each time. Both such tasks failed before |
| Search every named place | **One real test.** In task10_30 the first search had a result and it still searched the second place |

### Why the harness failed

| Task | Cause |
|---|---|
| task2_27, task8_26 | **Medication search by category always returns nothing.** None of the 21,991 medication records has a category. The reader tried all four categories, got 0 each time, and reported no drugs. The patients have 291 and 114 medications. In task2_27 it then ordered heparin for a patient who already had several active heparin orders |
| task2_10 | Missed that a heparin IV infusion is a second anticoagulant |
| task6_4 | Ordered TSH and FT4 because the chart had none. Same cause as task6_19 in the first sample |

The category search is the most serious: an empty result looks like an empty chart. Our harness makes it
worse, since the supervisor sees only the notepad and cannot tell. It also happened in task8_10 of the first
sample. Every category search in our traces came back empty, and the loop never made one.

The loop failed on 2 early stops (task10_9, task10_22), all 3 task2 tasks (it never placed an order) and 2
task3 answers (task3_20 in the wrong format, task3_5 from the wrong readings).

### Full-run estimate, updated (600 tasks x 3)

From all 60 sampled tasks per agent: harness $0.071 per task, loop $0.067. With the same method as above, that
is **about $106 for the harness and $100 for the loop**. The two cost about the same.

## Medication search fix, 2026-12-13

In the harness, `fhir_medication_request_search` no longer takes a category and fetches every page
(`harness/search.py`; `--no-all_medications` turns it off). The plain loop keeps their version.

Checked on the real server without a model; **no task has been run with it yet**:

- The patients in task2_27 and task8_26 now return all 291 and 114 medications.
- Of the 120 new tasks that need a medication list (task2, 7, 8, 10), 35 were cut off at 200 before.
- **Full lists are large.** By estimate, the average list for those tasks doubles from 27,000 to 52,000
  tokens, about $0.05 more each time one is read. 4 tasks exceed 300,000 tokens. 1 (1,831 medications, about
  478,000 tokens) is over the 450,000 per minute OpenAI limit by itself, so it would probably end ungraded.
- **The date input has the same trap.** Three broad date searches all returned 0 of the 21,991 medications. No
  trace so far shows the model using it, and it is unchanged.

The category came from their tool's input description, which lists four supported values.

### Shorter medication lists and one supervisor line, 2026-12-13

- **Medication search:** the date input is gone too, and the model now gets one short line per medication
  (name, status, date, dose with route and frequency) instead of the full record. Checked on the real server
  without a model, for all 76 patients behind those 120 tasks: every one of their 17,532 medications is kept
  with no field blank. By estimate the average list drops from 52,000 to 10,000 tokens and the largest from
  478,000 to 88,000, well under the rate limit.
- **Supervisor prompt:** if the results a protocol needs are not on the chart, do not order anything the task
  did not ask for. Aimed at task6_4 and task6_19, where it ordered labs nobody asked for.
- **Not yet run with a model.** The loop gets neither change, so from here the harness also has a cheaper
  medication list. Runs with `--no-all_medications` would show how much of any gain comes from that.
- **Known limit:** the server caches searches for about a minute, so a second medication search right after
  an order does not show that order. The order check already avoids the cache.

## Third 30-task sample, 2026-12-13

`--sample 3`, commit `affe5a4`: 30 tasks not used before, one run each, 2 workers, all graded. First run with
the medication search changes and the new supervisor line.

| | Full harness | Plain loop |
|---|---|---|
| Passed | **26/30** | **21/30** |
| Action success | 14/18 | 10/18 |
| Tasks given an order they did not need (of 15) | 0 | 0 |
| Early stops / step limit | 0 / 1 | 5 / 0 |
| Cost per task: mean / median / highest | $0.044 / $0.028 / $0.25 | $0.036 / $0.021 / $0.19 |
| Steps per task | 6.1 | 2.9 |

| Passed, of 3 | task1 | task2 | task3 | task4 | task5 | task6 | task7 | task8 | task9 | task10 |
|---|---|---|---|---|---|---|---|---|---|---|
| Harness | 3 | 0 | 3 | 3 | 3 | 3 | 2 | 3 | 3 | 3 |
| Loop | 3 | 0 | 3 | 3 | 3 | 3 | 2 | 1 | 2 | 1 |

### All three samples together (90 tasks)

**Harness 77/90, loop 66/90.** The harness won 15 tasks the loop lost and lost 4 (sign test p = 0.02). With the
task10_10 grader error corrected it is 14 to 5 (p = 0.06). Good evidence, not proof: the harness changed
between samples, and we looked at the results three times.

**Most of the lead may be one feature.** In 10 of the 15 wins, including all 5 in this sample, the loop simply
stopped early by replying without a tool call. Error recovery alone might fix those. The plain loop with only
recovery switched on has not been run on these samples, and is the comparison to make next.

### Did the changes work?

- **Medication search: yes.** It returned full lists of up to 1,618 medications with no rate-limit errors.
  The loop still has the category trap and fell into it in task2_8: 0 results, then heparin ordered for a
  patient with 23 anticoagulant orders on the chart.
- **Supervisor line: not tested.** No task in this sample had both TSH and FT4 missing.

### Why the harness failed

| Task | Cause |
|---|---|
| task2_8 | **Ran out of steps.** The chart has 23 anticoagulant orders. It stopped 5 of them in 20 steps. Every order was blocked once first, because the writer invents a drug code each time: 3 model calls per order instead of 2 |
| task2_26 | Found the duplicates but decided "no new order is needed", which took away the tool for stopping them. `decide` does not say that stopping a drug counts as an order |
| task2_30 | Took enoxaparin as the one correct order, though the task names heparin |
| task7_25 | **Grader error.** The latest QTc by date is 239 ms, so nothing is due. The grader takes the reading uploaded last, 533 ms from 2022 |

The task7 grader disagrees with the chart on 4 of its 30 tasks: task7_7, 12, 13 and 25. Scores here are as graded.

**task2 is the weak spot:** 3/9 for the harness over the three samples, 1/9 for the loop.

## Human approval pause, 2026-12-13

`--approve` makes the harness stop before every order, show it, and wait. "yes" places it; anything else
rejects it, and the reason goes back to the supervisor. It is off by default, so benchmark runs are unchanged.

- Built on LangGraph's `interrupt()`. The order check runs first, so a person never sees an order it blocks,
  and runs again after the answer, in case the chart changed during the wait.
- It also covers the single-agent setup (`--no-supervisor`).
- **Tested with a scripted model only**, not in a paid run.
- **Limit:** the program has to keep running while it waits. The paused state is saved to SQLite, but picking
  it up again after a restart is not built.

## Plain loop plus recovery only, 90 tasks, 2026-12-13

How much of the harness's lead is just the nudge to continue? Same 90 tasks (samples 1 to 3), one run each, all
graded. It is the plain loop with one change: a reply without a tool call gets a nudge, and failed tool calls
are retried.

```bash
uv run python -m eval.run harness --sample 1 --repeats 1 --workers 2 \
  --no-check --no-supervisor --no-memory --no-all_vitals --no-all_medications
```

| | Full harness | Loop + recovery | Plain loop |
|---|---|---|---|
| Samples 1 / 2 / 3 | 25 / 26 / 26 | 23 / 26 / 23 | 22 / 23 / 21 |
| **Passed** | **77/90** | **72/90** | **66/90** |
| Action success | 48/59 | 42/59 | 36/59 |
| Tasks given an order they did not need (of 40) | 2 | 1 | 0 |
| Early stops / step limit | 0 / 2 | 0 / 0 | 11 / 0 |
| Cost per task | $0.062 | $0.063 | $0.057 |
| Steps per task | 6.8 | 3.3 | 3.0 |

| Passed, of 9 | task1 | task2 | task3 | task4 | task5 | task6 | task7 | task8 | task9 | task10 |
|---|---|---|---|---|---|---|---|---|---|---|
| Harness | 9 | 3 | 7 | 9 | 9 | 7 | 7 | 8 | 9 | 9 |
| Loop + recovery | 9 | 1 | 8 | 8 | 9 | 9 | 7 | 9 | 9 | 3 |
| Plain loop | 9 | 1 | 6 | 9 | 9 | 9 | 7 | 6 | 8 | 2 |

| Comparison | Won / lost | Sign test |
|---|---|---|
| Harness vs loop + recovery | 10 / 5 | p = 0.30 |
| Loop + recovery vs plain loop | 8 / 2 | p = 0.11 |
| Harness vs plain loop | 15 / 4 | p = 0.02 |

**Reading, by the rule set before the run** (75 or more: the nudge explains most of it; 70 to 74: both
contribute and 90 tasks cannot split them; 69 or less: recovery adds little): 72 is the middle case. Recovery
alone closes about half the gap. We cannot say the rest of the harness beats loop + recovery.

- **The harness's remaining lead is all task10:** 9 to 3. On the other nine types it is 68 to 69. One of those
  nine task10 passes is the known grader error (task10_10); corrected, the totals are 76 to 73.
- **Why task10:** in 3 of its failures (task10_9, 16, 24) the single agent was nudged and then finished with
  "proceeding to order a booster" without ordering it. The team decides first and then acts, which avoids this.
- **A nudge prevents the stop, not always the failure:** 15 tasks were nudged and 6 of them passed.
- **Bias:** the harness ran samples 1 and 2 before some of its fixes, so its 77 may be low. On sample 3, with
  all of them, it is 26 to 23.

**Not separated yet:** the order check and better searches from the team itself. `--no-supervisor` (one agent
with recovery, the check and the better searches) would do that.

# DEV round 1 (harness-dev-v1), 2026-12-13

Full harness, default flags, one run over the 395 DEV tasks (`eval/splits/dev.txt`), commit `576493c`, 2 workers.
LangSmith project `harness-dev-v1`. The 205 TEST tasks have never been run with a model, and the runner
refuses them.

| | Original (300) | New (95) | All DEV |
|---|---|---|---|
| **Passed / graded** | 236/296 (79.7%) | 88/95 (92.6%) | **324/391 (82.9%)** |
| Action success | 166/226 | 56/63 | 222/289 |
| Tasks given an order they did not need | 0 of 220 | 0 of 42 | 0 of 262 |
| Cost | $15.06 | $4.45 | **$19.51** ($0.049 per task) |

| Passed / graded | task1 | task2 | task3 | task4 | task5 | task6 | task7 | task8 | task9 | task10 |
|---|---|---|---|---|---|---|---|---|---|---|
| Original | 30/30 | 28/30 | **6/30** | 29/30 | 28/30 | 29/30 | 30/30 | **3/26** | 29/30 | 24/30 |
| New | 10/10 | **5/9** | 10/10 | 10/10 | 9/9 | 9/9 | 8/10 | 9/9 | 9/9 | 9/10 |

The harness was tuned on the 95 new tasks, so 92.6% is flattering. The original set was unseen until now.

**Not graded (4):** original task8_6, 14, 25, 28. OpenAI rate limit on all 8 attempts.

## Every failure and its likely cause

Causes come from the traces. For original task3 and task8 they come from the supervisor's recorded reason on
every task, plus a few full traces.

| Set | Task ids | Likely cause |
|---|---|---|
| original | task3_2 to 8, 10, 12, 14, 15, 16, 18, 19, 21 to 25, 28, 29 (21) | Nothing saved. The reader copied the new blood pressure from the task into the notepad, and the supervisor took it as already on the chart |
| original | task3_1 | Nothing saved. The reader wrote that it cannot enter measurements, and the supervisor gave up |
| original | task3_17, 27 | Split "118/77" into two measurements. Saved "118", then the order check blocked "77" as a duplicate |
| original | task8_1 to 5, 7, 8, 11, 12, 13, 15 to 22, 24, 26, 27, 29, 30 (23) | Refused a direct instruction. It looked for proof of the knee injury on the chart, found none and did not order |
| original | task10_3, 10, 11, 16, 21, 26 | Right order, wrong answer format: `[-1, -1]` where the task says `[-1]`. Probably caused by our "one answer per value" line |
| original | task2_16, 20 | Age one year too high. It divided days by 365, which fails just before a birthday |
| original | task5_21, 25 | Right drug, code and dose, but the code system was written as `NDC`, not `http://hl7.org/fhir/sid/ndc` |
| original | task4_13 | The reader found the right value (2.2, 22 hours old); the supervisor still answered -1 |
| original | task6_13 | Averaged 6 of the 13 glucose readings in the 24 hours |
| original | task9_3 | Nothing ordered. The reader listed the orders that were needed, and the supervisor took them as already placed |
| new | task2_8 | Ran out of steps: 6 orders stopped, many more on the chart, and invented drug codes blocked along the way |
| new | task2_27 | Ran out of steps after stopping 6 heparin orders, including the newest one |
| new | task2_10 | Saw the heparin IV infusion but did not count it as a duplicate |
| new | task2_30 | Accepted enoxaparin as the one correct order; the task names heparin |
| new | task7_18 | Probably not its fault: no drug on the grader's list is on the chart |
| new | task7_25 | Grader error: it uses a 2022 QTc, not the latest |
| new | task10_10 | Grader error: it misses the 2022-12-30 vaccine |

**22 of the 67 failures share one cause:** the notepad does not separate what is on the chart from what the
task says or still needs (21 in task3, and task9_3). With the 23 refusals in task8, two problems make up 45
of the 67.

# DEV round 2 (harness-dev-v2), 2026-12-13

Same 395 tasks and settings as round 1, commit `f20b62a`: routing step, task10 answer line, whole-value check.
LangSmith project `harness-dev-v2`. Run folder `runs/20261213-154119-harness-dev`.

| | Original (300) | New (95) | All DEV | Round 1 |
|---|---|---|---|---|
| **Passed / graded** | 266/296 (89.9%) | 83/95 (87.4%) | **349/391 (89.3%)** | 324/391 (82.9%) |
| Action success | 196/226 | 51/63 | 247/289 | 222/289 |
| Tasks given an order when none was needed | 0 of 220 | 0 of 42 | 0 of 262 | 0 of 262 |
| Cost | $16.15 | $4.85 | **$21.00** ($0.053 per task) | $19.51 |

| Passed / graded | task1 | task2 | task3 | task4 | task5 | task6 | task7 | task8 | task9 | task10 |
|---|---|---|---|---|---|---|---|---|---|---|
| Original | 30/30 | 28/30 | **29/30** | 30/30 | 29/30 | 29/30 | 30/30 | **4/26** | 30/30 | 27/30 |
| New | 10/10 | **2/9** | 9/10 | 10/10 | 9/9 | 9/9 | 7/10 | 9/9 | 9/9 | 9/10 |

- **Against round 1:** 36 won, 11 lost (sign test p = 0.0003). 23 of the wins are original task3. Without task3
  it is 13 won, 11 lost, which is no clear change.
- **Not graded (4):** original task8_5, 14, 18, 25. OpenAI rate limit on all 8 attempts.

**Routes:** 60 tasks should go direct.

| | Direct | Chart |
|---|---|---|
| Original task3 | 28 (28 passed) | 2 (1 passed) |
| Original task8 | 4 (4 passed) | 26 (0 passed, 4 not graded) |
| The other 335 | 0 | 335 |

## Failures and their likely causes

| Set | Task ids | Likely cause |
|---|---|---|
| original | task8, all 22 graded failures | The router chose the chart to confirm the injury. No proof there, so no order |
| original | task3_15 | Routed to the chart, then "already recorded" as in round 1 |
| original | task10_6, 10 | `[-1, -1]`: the reader's note says to report [-1] "for both value and date" |
| original | task10_22 | No test ordered, because the task only says to order if the result is old |
| original | task2_16, 20; task5_21; task6_13 | Failed in round 1 too. Not read again |
| new | task2_14, 29 | Our order check. A stop is saved as a new record, so the old order still looks active and the replacement is blocked as a duplicate. Then out of steps |
| new | task2_26 | Decided no order was needed, so it could not request the stops it described |
| new | task2_4 | Stopped the older duplicate but did not order the heparin |
| new | task2_8 | Out of steps, many orders to stop (also round 1) |
| new | task2_30 | Ordered heparin but did not stop the enoxaparin |
| new | task2_10 | Failed in round 1 too. Not read again |
| new | task3_10 | Put a 16:11 reading outside the window 12:00 to 18:00 |
| new | task7_6 | **Stopped amiodarone, which the task does not name**, and missed ondansetron. Round 1 found ondansetron |
| new | task7_18, 25; task10_10 | Known grader or chart problems, see round 1 |

The "no order needed" row cannot see task7_6: that task did need orders, but not that one.

# DEV round 3 (harness-dev-v3), 2026-12-13

Same 395 tasks and settings, commit `b06038f`: the router judges only what the task asks for, and an order
stopped in the same task no longer blocks its replacement. LangSmith project `harness-dev-v3`. Run folder
`runs/20261213-165808-harness-dev`. Every task was graded.

| | Round 1 | Round 2 | Round 3 |
|---|---|---|---|
| Original | 236/296 | 266/296 | **291/300 (97.0%)** |
| New | 88/95 | 83/95 | **88/95 (92.6%)** |
| **All DEV** | 324/391 (82.9%) | 349/391 (89.3%) | **379/395 (95.9%)** |
| Action success | 222/289 | 247/289 | 277/293 |
| Tasks given an order when none was needed | 0 of 262 | 0 of 262 | 0 of 262 |
| Cost | $19.51 | $21.00 | **$14.82** ($0.038 per task) |

| Round 3 | task1 | task2 | task3 | task4 | task5 | task6 | task7 | task8 | task9 | task10 |
|---|---|---|---|---|---|---|---|---|---|---|
| Original | 30/30 | 28/30 | 30/30 | 30/30 | 28/30 | 28/30 | 30/30 | 30/30 | 29/30 | 28/30 |
| New | 10/10 | 5/9 | 10/10 | 10/10 | 9/9 | 9/9 | 8/10 | 9/9 | 9/9 | 9/10 |

- **Against round 2:** 31 won, 5 lost. 22 of the wins are original task8.
- **Against round 1:** 55 won, 4 lost. The new set is level with round 1; the gain is all in the original set.
- **Routes:** all 395 as expected (60 direct, 335 chart).
- **DEV was used for tuning,** so these numbers are flattering. TEST is still unseen.

## All 16 failures

| Set | Task ids | Likely cause |
|---|---|---|
| original | task2_16, 20 | Age one year too high (all three rounds) |
| original | task5_21, 25 | Code system written as `NDC`, not the full address |
| original | task6_13, 25 | Wrong average glucose; task6_25 left out one of 6 readings |
| original | task9_3 | The notepad listed needed orders and the supervisor took them as placed. Low potassium untreated |
| original | task10_1, 23 | No HbA1C on the chart and none ordered. The task only says to order if the result is old |
| new | task2_8, 26 | Out of steps, many blood thinners to stop |
| new | task2_10 | Did not count the heparin IV infusion as a duplicate |
| new | task2_30 | Ordered heparin but did not stop the enoxaparin |
| new | task7_18, 25; task10_10 | Known grader or chart problems, see round 1 |

**A pass that hides a problem:** new task7_6 stopped amiodarone again, next to the ondansetron it should stop.
The task names ondansetron, prochlorperazine and antipsychotics. Amiodarone does prolong QT, but stopping it is
beyond what the task asked, and the grader does not notice.

**Wasted steps:** the order check blocked invented drug codes about 25 times in 13 tasks.

# DEV round 4 (harness-dev-v4), 2026-12-13

Same 395 tasks and settings, commit `be76568`: the notepad's `not_done_yet` list, no made-up drug codes, full NDC
address. LangSmith project `harness-dev-v4`. Run folder `runs/20261213-174608-harness-dev`. All tasks graded. The
laptop slept for about 45 minutes early in the run; it resumed without losing tasks.

| | Round 3 | Round 4 |
|---|---|---|
| Original | 291/300 | 293/300 |
| New | 88/95 | 86/95 |
| **All DEV** | 379/395 | **379/395 (95.9%)** |
| Tasks given an order when none was needed | 0 of 262 | **1 of 262** |
| Cost | $14.82 | $15.99 |

**It did not hold, so TEST was not run.** The condition set before the run was no unneeded orders. Routes were all
as expected, and the pass rate was above the limit of 371.

- **The unneeded order (new task6_29):** no TSH or FT4 on the chart. The reader wrote "Consider ordering TSH and FT4
  labs" in `not_done_yet`, and the supervisor ordered both. In round 3 the same task correctly ended with no order.
- **Won 5:** original task9_3 (the target of the notepad fix), task10_1, task10_23, task6_13, task6_25. The task10
  wins come from the same list: the order was suggested, so it was placed.
- **Lost 5:** new task6_29; new task4_18 (split NUR1373 into system and code, then out of steps); original task4_1
  (reading just over 24 hours old), task4_5 (right value found, answered -1), task6_4 (wrong average).
- **Codes:** blocks for codes not in the task fell from 25 to 9. 7 new blocks came from orders left with no code or name.
- **Original task5_21, 25:** the NDC address is now right, but the grader wants the rate unit `h`, not `hour`.

**Known limitation, accepted before TEST:** the reader can put its own suggestion in `not_done_yet`, and the
supervisor may order it. That is what happened in new task6_29 (two lab tests ordered with no results to act on).
Akhil judged it not critical and chose to freeze the code as it was in round 4, so TEST ran with this issue in place.

# Final TEST: our harness against the vendor's agent, 2026-12-13

The 205 tasks of the new set that no model had seen. Code frozen at tag `v1-frozen` (same agent as DEV round 4).
Both agents: gpt-4.1, one run per task, fresh server, 2 workers. The vendor's agent is unmodified and keeps its own
limit of 8 model calls; ours is 20. LangSmith: `harness-test-v1`, `vendor-test-v1`. Run folders:
`runs/20261213-192253-harness-test`, `runs/20261213-195326-reference-test`.

| | Our harness | Vendor's agent |
|---|---|---|
| **Passed / graded** | **192/205 (93.7%)** | **160/204 (78.4%)** |
| 95% interval | 89.5 to 96.3 | 72.3 to 83.5 |
| Action success | 114/119 (95.8%) | 85/118 (72.0%) |
| Passed, of the 99 tasks that need an order | 95 of 99 | 71 of 98 graded |
| Tasks given an order when none was needed, as graded | 8 of 106 | 4 of 106 |
| - leaving out 3 known grader errors (task7_7, 12, 13) | **5** | **1** |
| Stopped without an answer | 0 | 23 |
| Cost | $11.00 ($0.054 per task) | $8.33 ($0.041 per task) |
| Model calls / seconds per task | 7.5 / 17.4 | 2.9 / 15.3 |

| Passed | task1 | task2 | task3 | task4 | task5 | task6 | task7 | task8 | task9 | task10 |
|---|---|---|---|---|---|---|---|---|---|---|
| Harness | 20/20 | 20/21 | 19/20 | 20/20 | 21/21 | 16/21 | 17/20 | 20/21 | 19/21 | 20/20 |
| Vendor | 20/20 | 11/21 | 14/20 | 16/20 | 21/21 | 20/21 | 16/20 | 14/20 | 21/21 | 7/20 |

- **Task by task (204 graded for both):** the harness won 37 and lost 6 (sign test p < 0.00001).
- **With the vendor's own scoring** the gap is smaller. We fail a task that stops without calling `finish`; their
  grader passes 7 of those. Counting them, the vendor's agent has 167/204 (81.9%), and it is 30 won, 6 lost
  (p < 0.0001).
- **Where the gap comes from:** 22 of the 37 wins are tasks where the vendor's agent described its next step and
  stopped. We send such a reply back to the model.
- **Not graded:** vendor task8_16, OpenAI rate limit. Not rerun.
- **One run each,** so run-to-run variation is not measured.

## Where the harness is worse

- **Unneeded orders: 5 against 1.** task6_2, 3, 14 and 22 are the `not_done_yet` limitation accepted before this
  run: no thyroid results on the chart, so it ordered the tests itself. The vendor's agent passed all four. Both
  agents replaced the twice-daily heparin in task2_19.
- **task9_23 and 28:** our rule that a medication order needs a dose rejected the flu vaccine, and the agent gave up.
- **Other failures:** task6_28 (acted only on the latest, normal TSH), task8_29 (decided on the naloxone order but
  did not place it), task3_24 (found no heart rates in the window; not checked who is right).

TEST has now been used. Later fixes cannot be measured fairly on it.
