"""Kill a run with SIGKILL at every moment, resume it, and look at what reached the server."""

import json
import os
import signal
from types import SimpleNamespace

import pytest

from eval import recording
from eval.trace import Trace
from harness.run import run_harness
from tests.conftest import FINISH, ORDER, TASK
from tests.test_harness import NOTES, ROUTE_CHART, decide, request

MOMENTS = 20  # every model call, order sent and trace line in the run below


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


@pytest.fixture
def run_until(monkeypatch, tmp_path):
    """Run the task in a child process that kills itself at moment n. Returns its exit signal, 0 if it finished."""
    server = tmp_path / "server.jsonl"  # outlives the killed process, as the real server does
    server.touch()

    def child(n, resume):
        def moment():
            nonlocal n
            n -= 1
            if n == 0:
                os.kill(os.getpid(), signal.SIGKILL)

        def create(**kwargs):
            moment()
            return fake_model(**kwargs)

        def post(url, json=None, **kwargs):
            with server.open("a") as file:
                file.write(dumps({**json, "id": "9"}) + "\n")
            moment()
            return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {**json, "id": "9"})

        def get(url, **kwargs):
            bundle = {"entry": [{"resource": order} for order in placed()]}
            return SimpleNamespace(raise_for_status=lambda: None, json=lambda: bundle)

        add = Trace.add
        monkeypatch.setattr(Trace, "add", lambda *args, **kwargs: (add(*args, **kwargs), moment()))
        client = SimpleNamespace(responses=SimpleNamespace(create=create))
        monkeypatch.setattr(recording, "openai_client", lambda: client)
        monkeypatch.setattr("requests.post", post)
        monkeypatch.setattr("requests.get", get)
        status, _ = run_harness(TASK, Trace(tmp_path / "trace.jsonl", resume=resume))
        return 0 if status == "finished" else 1

    dumps = json.dumps

    def placed():
        return [json.loads(line) for line in server.read_text().splitlines()]

    def go(n=0, resume=False):
        pid = os.fork()
        if pid == 0:
            code = 2
            try:
                code = child(n, resume)
            finally:
                os._exit(code)
        return os.waitpid(pid, 0)[1]

    go.placed = placed
    return go


@pytest.mark.parametrize("moment", range(1, MOMENTS + 1))
def test_a_killed_run_resumes_and_places_the_order_once(run_until, moment):
    assert run_until(moment) == signal.SIGKILL
    assert run_until(resume=True) == 0
    assert len(run_until.placed()) == 1


def test_every_moment_of_the_run_is_covered(run_until):
    assert run_until(MOMENTS + 1) == 0


def test_resume_does_not_repeat_finished_steps(run_until, tmp_path):
    run_until(10)
    before = (tmp_path / "trace.jsonl").read_text()
    run_until(resume=True)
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
