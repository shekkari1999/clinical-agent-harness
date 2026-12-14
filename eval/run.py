"""Run one agent on the benchmark. Every run gets a fresh FHIR server.

  uv run python -m eval.run harness --smoke                       # 5 tasks
  uv run python -m eval.run harness --dev                         # the 395 dev tasks
  uv run python -m eval.run harness --dev --only original/task8   # one task type
  uv run python -m eval.run harness --dev --no-check              # without one part of the harness
  uv run python -m eval.run harness --dev --model gpt-6-luna      # another model
  uv run python -m eval.run reference --test                      # the 205 held-out test tasks

Agents: do_nothing; reference (the benchmark's own); loop (a plain tool loop); harness (ours).
All but do_nothing call a paid model.
"""

import argparse
import dataclasses
import functools
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import langsmith
import requests
from langsmith.run_trees import get_cached_client
from tqdm import tqdm

from eval.agents import AGENTS
from eval.grading import SMOKE_IDS, TASK_SETS, grade, label, load_tasks, split_ids, task_type
from eval.models import MODELS
from eval.report import summarize
from eval.server import delete_order, fresh_server
from eval.trace import Trace
from eval.vendor import MODEL, PROMPT, ROOT
from harness.core import Flags
from harness.run import ask_in_terminal


def run_task(agent, task_set, task, trace_path):
    trace = Trace(trace_path)
    trace.add("task", task_set=task_set, **task)
    record = {"id": task["id"], "type": task_type(task), "grader_pass": None}
    try:
        record.update(label(task_set, task))
        start = time.time()
        status, result = agent(task, trace)
        record["seconds"] = time.time() - start
        record["answer"] = result.result
        status = trace.infra_failure or status
    except Exception as error:  # a bug in our code or a dead server, not the agent's fault
        trace.add("error", message=repr(error))
        status, result = "runner_error", None

    # An API or server failure says nothing about the agent, so it is never graded.
    if status in ("finished", "early_stop", "step_limit", "crash"):
        try:
            record["grader_pass"] = grade(task_set, task, result)
        except Exception as error:
            trace.add("error", message=f"grader: {error!r}")
            if status == "finished":
                status = "grader_error"

    record.update(
        status=status,
        # Only a finished task can pass: crashing is not the same as deciding to do nothing.
        passed=status == "finished" and record["grader_pass"],
        orders=len(trace.orders),
        steps=trace.steps,
        tokens=trace.tokens,
        api_errors=trace.api_errors,
        fhir_errors=trace.fhir_errors,
    )
    # Another task may be about the same patient, so this task's orders must not outlive it.
    for order in trace.orders:
        try:
            delete_order(order)
        except requests.RequestException as error:
            trace.add("error", message=f"could not delete {order['id']}: {error!r}")
    trace.add("result", orders=trace.orders, **{k: v for k, v in record.items() if k != "orders"})
    trace.close()
    return record


def run_task_traced(agent, task_set, task, trace_path):
    """One LangSmith trace per task, for every agent. Without --langsmith this only calls run_task."""
    info = {"task_set": task_set, "run": str(trace_path.parent.parent.relative_to(ROOT / "runs"))}
    name = f"{task_set}/{task['id']}"  # ids repeat across the two sets
    with langsmith.trace(name, inputs={"instruction": task["instruction"]}, metadata=info) as root:
        record = run_task(agent, task_set, task, trace_path)
        root.end(outputs=record)
    return record


def run_once(agent, task_set, tasks, run_dir, workers):
    with fresh_server(), ThreadPoolExecutor(workers) as pool:
        jobs = [
            pool.submit(run_task_traced, agent, task_set, t, run_dir / "traces" / f"{t['id']}.jsonl")
            for t in tasks
        ]
        records = [job.result() for job in tqdm(jobs, desc=f"{run_dir.parent.name} {run_dir.name}")]
    lines = [json.dumps(r) for r in records]
    (run_dir / "results.jsonl").write_text("\n".join(lines) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("agent", choices=AGENTS)
    size = parser.add_mutually_exclusive_group(required=True)
    size.add_argument("--smoke", action="store_true", help="5 tasks")
    size.add_argument("--dev", action="store_true", help="the 395 dev tasks")
    size.add_argument("--test", action="store_true", help="the 205 test tasks: final runs only, never for tuning")
    parser.add_argument("--only", metavar="SET/TYPE", help="with --dev: one task type, such as original/task8")
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--langsmith", action="store_true", help="send traces, chart data included, to LangSmith")
    parser.add_argument("--approve", action="store_true", help="harness asks you before each order; 1 worker")
    parser.add_argument("--model", choices=MODELS, default=MODEL, help="for harness and loop")
    parser.add_argument("--thinking", action="store_true", help="let a newer model think before it answers")
    flags = [field.name for field in dataclasses.fields(Flags)]
    for flag in flags:
        parser.add_argument(f"--no-{flag}", action="store_true", help=f"harness without its {flag}")
    args = parser.parse_args()
    off = [f for f in flags if getattr(args, f"no_{f}")]
    if (off or args.approve) and args.agent != "harness":
        parser.error("--approve and the --no-... flags only apply to the harness")
    if args.model != MODEL and args.agent not in ("harness", "loop"):
        parser.error("--model only applies to harness and loop")
    agent, name = AGENTS[args.agent], "-".join([args.agent, *(f"no_{f}" for f in off)])
    if args.model != MODEL:
        agent, name = functools.partial(agent, model=args.model, thinking=args.thinking), f"{name}-{args.model}"
    elif args.thinking:
        parser.error(f"{MODEL} cannot think; choose another --model")
    if args.thinking:
        name += "-thinking"
    if args.agent == "harness":
        agent = functools.partial(agent, flags=Flags(**{f: False for f in off}))
    if args.approve:
        agent, args.workers = functools.partial(agent, approve=ask_in_terminal), 1  # one question at a time
    if args.only and not args.dev:
        parser.error("--only needs --dev")
    if args.langsmith and not os.environ.get("LANGSMITH_API_KEY"):
        parser.error("--langsmith needs LANGSMITH_API_KEY in .env at the project root")
    # Set both ways, so a stray environment variable cannot turn it on. _V2 overrides the others.
    os.environ["LANGSMITH_TRACING_V2"] = str(args.langsmith).lower()
    os.environ.setdefault("LANGSMITH_PROJECT", "clinical-agent-harness")

    size_name = "smoke" if args.smoke else "dev" if args.dev else "test"
    chosen = {f"new/{i}" for i in SMOKE_IDS} if args.smoke else split_ids(size_name)
    runs = {}
    for task_set in TASK_SETS:
        tasks = [t for t in load_tasks(task_set) if f"{task_set}/{t['id']}" in chosen]
        if args.only:
            tasks = [t for t in tasks if f"{task_set}/{task_type(t)}" == args.only]
        if tasks:
            runs[task_set] = tasks
    if not runs:
        parser.error(f"no dev tasks of type {args.only}")

    out = ROOT / "runs" / f"{time.strftime('%Y%m%d-%H%M%S')}-{name}-{size_name}"
    out.mkdir(parents=True)
    config = {**vars(args), "prompt": Path(PROMPT).name}
    (out / "config.json").write_text(json.dumps(config, indent=2))

    for task_set, tasks in runs.items():
        for i in range(1, args.repeats + 1):
            run_once(agent, task_set, tasks, out / task_set / f"run{i}", args.workers)

    if args.langsmith:
        get_cached_client().flush()  # send what is still queued
    summary = summarize(out)
    (out / "summary.md").write_text(summary)
    print(f"\n{summary}\nSaved to {out}")


if __name__ == "__main__":
    main()
