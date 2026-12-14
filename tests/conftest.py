"""A fake model and a fake FHIR server, so tests need no network."""

import json
from types import SimpleNamespace

import httpx
import openai
import pytest
from openai.types.responses import ResponseFunctionToolCall, ResponseOutputMessage

from eval import agents, recording, run

TASK = {"id": "task1_1", "instruction": "Check patient S1234567. The code is AB-c.", "context": "", "eval_MRN": "S1234567"}


class Usage(SimpleNamespace):
    def to_dict(self):
        return {"input_tokens": self.input_tokens, "output_tokens": self.output_tokens,
                "input_tokens_details": vars(self.input_tokens_details)}


def reply(item):
    details = SimpleNamespace(cached_tokens=40)
    usage = Usage(input_tokens=100, output_tokens=10, input_tokens_details=details)
    return SimpleNamespace(output=[item], usage=usage)


def say(text):
    content = [{"type": "output_text", "text": text, "annotations": []}]
    return reply(ResponseOutputMessage(id="m", type="message", role="assistant", status="completed", content=content))


def call(tool, /, **args):
    return reply(ResponseFunctionToolCall(type="function_call", call_id="c", name=tool, arguments=json.dumps(args)))


def api_error(status, kind):
    response = httpx.Response(status, request=httpx.Request("POST", "http://fake"))
    return kind("boom", response=response, body=None)


RATE_LIMIT = api_error(429, openai.RateLimitError)
BAD_KEY = api_error(401, openai.AuthenticationError)
FINISH = call("finish", value=[1])
ORDER_ARGS = dict(
    resourceType="ServiceRequest",
    code={"coding": [{"system": "s", "code": "AB-c", "display": "d"}]}, authoredOn="2023-01-01",
    status="active", intent="order", priority="stat", subject={"reference": "Patient/S1234567"},
    note={"text": "n"}, occurrenceDateTime="2023-01-01",
)
ORDER = call("fhir_service_request_create", **ORDER_ARGS)


@pytest.fixture
def run_script(monkeypatch, tmp_path):
    """Run an agent against a scripted list of model replies and errors."""
    monkeypatch.setenv("OPENAI_API_KEY", "fake")
    monkeypatch.setattr(recording.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(run, "label", lambda *a: {"do_nothing_passes": True, "needs_order": False})
    monkeypatch.setattr(run, "delete_order", lambda order: None)
    monkeypatch.setattr(run, "grade", lambda *a: True)  # a grader that would pass anything

    def fake_post(url, **kwargs):
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"resourceType": "ServiceRequest", "id": "99"})

    def fake_get(url, **kwargs):
        bundle = {"resourceType": "Bundle", "entry": [{"resource": r} for r in go.record]}
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: bundle)

    monkeypatch.setattr("requests.post", fake_post)
    monkeypatch.setattr("requests.get", fake_get)

    def go(*script, agent=agents.reference):
        script = list(script)
        go.inputs = []

        def create(**kwargs):
            go.inputs.append(kwargs)
            item = script.pop(0)
            if isinstance(item, Exception):
                raise item
            return item

        client = SimpleNamespace(responses=SimpleNamespace(create=create))
        monkeypatch.setattr(recording, "openai_client", lambda: client)
        path = tmp_path / "trace.jsonl"
        record = run.run_task(agent, "new", TASK, path)
        return record, [json.loads(line) for line in path.read_text().splitlines()]

    go.record = []  # what the fake FHIR server returns for any search
    return go
