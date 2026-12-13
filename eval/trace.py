"""One JSONL file per task. Each event is written as it happens, so a crash loses nothing."""

import json
import time


class Trace:
    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.file = path.open("w")
        self.start = time.time()
        self.orders = []  # writes the FHIR server accepted
        self.steps = 0  # model calls that returned
        self.tokens = {"input": 0, "cached": 0, "output": 0}
        self.api_errors = 0  # every failed attempt, including ones a retry fixed
        self.fhir_errors = 0  # error responses from the FHIR server that the agent saw
        self.infra_failure = None  # "api_error" or "fhir_error": the task must not be graded

    def add(self, event, **data):
        line = {"event": event, "t": round(time.time() - self.start, 2), **data}
        self.file.write(json.dumps(line, default=str) + "\n")
        self.file.flush()

    def close(self):
        self.file.close()
