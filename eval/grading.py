"""Task sets and their graders."""

import json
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


def load_tasks(task_set):
    return json.loads(TASK_SETS[task_set]["file"].read_text())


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
