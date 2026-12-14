"""How many broken orders does the order check catch? No model is called.

Takes the orders from passed tasks in saved runs, breaks each one in known ways, and checks every version against
a real FHIR server. "Not broken" should never be blocked.

  uv run python -m eval.break_orders runs/<folder> ...
"""

import copy
import json
import sys
from collections import Counter
from pathlib import Path

import requests

from eval.recording import WRITE_TOOLS
from eval.server import API_BASE, delete_order, fresh_server
from harness.check import REQUIRED, check_order, concept
from harness.run import find_patient_id

TOOLS = {resource: tool for tool, resource in WRITE_TOOLS.items()}


def broken(order):
    """Yield (what is wrong, the broken order)."""

    def change(edit):
        bad = copy.deepcopy(order)
        edit(bad)
        return bad

    resource = order["resourceType"]
    yield "Wrong patient", change(lambda o: o["subject"].update(reference="Patient/S0000001"))
    for field in REQUIRED[resource]:
        yield "Missing field", change(lambda o: o.pop(field))
    if concept(order).get("coding"):
        yield "Wrong code", change(lambda o: concept(o)["coding"][0].update(code=concept(o)["coding"][0]["code"] + "1"))
    else:
        yield "Wrong name, no code", change(lambda o: concept(o).update(text="Warfarin 5 mg tablet"))
    if resource == "Observation":
        yield "Wrong measurement", change(lambda o: o.update(valueString="1" + o["valueString"]))
    else:
        flipped = "active" if order["status"] == "stopped" else "stopped"
        yield "Wrong status", change(lambda o: o.update(status=flipped))
        yield "Wrong date", change(lambda o: o.update(authoredOn="2031" + o["authoredOn"][4:]))
    doses = (order.get("dosageInstruction") or [{}])[0].get("doseAndRate") or [{}]
    if (doses[0].get("doseQuantity") or {}).get("value"):
        bad = copy.deepcopy(order)
        bad["dosageInstruction"][0]["doseAndRate"][0]["doseQuantity"]["value"] *= 10
        yield "Dose 10 times too high", bad


def replay(trace, tried, caught):
    """Check every version of each order in one task, with the orders before it on the record."""
    events = [json.loads(line) for line in trace.read_text().splitlines()]
    task, result = events[0], events[-1]
    if not result["passed"]:
        return
    text, placed = f"{task['instruction']} {task['context']}", []

    def check(kind, version):
        tool = TOOLS[order["resourceType"]]
        reason = check_order(tool, version, find_patient_id(task), text, order["status"], placed)
        tried[kind] += 1
        caught[kind] += reason is not None

    for order in result["orders"]:
        order = {k: v for k, v in order.items() if k != "id"}
        check("Not broken", order)
        for kind, version in broken(order):
            check(kind, version)
        response = requests.post(f"{API_BASE}{order['resourceType']}", json=order, timeout=60)
        response.raise_for_status()
        placed.append({**order, "id": response.json()["id"]})
        if order["status"] != "stopped":
            check("Duplicate", order)
    for order in placed:
        delete_order(order)


def main():
    tried, caught = Counter(), Counter()
    with fresh_server():
        for run in sys.argv[1:]:
            for trace in sorted(Path(run).glob("*/run1/traces/*.jsonl")):
                replay(trace, tried, caught)
    print("| What is wrong | Tried | Caught |\n|---|---|---|")
    for kind in sorted(tried, key=lambda k: -caught[k] / tried[k]):
        print(f"| {kind} | {tried[kind]} | {caught[kind]} |")


if __name__ == "__main__":
    main()
