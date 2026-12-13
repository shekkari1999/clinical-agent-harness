"""The order check: plain rules, no model. Returns the reason to block an order, or None."""

import re

import requests

from eval.recording import WRITE_TOOLS
from eval.server import API_BASE

REQUIRED = {
    "Observation": ["code", "effectiveDateTime", "valueString", "status", "subject"],
    "MedicationRequest": ["medicationCodeableConcept", "authoredOn", "dosageInstruction", "status", "intent", "subject"],
    "ServiceRequest": ["code", "authoredOn", "status", "intent", "subject"],
}


def check_order(tool_name, order, patient_id, task_text, asked_status=None, placed=()):
    """asked_status: the status the supervisor requested. None when there is no supervisor.
    placed: the orders already placed in this task."""
    resource = WRITE_TOOLS[tool_name]
    if order.get("resourceType") != resource:
        return f"resourceType must be {resource}"
    # A measurement has its own statuses, such as "final", so only drug and service orders are compared.
    if asked_status and resource != "Observation" and order.get("status") != asked_status:
        return f"status is {order.get('status')!r} but the request says {asked_status!r}. Place the requested order only"
    missing = [field for field in REQUIRED[resource] if not order.get(field)]
    if not names(order):
        missing.append("a code or name for what is ordered")
    if missing:
        return f"missing: {', '.join(missing)}"
    if patient_id is None:
        return "the task does not say which patient this is for"
    if order["subject"].get("reference") != f"Patient/{patient_id}":
        return f"wrong patient: this task is about Patient/{patient_id}"
    if resource == "Observation":
        # Whole values only: "118" must not pass because the task says "118/77 mmHg".
        value = order["valueString"]
        if not re.search(rf"(?<![\w/.]){re.escape(value)}(?![\w/.])", task_text):
            return f"value {value!r} is not in the task. Copy the whole value exactly, as one entry"
    for code in codes(order):
        # Whole codes only: "1373" must not pass because the task says "NUR1373".
        if not re.search(rf"(?<![\w-]){re.escape(code)}(?![\w-])", task_text):
            return (
                f"code {code!r} is not in the task. Copy the task's code exactly, "
                "or leave `coding` empty if the task gives no code"
            )
    return find_duplicate(resource, order, patient_id, placed)


def find_duplicate(resource, order, patient_id, placed=()):
    """Match on the exact code or name. The record keeps old drugs active for years, so matching
    similar names would block orders that are needed."""
    if resource != "Observation" and order["status"] != "active":
        return None  # stopping an order is not a duplicate of it
    query = {"patient": patient_id, "_count": 1000, "_format": "json"}
    if resource == "Observation":
        query["date"] = order["effectiveDateTime"]
    else:
        query["status"] = "active"
    # The server caches searches for a minute, which would hide an order placed seconds ago.
    fresh = {"Cache-Control": "no-cache"}
    response = requests.get(f"{API_BASE}{resource}", params=query, headers=fresh, timeout=60)
    response.raise_for_status()
    # A stop is saved as a new record, so the old order still looks active. Skip what this task stopped,
    # but not what it placed itself: a replacement must not be placed twice.
    stopped = {name for p in placed if p.get("status") == "stopped" for name in names(p)}
    placed_ids = {p["id"] for p in placed}
    for entry in response.json().get("entry", []):
        if names(entry["resource"]) & stopped and entry["resource"]["id"] not in placed_ids:
            continue
        if names(entry["resource"]) & names(order):
            return f"duplicate: {resource}/{entry['resource']['id']} is already on the record"
    return None


def concept(resource):
    return resource.get("medicationCodeableConcept") or resource.get("code") or {}


def codes(resource):
    return [coding["code"] for coding in concept(resource).get("coding", []) if coding.get("code")]


def names(resource):
    """Every code and name of the thing ordered, in lower case."""
    found = {concept(resource).get("text"), *codes(resource)}
    return {name.strip().lower() for name in found if name and name.strip()}
