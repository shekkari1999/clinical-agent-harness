# Milestone 1: eval runner and baselines

## How it works

| File | Job |
|---|---|
| `eval/run.py` | Command line, the run loop, and the scoring rules |
| `eval/agents.py` | Do-nothing agent, and their agent with recording and API retries added |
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

- Tasks within a run share one server, and patients recur across task types, so an order from one task
  can be visible to a later one.
- Their task1 grader uses today's date, not a task date.
