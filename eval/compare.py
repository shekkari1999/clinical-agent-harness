"""Compare runs of the same tasks on quality, safety, cost and speed. The first is the one to beat.

  uv run python -m eval.compare runs/<first> runs/<second> ...
"""

import json
import sys
from pathlib import Path

from eval.report import UNGRADED, metrics

ROWS = ["Overall pass rate", "Action success", "- of those, tasks given a wrong order", "Cost per task",
        "Seconds per task", "Seconds per task, 95th percentile", "Steps per task"]  # fmt: skip


def load(run, task_set):
    path = Path(run) / task_set / "run1/results.jsonl"
    return {r["id"]: r for r in map(json.loads, path.read_text().splitlines())}


def won_and_lost(first, other):
    """Tasks only the other run passed, and tasks only the first passed. Ungraded tasks are left out."""
    both = [i for i in first if first[i]["status"] not in UNGRADED and other[i]["status"] not in UNGRADED]
    won = sum(other[i]["passed"] and not first[i]["passed"] for i in both)
    return won, sum(first[i]["passed"] and not other[i]["passed"] for i in both)


def compare(runs, task_set="new"):
    results = [load(run, task_set) for run in runs]
    if any(r.keys() != results[0].keys() for r in results):
        raise SystemExit("These runs are not on the same tasks")
    configs = [json.loads((Path(run) / "config.json").read_text()) for run in runs]
    table = [metrics(list(r.values()), task_set, c["model"]) for r, c in zip(results, configs)]
    lines = [f"| {' | '.join(['', *(c['agent'] + ', ' + c['model'] for c in configs)])} |", "|---" * (len(runs) + 1) + "|"]
    for name in ROWS:
        cells = [fmt.format(value) for value, fmt in (column[name] for column in table)]
        lines.append(f"| {' | '.join([name, *cells])} |")
    scores = ["{} / {}".format(*won_and_lost(results[0], r)) for r in results[1:]]
    return "\n".join([*lines, f"| {' | '.join(['Tasks won / lost against the first', '', *scores])} |"])


if __name__ == "__main__":
    print(compare(sys.argv[1:]))
