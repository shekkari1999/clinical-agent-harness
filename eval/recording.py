"""Recording wrappers: every model step, API error and tool call goes into the trace."""

import functools
import time

import openai
import requests
from langsmith import traceable
from langsmith.wrappers import wrap_openai

MAX_ATTEMPTS = 8  # about 3 minutes of waiting: rate limits are counted per minute
# Tool name -> the FHIR resource it creates.
WRITE_TOOLS = {
    "fhir_vitals_create": "Observation",
    "fhir_medication_request_create": "MedicationRequest",
    "fhir_service_request_create": "ServiceRequest",
}


@functools.lru_cache
def openai_client():
    client = openai.OpenAI(max_retries=0, timeout=120)  # we retry ourselves, so we can log it
    return wrap_openai(client)  # does nothing unless --langsmith is on


class RecordingClient:
    """Stands in for OpenAI(): logs each model step, and logs and retries API errors."""

    def __init__(self, trace, role="agent"):
        self.trace = trace
        self.role = role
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
                time.sleep(min(2**attempt, 60))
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
            role=self.role,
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
    original = traceable(tool.process, name=tool.name, run_type="tool")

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
