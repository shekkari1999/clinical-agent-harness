# Milestone 0: MedAgentBench v2 setup

Status (2026-12-12): done. FHIR server up, 5 tasks run and scored by their grader (3/5 passed).

Upstream: `github.com/ericoericochen/medagentbenchv2` at `46c93f39bd8679af35790eaaa5dd41bc067024a0`,
cloned to `vendor/medagentbenchv2` (gitignored, unmodified).

## Commands

Run from the project root (`clinical-agent-harness/`).

```bash
export ROOT="$PWD" R="$PWD/vendor/medagentbenchv2"

# 0. Clone (first time only)
git clone https://github.com/ericoericochen/medagentbenchv2 "$R"
git -C "$R" checkout 46c93f39bd8679af35790eaaa5dd41bc067024a0

# 1. FHIR server. Stays in the foreground, so use a separate terminal (set ROOT and R there too).
podman machine start
(cd "$R" && PATH="$ROOT/bin/shims:$PATH" ./bin/run_emr.sh)

# 2. Check it
curl -s -o /dev/null -w '%{http_code}\n' http://localhost:8080/fhir/metadata   # 200
curl -s 'http://localhost:8080/fhir/Patient?_count=2'

# 3. Backend
cd "$R/medagentbench_v2" && uv venv && uv sync

# 4. Agent, then grader (needs OPENAI_API_KEY=... in $R/medagentbench_v2/.env)
cd "$R/medagentbench_v2/scripts"
export PYTHONPATH="$R"
../.venv/bin/python collect_agent_responses.py \
  --output-dir ../eval_results/smoke5 \
  --tasks-path "$ROOT/eval/smoke_tasks_5.json" \
  --system-prompt ../src/prompts/new_system.txt \
  --num-workers 1
../.venv/bin/python calculate_evals.py --eval-dir ../eval_results/smoke5
```

Server data: HAPI FHIR 7.6.0 (FHIR R4), 695 Patients, 563,426 Observations, 124,969 Procedures,
74,821 Conditions, 21,991 MedicationRequests, 0 ServiceRequests. The image is 5 GB.

## Paths (under `vendor/medagentbenchv2/medagentbench_v2/`)

| What | Where |
|---|---|
| Scripts (README wrongly says `backend/scripts`) | `scripts/` |
| Agent loop, tools | `src/agent.py`, `src/tool/` |
| v2 grader, wired in by `src/evals.py` | `src/medagentbenchevals/new_refsol.py` |
| Original-task grader, **not wired in** | `src/medagentbenchevals/refsol.py` |
| Prompts | `src/prompts/` |
| Task files | `src/MedAgentBench/data/medagentbench/` |

`collect_agent_responses.py`: `--output-dir` (required), `--num-workers` (10),
`--system-prompt` (`system.txt`), `--tasks-path` (`new_patient_tasks.json`). No task limit flag, so
we pass a 5-task file.

`calculate_evals.py`: `--eval-dir` (default is the author's laptop path, always pass it),
`--system-prompt` (`new_system.txt`). Its task file is hardcoded to `new_patient_tasks.json`.
It needs an API key to be set, although it makes no model calls.

## Task files

**The README is wrong.** It says the new tasks are in `test_data_v2.json`; those are the originals.

| File | Tasks | Contents |
|---|---|---|
| `test_data_v2.json` | 300 (10 x 30) | Original MedAgentBench |
| `new_patient_tasks.json` | 300 (10 x 30) | New, harder v2-paper tasks |
| `test_data_v1.json` | 100 (10 x 10) | Earlier originals; 98 are identical in `test_data_v2.json` |
| `new_tasks.json` / `new_data_v1.json` | 10 / 20 | One-per-type templates / drafts (task11-30) |

"No-op passes" = new tasks passed by an agent that does nothing.

| Type | Original | New | No-op passes (new) |
|---|---|---|---|
| task1 | Find MRN by name and DOB | CT abdomen follow-up if > 12 months | 0/30 |
| task2 | Patient age | Exactly one DVT prophylaxis order | 2/30 |
| task3 | Record blood pressure | Average heart rate, 6 h and 12 h | 0/30 |
| task4 | Latest magnesium in 24 h | Urinary catheter > 48 h, order removal | 21/30 |
| task5 | Replace magnesium if low | Renal mass: CT + IR referral | 28/30 |
| task6 | Average glucose in 24 h | TSH/free T4 protocol | 27/30 |
| task7 | Latest glucose | Prolonged QTc: stop drugs, order ECG | 27/30 |
| task8 | Orthopedic referral | Naloxone with active opioids | 10/30 |
| task9 | Replace potassium if low, recheck | Influenza vaccine if > 365 days | 2/30 |
| task10 | Latest A1C, reorder if old | COVID booster if > 12 months | 1/30 |

IDs repeat across the two 300-task files (`task1_1` is in both), so always record which file was used.

Smoke subset, `eval/smoke_tasks_5.json`: task1_1, task3_1, task4_1, task10_2 (no-op fails these) and
task7_1 (no-op passes it).

## Model

`gpt-4.1`, temperature 0, OpenAI Responses API, max 8 steps. Hardcoded in
`scripts/collect_agent_responses.py:105`, `scripts/calculate_evals.py:43`, `scripts/run_memory.py:110`
and `src/server.py:15`; default in `src/agent.py:39`. Memory bullets use `o3-2025-04-16`
(`src/agent.py:270`), which this run does not touch.

## Smoke run result

3/5 passed, about 2 minutes with 1 worker. Output: `medagentbench_v2/eval_results/smoke5/` in the clone
(gitignored upstream). This proves the pipeline works; 5 tasks is too few to estimate accuracy.

| Task | Score | What happened |
|---|---|---|
| task1_1 | fail | Calculator crashed: the model called `max(...)`, which the tool does not define. Run ended, no order placed |
| task3_1 | pass | Returned [77.0, 77.0] |
| task4_1 | pass | Catheter in for 98 h, removal order created |
| task7_1 | pass | QTc 471 ms, correctly took no action (a do-nothing agent also passes) |
| task10_2 | fail | Model sent a message with no tool call, which ends the loop. No booster ordered |

Both failures saved `[]` and were logged as "Successfully processed".

## What broke, and the fix

1. **No Docker on this Mac.** Podman runs the image as is. `bin/shims/docker` forwards `docker` to
   `podman`, so `run_emr.sh` is unmodified.
2. **Calculator lacks common builtins** (`src/tool/calculator.py` only allows `sum`). Not fixed: upstream
   is left unmodified so the baseline stays theirs.
3. **`ModuleNotFoundError: medagentbench_v2`** from the collect script. Fix: `PYTHONPATH` = clone root.

## Know before trusting a score

- **A do-nothing agent scores 118/300 (39.3%)** on the new tasks. Report scores against that floor, and
  split tasks that need an action from those that do not.
- **API errors are graded as answers.** `run_iter` swallows exceptions, saves `[]` and logs
  "Successfully processed". With an invalid key, 5/5 calls returned 401 and the score was 20% (task7_1).
  Always check the log for `[ERROR]` and the result files for tool calls.
- **Writes persist.** The agent really POSTs to the server. The grader ignores records updated after
  2025-01-01, but a later agent run still sees them. Start a fresh container for clean runs.
- **The calculator tool uses `eval()`** on model output with restricted globals; not a real sandbox.
- **task1 uses the real clock** (`new_refsol.py:139`) instead of a task time, so its answers can drift.
- **The grader cannot score the original 300**: `evals.py` only imports `new_refsol`.

## Update, milestone 1: use the eval runner

The commands above run their scripts directly. For evals, use our runner (see `RESULTS.md`).

```bash
podman machine stop && podman machine set --memory 6144 && podman machine start   # once
podman build -t medagentbench-native fhir/ # once, after pulling their image with run_emr.sh
uv sync
uv run pytest
uv run python -m eval.run do_nothing         # 600 tasks x 3, free, about 3 minutes
uv run python -m eval.run reference --smoke  # 5 tasks x 3, about $0.40
```

- Port 8080 must be free: the runner starts and removes its own container, `medagent-eval`.
- **Why a native image:** their image is x86 only. Emulated on this Mac it took 6 minutes to boot, and
  Linux killed it for lack of memory 4 times in a 2 GB VM. `fhir/Containerfile` copies the same server,
  config and database onto the same Java version for ARM. It boots in about 20 seconds and the record
  counts match.
- The runner reads the API key from `vendor/medagentbenchv2/medagentbench_v2/.env`.
- **Server sizing:** VM 6 GB (was 2 GB; this Mac has 24 GB), CPUs left at 5 of 10, Java heap 3 GB (their
  script uses 1 GB). The do-nothing run was clean at 4, 8 and 16 workers, peaking at 1.1 GB. More than
  4 workers was no faster, so 4 is the default.
- **Undo the VM change:** `podman machine stop && podman machine set --memory 2048 && podman machine start`
- **Remove the images:** `podman rmi medagentbench-native medagentbench jyxsu6/medagentbench`

## LangSmith tracing (optional, off by default)

```bash
uv run python -m eval.run harness --smoke --langsmith
```

Needs `LANGSMITH_API_KEY` in `.env` at the project root (gitignored). On the EU server, also add
`LANGSMITH_ENDPOINT=https://eu.api.smith.langchain.com`.

- **This sends the benchmark's de-identified chart data, prompts and answers to LangSmith's servers.**
  Without the flag nothing is sent, even if a LangSmith variable is set in your shell.
- Traces go to the project `clinical-agent-harness`, one per task, named after the task. Each shows the
  graph steps, model calls with tokens, tool calls, the score, and the git commit.
- The JSONL traces in `runs/` are still written and are what scoring uses. If LangSmith is down, the run
  carries on.
