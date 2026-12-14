# Results

All runs use `gpt-4.1` at temperature 0, with a fresh FHIR server per run.

## How tasks are split and scored

- MedAgentBench v2 has two sets of 300 tasks: *original* and *new*. **Dev** is all 300 original and 95 new tasks.
  **Test** is the other 205 new tasks, which no model saw until the final run.
- An API or server failure is not graded. Only a finished task can pass.
- An agent that does nothing passes 39% of the new set, so *action success* counts only the tasks it fails.

## Final test

Code frozen first (tag `v1-frozen`). One run each, on the same 205 tasks.

| | Harness | Benchmark's agent |
|---|---|---|
| **Passed** | **192/205 (93.7%)** | **160/204 (78.4%)** |
| 95% interval | 89.5 to 96.3 | 72.3 to 83.5 |
| Action success | 114/119 (95.8%) | 85/118 (72.0%) |
| Given an order when none was needed | 8 of 106 | 4 of 106 |
| - without 3 known grader errors | **5** | **1** |
| Cost | $11.00 | $8.33 |
| Model calls / seconds per task | 7.5 / 17.4 | 2.9 / 15.3 |

| Task type | Harness | Benchmark's agent |
|---|---|---|
| 1. CT follow-up | 20/20 | 20/20 |
| 2. Exactly one blood thinner order | 20/21 | 11/21 |
| 3. Average heart rate | 19/20 | 14/20 |
| 4. Urinary catheter removal | 20/20 | 16/20 |
| 5. Kidney mass follow-up | 21/21 | 21/21 |
| 6. Thyroid protocol | **16/21** | 20/21 |
| 7. Prolonged QTc | 17/20 | 16/20 |
| 8. Naloxone with opioids | 20/21 | 14/20 |
| 9. Flu vaccine | 19/21 | 21/21 |
| 10. COVID booster | 20/20 | 7/20 |

- **Task by task:** the harness won 37 and lost 6 (sign test, p < 0.00001).
- **By the benchmark's own scoring** its agent gets 167/204 (81.9%), because its grader passes 7 tasks where the
  agent stopped without a final answer. The harness then wins 30 and loses 6 (p < 0.0001).
- **Different limits:** the benchmark's agent has 8 model calls per task and the harness 20. It never ran out here.
- **Not graded:** one task for the benchmark's agent, because of an OpenAI rate limit.

### The harness's 13 failures

| Tasks | Cause |
|---|---|
| 4 thyroid | No results on the chart, so it ordered the tests itself. Seen once in dev and accepted before the test |
| 3 QTc | The grader disagrees with the chart |
| 2 flu vaccine | Our rule that a drug order needs a dose blocked the order, and the agent gave up |
| 1 blood thinner | Replaced a twice-daily order with the three-times-daily one in the task |
| 1 thyroid | Acted on the latest result, which was normal. The grader counts older high ones |
| 1 naloxone | Decided an order was needed, then did not place it |
| 1 heart rate | Found no readings in the time window. Not checked who is right |

## Development rounds

The same 395 dev tasks each time. These scores are flattering, because the fixes came from these tasks.

| Round | What changed | Passed | Unneeded orders | Cost |
|---|---|---|---|---|
| 1 | First full run | 324/391 (82.9%) | 0 of 262 | $19.51 |
| 2 | Added the router | 349/391 (89.3%) | 0 of 262 | $21.00 |
| 3 | Router judges only what the task asks for | 379/395 (95.9%) | 0 of 262 | $14.82 |
| 4 | Notepad separates facts from orders still needed | 379/395 (95.9%) | 1 of 262 | $15.99 |

Round 4 fixed a low potassium that had gone untreated, and caused the unneeded thyroid tests.

## Does each part help?

The same 90 dev tasks, before the four rounds above.

| | Passed |
|---|---|
| Plain loop | 66 |
| Plain loop with error recovery and nudges | 72 |
| Full harness | 77 |

The full harness beats the plain loop (won 15, lost 4, p = 0.02). Against the loop with recovery the difference is
not clear (won 10, lost 5, p = 0.30).

## Known grader problems

- **Task 7 (QTc):** disagrees with the chart on 4 of its 30 tasks, and expects a fifth to stop a drug that is not
  on the chart.
- **Task 10 (COVID):** misses an active vaccine record in one task.
