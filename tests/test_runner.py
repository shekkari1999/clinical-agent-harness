"""Failure handling in the runner, tested on the reference agent."""

import contextlib
from types import SimpleNamespace

import pytest

from eval import agents, grading, recording, run
from eval.report import metrics
from tests.conftest import BAD_KEY, FINISH, ORDER, RATE_LIMIT, call, say


def test_finished_task_is_graded(run_script):
    record, events = run_script(FINISH)
    assert (record["status"], record["passed"]) == ("finished", True)
    assert record["tokens"] == {"input": 100, "cached": 40, "output": 10}
    assert [e["event"] for e in events] == ["task", "model", "tool", "result"]


def test_api_error_is_retried_and_logged(run_script):
    record, events = run_script(RATE_LIMIT, FINISH)
    assert (record["status"], record["passed"], record["api_errors"]) == ("finished", True, 1)
    assert events[1]["event"] == "api_error"


@pytest.mark.parametrize("errors", [[RATE_LIMIT] * recording.MAX_ATTEMPTS, [BAD_KEY]])
def test_lasting_api_error_is_never_graded(run_script, errors):
    record, _ = run_script(*errors)
    assert (record["status"], record["grader_pass"], record["passed"]) == ("api_error", None, False)
    assert metrics([record], "new")["Overall pass rate"][0] is None  # left out, not scored 0


def test_tool_error_is_a_crash_not_a_pass(run_script):
    record, events = run_script(call("calculator", expression="max([1, 2])"))
    assert (record["status"], record["passed"]) == ("crash", False)
    assert any("max" in e.get("message", "") for e in events if e["event"] == "error")


def test_message_without_tool_call_is_an_early_stop(run_script):
    record, _ = run_script(say("Next I will order it."))
    assert (record["status"], record["passed"]) == ("early_stop", False)


def test_running_out_of_steps(run_script):
    record, _ = run_script(*[call("calculator", expression="1 + 1")] * agents.MAX_STEPS)
    assert (record["status"], record["passed"]) == ("step_limit", False)


def test_unneeded_order_counts_as_wrong(run_script):
    record, events = run_script(ORDER, FINISH)
    assert record["orders"] == 1
    assert events[-1]["orders"][0]["id"] == "99"
    assert metrics([record], "new")["- wrong orders placed in total"][0] == 1


def test_grader_retries_fhir_errors(monkeypatch):
    responses = [{"error": "500"}, {"data": "{}"}]
    monkeypatch.setattr(grading.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(grading, "send_get_request", lambda *a: responses.pop(0))
    assert grading.refsol.send_get_request("http://fake") == {"data": "{}"}


def test_sample_is_fixed_and_leaves_out_smoke_tasks():
    ids = grading.sample_ids()
    assert ids == grading.sample_ids()
    assert len(set(ids)) == 30
    assert not set(ids) & set(grading.SMOKE_IDS)


def test_samples_never_overlap():
    first, second, third = (set(grading.sample_ids(n)) for n in (1, 2, 3))
    assert len(first | second | third) == 90


def test_dev_and_test_splits():
    dev, test = grading.split_ids("dev"), grading.split_ids("test")
    assert (len(dev), len(test), len(dev & test)) == (395, 205, 0)
    used = {f"new/{i}" for i in [*grading.SMOKE_IDS, *(i for n in (1, 2, 3) for i in grading.sample_ids(n))]}
    assert used < dev  # nothing we have already looked at is in the test set


@pytest.mark.parametrize("size, count", [("--dev", 395), ("--test", 205), ("--full", 0), ("--sample=3", 30), ("--sample=4", 0),
                                         ("--dev --only=original/task8", 30), ("--full --only=original/task8", 0)])  # fmt: skip
def test_only_the_test_flag_can_run_test_tasks(monkeypatch, tmp_path, size, count):
    started = []
    monkeypatch.setattr(run, "ROOT", tmp_path)
    monkeypatch.setenv("LANGSMITH_TRACING_V2", "false")  # main() sets it; this restores it afterwards
    monkeypatch.setattr(run, "run_once", lambda agent, task_set, tasks, *rest: started.extend(tasks))
    monkeypatch.setattr(run, "summarize", lambda out: "")
    monkeypatch.setattr("sys.argv", ["run", "harness", *size.split(), "--repeats=1"])
    if count:
        run.main()
    else:
        with pytest.raises(SystemExit):
            run.main()
    assert len(started) == count


def test_trace_name_says_which_set_the_task_is_from(monkeypatch):
    names = []

    @contextlib.contextmanager
    def fake_trace(name, **kwargs):
        names.append(name)
        yield SimpleNamespace(end=lambda outputs: None)

    monkeypatch.setattr(run.langsmith, "trace", fake_trace)
    monkeypatch.setattr(run, "run_task", lambda *args: {})
    path = run.ROOT / "runs" / "x" / "original" / "run1" / "traces" / "task3_1.jsonl"
    run.run_task_traced(None, "original", {"id": "task3_1", "instruction": ""}, path)
    assert names == ["original/task3_1"]
