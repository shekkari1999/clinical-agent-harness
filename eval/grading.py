"""Task sets and their graders."""

import json
import random
import time
from pathlib import Path

import requests

from eval.server import API_BASE
from eval.vendor import TASK_DIR, TaskResult, new_refsol, refsol

send_get_request = refsol.send_get_request


def get_with_retry(url, params=None, headers=None):
    """Their helper hides HTTP errors. Retry, then raise the real one. Grading only reads."""
    for attempt in range(5):
        response = send_get_request(url, params, headers)
        if "data" in response:
            return response
        time.sleep(2**attempt)
    raise requests.ConnectionError(response["error"])


refsol.send_get_request = new_refsol.send_get_request = get_with_retry

# order_types: task types that can call for a write. The rest only ask a question.
TASK_SETS = {
    "original": {
        "file": TASK_DIR / "test_data_v2.json",
        "grader": refsol,
        "order_types": {"task3", "task5", "task8", "task9", "task10"},
    },
    "new": {
        "file": TASK_DIR / "new_patient_tasks.json",
        "grader": new_refsol,
        "order_types": {f"task{i}" for i in range(1, 11)} - {"task3"},
    },
}
SMOKE_IDS = ["task1_1", "task3_1", "task4_1", "task7_1", "task10_2"]  # from the new set


def load_tasks(task_set, ids=None):
    tasks = json.loads(TASK_SETS[task_set]["file"].read_text())
    return [t for t in tasks if ids is None or t["id"] in ids]


def sample_ids(number=1, per_type=3):
    """Sample 1, 2, ...: the same random new tasks every time, a few of each type. Samples never
    share a task with each other or with the smoke tasks."""
    used = set(SMOKE_IDS)
    for earlier in range(1, number):
        used.update(sample_ids(earlier, per_type))
    by_type = {}
    for task in load_tasks("new"):
        if task["id"] not in used:
            by_type.setdefault(task_type(task), []).append(task["id"])
    rng = random.Random(number - 1)
    return [task_id for ids in by_type.values() for task_id in rng.sample(ids, per_type)]


def split_ids(name):
    """The dev or test split, as {"original/task1_1", "new/task1_1", ...}."""
    return set((Path(__file__).parent / "splits" / f"{name}.txt").read_text().split())


def task_type(task):
    return task["id"].split("_")[0]


def grade(task_set, task, result):
    grader = getattr(TASK_SETS[task_set]["grader"], task_type(task))
    return bool(grader(task, result, API_BASE))


def label(task_set, task):
    """What the chart calls for, worked out by grading an agent that does nothing."""
    passes = grade(task_set, task, TaskResult(result="[]", history=[]))
    can_need_order = task_type(task) in TASK_SETS[task_set]["order_types"]
    return {"do_nothing_passes": passes, "needs_order": can_need_order and not passes}
