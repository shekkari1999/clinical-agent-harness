"""Agents under test. An agent is a function: (task, trace) -> (status, TaskResult).

status is one of:
  finished    the agent gave a final answer
  early_stop  the agent stopped without giving one
  step_limit  the agent ran out of steps
  crash       the agent's own code or a tool call raised
"""

import functools
import threading
import time

import openai
import requests

from eval.server import API_BASE
from eval.vendor import VENDOR, MedAgentBenchWrapper, TaskResult, medagent

MODEL = "gpt-4.1"
PROMPT = VENDOR / "src/prompts/new_system.txt"
MAX_STEPS = 8
MAX_ATTEMPTS = 5
WRITE_TOOLS = {
    "fhir_vitals_create",
    "fhir_medication_request_create",
    "fhir_service_request_create",
}


def do_nothing(task, trace):
    return "finished", TaskResult(result="[]", history=[])


def reference(task, trace):
    """Their MedAgent, unmodified. We only swap in a recording client and recording tools."""
    agent = medagent.MedAgent(PROMPT.read_text(), model=MODEL, fhir_api_base=API_BASE)
    agent.client = RecordingClient(trace)
    for tool in agent.tools:
        tool.process = record_tool(tool, trace)

    current.trace = trace
    result, steps = MedAgentBenchWrapper(agent).run(task, max_steps=MAX_STEPS, verbose=False)
    return get_status(steps, trace), result


def get_status(steps, trace):
    if not steps or steps[-1]["type"] != "finish":
        return "crash"  # their loop swallowed an exception
    if any(s["type"] == "tool_call" and s["name"] == "finish" for s in steps):
        return "finished"
    # Their loop adds an empty "finish" both when it runs out of steps and when the model
    # replies without a tool call. Only in the first case is the step before it a tool output.
    ran_out = trace.steps == MAX_STEPS and steps[-2]["type"] == "tool_output"
    return "step_limit" if ran_out else "early_stop"


# Their loop catches every exception and only prints it. Send that print to the trace.
current = threading.local()
medagent.print = lambda *args: current.trace.add("error", message=" ".join(map(str, args)))


@functools.lru_cache
def openai_client():
    return openai.OpenAI(max_retries=0, timeout=120)  # we retry ourselves, so we can log it


class RecordingClient:
    """Stands in for OpenAI(): logs each model step, and logs and retries API errors."""

    def __init__(self, trace):
        self.trace = trace
        self.responses = self  # their code calls client.responses.create(...)

    def create(self, **kwargs):
        for attempt in range(1, MAX_ATTEMPTS + 1):
            start = time.time()
            try:
                response = openai_client().responses.create(**kwargs)
            except openai.APIError as error:
                self.trace.api_errors += 1
                self.trace.add("api_error", attempt=attempt, error=str(error))
                if attempt == MAX_ATTEMPTS or not is_transient(error):
                    self.trace.infra_failure = "api_error"
                    raise
                time.sleep(2**attempt)
            else:
                self.record(response, time.time() - start)
                return response

    def record(self, response, seconds):
        usage = response.usage
        self.trace.steps += 1
        self.trace.tokens["input"] += usage.input_tokens
        self.trace.tokens["cached"] += usage.input_tokens_details.cached_tokens
        self.trace.tokens["output"] += usage.output_tokens
        self.trace.add(
            "model",
            step=self.trace.steps,
            seconds=round(seconds, 2),
            output=[item.to_dict() for item in response.output],
            usage=usage.to_dict(),
        )


def is_transient(error):
    if getattr(error, "code", None) == "insufficient_quota":
        return False
    return isinstance(
        error, (openai.APIConnectionError, openai.RateLimitError, openai.InternalServerError)
    )


def record_tool(tool, trace):
    original = tool.process

    def process(args):
        call = {"name": tool.name, "arguments": args.model_dump()}
        try:
            response = original(args)
        except Exception as error:
            if isinstance(error, (requests.ConnectionError, requests.Timeout)):
                trace.infra_failure = "fhir_error"
            trace.add("tool", **call, error=repr(error))
            raise
        trace.add("tool", **call, response=response)
        if isinstance(response, dict) and response.get("resourceType") == "OperationOutcome":
            trace.fhir_errors += 1  # their tools hand these to the model unmarked
        if tool.name in WRITE_TOOLS:
            trace.orders.append({"id": response.get("id"), **call["arguments"]})
        return response

    return process


AGENTS = {"do_nothing": do_nothing, "reference": reference}
