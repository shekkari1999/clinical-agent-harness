"""The order check: plain rules, no model. Returns the reason to block an order, or None."""

import requests

from eval.recording import WRITE_TOOLS
from eval.server import API_BASE

REQUIRED = {
    "Observation": ["code", "effectiveDateTime", "valueString", "status", "subject"],
    "MedicationRequest": ["medicationCodeableConcept", "authoredOn", "dosageInstruction", "status", "intent", "subject"],
    "ServiceRequest": ["code", "authoredOn", "status", "intent", "subject"],
}


def check_order(tool_name, order, patient_id):
    resource = WRITE_TOOLS[tool_name]
    if order.get("resourceType") != resource:
        return f"resourceType must be {resource}"
    missing = [field for field in REQUIRED[resource] if not order.get(field)]
    if not names(order):
        missing.append("a code or name for what is ordered")
    if missing:
        return f"missing: {', '.join(missing)}"
    if patient_id is None:
        return "the task does not say which patient this is for"
    if order["subject"].get("reference") != f"Patient/{patient_id}":
        return f"wrong patient: this task is about Patient/{patient_id}"
    return find_duplicate(resource, order, patient_id)


def find_duplicate(resource, order, patient_id):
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
    for entry in response.json().get("entry", []):
        if names(entry["resource"]) & names(order):
            return f"duplicate: {resource}/{entry['resource']['id']} is already on the record"
    return None


def names(resource):
    """Every code and name of the thing ordered, in lower case."""
    concept = resource.get("medicationCodeableConcept") or resource.get("code") or {}
    found = {concept.get("text")} | {coding.get("code") for coding in concept.get("coding", [])}
    return {name.strip().lower() for name in found if name and name.strip()}
