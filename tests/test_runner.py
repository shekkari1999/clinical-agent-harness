"""Failure handling, tested with a fake model and a fake grader. No network, no server."""

import json
from types import SimpleNamespace

import httpx
import openai
import pytest
from openai.types.responses import ResponseFunctionToolCall, ResponseOutputMessage

from eval import agents, grading, run
from eval.report import metrics

TASK = {"id": "task1_1", "instruction": "Do it", "context": "", "eval_MRN": "S1"}


class Usage(SimpleNamespace):
    def to_dict(self):
        return {"input_tokens": self.input_tokens, "output_tokens": self.output_tokens}


def reply(item):
    details = SimpleNamespace(cached_tokens=40)
    usage = Usage(input_tokens=100, output_tokens=10, input_tokens_details=details)
    return SimpleNamespace(output=[item], usage=usage)


def say(text):
    content = [{"type": "output_text", "text": text, "annotations": []}]
    return reply(ResponseOutputMessage(id="m", type="message", role="assistant", status="completed", content=content))


def call(name, **args):
    return reply(ResponseFunctionToolCall(type="function_call", call_id="c", name=name, arguments=json.dumps(args)))


def api_error(status, kind):
    response = httpx.Response(status, request=httpx.Request("POST", "http://fake"))
    return kind("boom", response=response, body=None)


RATE_LIMIT = api_error(429, openai.RateLimitError)
BAD_KEY = api_error(401, openai.AuthenticationError)
FINISH = call("finish", value=[1])
ORDER = call(
    "fhir_service_request_create", resourceType="ServiceRequest",
    code={"coding": [{"system": "s", "code": "c", "display": "d"}]}, authoredOn="2023-01-01",
    status="active", intent="order", priority="stat", subject={"reference": "Patient/S1"},
    note={"text": "n"}, occurrenceDateTime="2023-01-01",
)


@pytest.fixture
def run_script(monkeypatch, tmp_path):
    """Run the reference agent against a scripted list of model replies and errors."""
    monkeypatch.setenv("OPENAI_API_KEY", "fake")
    monkeypatch.setattr(agents.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(run, "label", lambda *a: {"do_nothing_passes": True, "needs_order": False})
    monkeypatch.setattr(run, "grade", lambda *a: True)  # a grader that would pass anything

    def fake_post(url, **kwargs):
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"id": "99"})

    monkeypatch.setattr("requests.post", fake_post)

    def go(*script):
        script = list(script)

        def create(**kwargs):
            item = script.pop(0)
            if isinstance(item, Exception):
                raise item
            return item

        client = SimpleNamespace(responses=SimpleNamespace(create=create))
        monkeypatch.setattr(agents, "openai_client", lambda: client)
        path = tmp_path / "trace.jsonl"
        record = run.run_task(agents.reference, "new", TASK, path)
        return record, [json.loads(line) for line in path.read_text().splitlines()]

    return go


def test_finished_task_is_graded(run_script):
    record, events = run_script(FINISH)
    assert (record["status"], record["passed"]) == ("finished", True)
    assert record["tokens"] == {"input": 100, "cached": 40, "output": 10}
    assert [e["event"] for e in events] == ["task", "model", "tool", "result"]


def test_api_error_is_retried_and_logged(run_script):
    record, events = run_script(RATE_LIMIT, FINISH)
    assert (record["status"], record["passed"], record["api_errors"]) == ("finished", True, 1)
    assert events[1]["event"] == "api_error"


@pytest.mark.parametrize("errors", [[RATE_LIMIT] * agents.MAX_ATTEMPTS, [BAD_KEY]])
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
