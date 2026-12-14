"""Kill a run with SIGKILL at every moment, resume it, and look at what reached the server."""

import json
import multiprocessing
import os
import signal
from types import SimpleNamespace

import pytest
import requests

from eval import recording
from eval.trace import Trace
from harness.run import run_harness
from tests.conftest import FINISH, ORDER, TASK
from tests.test_harness import NOTES, ROUTE_CHART, decide, request

MOMENTS = 20  # every model call, order sent and trace line in the run below

# Each run gets its own process. Not "fork": copying a process that has threads crashes on macOS.
PROCESSES = multiprocessing.get_context("forkserver")
PROCESSES.set_forkserver_preload(["tests.test_resume"])


def fake_model(**kwargs):
    """Replies by looking at the conversation, because a resumed run starts in the middle."""
    tools, last = {t["name"] for t in kwargs["tools"]}, json.dumps(kwargs["input"][-1])
    if "route" in tools:
        return ROUTE_CHART
    if "write_notepad" in tools:
        return NOTES
    if "decide" in tools:
        return decide(True)
    if "request_order" in tools:
        return request() if "Decision recorded" in last else FINISH
    return ORDER


def placed(folder):
    """What is on the fake server: a file, so it outlives the killed process as the real server does."""
    path = folder / "server.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def child(folder, moments_left, resume):
    """Runs in its own process, so it can replace things for good."""

    def moment():
        nonlocal moments_left
        moments_left -= 1
        if moments_left == 0:
            os.kill(os.getpid(), signal.SIGKILL)

    def create(**kwargs):
        moment()
        return fake_model(**kwargs)

    def answer(body):
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: body)

    def post(url, **kwargs):
        order = {**kwargs["json"], "id": "9"}
        with (folder / "server.jsonl").open("a") as file:
            file.write(json.dumps(order) + "\n")
        moment()
        return answer(order)

    add = Trace.add
    Trace.add = lambda *args, **kwargs: (add(*args, **kwargs), moment())
    recording.openai_client = lambda: SimpleNamespace(responses=SimpleNamespace(create=create))
    requests.post = post
    requests.get = lambda url, **kwargs: answer({"entry": [{"resource": order} for order in placed(folder)]})
    status, _ = run_harness(TASK, Trace(folder / "trace.jsonl", resume=resume))
    assert status == "finished"


def run_until(folder, moment=0, resume=False):
    """Run the task, killed at this moment (0: never). Returns the exit code: 0 finished, -9 killed."""
    process = PROCESSES.Process(target=child, args=(folder, moment, resume))
    process.start()
    process.join()
    return process.exitcode


@pytest.mark.parametrize("moment", range(1, MOMENTS + 1))
def test_a_killed_run_resumes_and_places_the_order_once(tmp_path, moment):
    assert run_until(tmp_path, moment) == -signal.SIGKILL
    assert run_until(tmp_path, resume=True) == 0
    assert len(placed(tmp_path)) == 1


def test_every_moment_of_the_run_is_covered(tmp_path):
    assert run_until(tmp_path, MOMENTS + 1) == 0


def test_resume_does_not_repeat_finished_steps(tmp_path):
    run_until(tmp_path, 10)
    before = (tmp_path / "trace.jsonl").read_text()
    run_until(tmp_path, resume=True)
    events = [json.loads(line) for line in (tmp_path / "trace.jsonl").read_text().splitlines()]
    assert (tmp_path / "trace.jsonl").read_text().startswith(before)
    assert sum(e["event"] == "route" for e in events) == 1


def test_a_resumed_trace_keeps_orders_and_tokens_and_drops_a_half_written_line(run_script, tmp_path):
    record, _ = run_script(ROUTE_CHART, NOTES, decide(True), request(), ORDER, FINISH, agent=run_harness)
    path = tmp_path / "trace.jsonl"
    path.write_text(path.read_text() + '{"event": "mod')
    trace = Trace(path, resume=True)
    assert ([o["id"] for o in trace.orders], trace.steps, trace.tokens) == (["99"], record["steps"], record["tokens"])
    assert "mod\n" not in path.read_text() and path.read_text().endswith("\n")
