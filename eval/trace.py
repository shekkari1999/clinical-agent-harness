"""One JSONL file per task. Each event is written as it happens, so a crash loses nothing."""

import json
import time

from eval.recording import WRITE_TOOLS


class Trace:
    def __init__(self, path, resume=False):
        """resume: carry on from the trace of a run that was killed, instead of starting over."""
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        # A kill can cut the last line short, so only whole lines are kept.
        lines = [x for x in path.read_text().splitlines(True) if x.endswith("\n")] if resume else []
        self.resumed = resume
        self.file = path.open("w")
        self.file.writelines(lines)
        self.file.flush()
        self.start = time.time()
        self.orders = []  # writes the FHIR server accepted
        self.steps = 0  # model calls that returned
        self.tokens = {"input": 0, "cached": 0, "written": 0, "output": 0}
        self.api_errors = 0  # every failed attempt, including ones a retry fixed
        self.fhir_errors = 0  # error responses from the FHIR server that the agent saw
        self.infra_failure = None  # "api_error" or "fhir_error": the task must not be graded
        for event in map(json.loads, lines):
            if event["event"] == "model":
                self.count(event["usage"])
            if event["event"] == "tool" and event["name"] in WRITE_TOOLS and "response" in event:
                self.orders.append({"id": event["response"].get("id"), **event["arguments"]})

    def count(self, usage):
        details = usage["input_tokens_details"]
        self.steps += 1
        self.tokens["input"] += usage["input_tokens"]
        self.tokens["cached"] += details["cached_tokens"]
        self.tokens["written"] += details.get("cache_write_tokens", 0)
        self.tokens["output"] += usage["output_tokens"]

    def add(self, event, **data):
        line = {"event": event, "t": round(time.time() - self.start, 2), **data}
        self.file.write(json.dumps(line, default=str) + "\n")
        self.file.flush()

    def close(self):
        self.file.close()
