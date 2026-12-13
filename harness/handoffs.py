"""The calls the team makes to each other. They never touch FHIR."""

from typing import Literal, Optional

from pydantic import BaseModel, Field

from eval.vendor import Tool


class Route(BaseModel):
    path: Literal["chart", "record", "order"] = Field(
        description="chart: look something up first. record: enter a given measurement. order: place a given order"
    )
    reason: str = Field(description="What in the task leads to this")


class Finding(BaseModel):
    name: str = Field(description="What was measured, done, diagnosed or ordered, with its code")
    value: str = Field(description="The value with its unit, or the status")
    date: Optional[str] = Field(description="When, as an ISO date and time. Null if not recorded")


class Notepad(BaseModel):
    findings: list[Finding] = Field(description="Only facts found on the chart that matter for this task")
    not_done_yet: list[str] = Field(
        description="What the task may still need, such as an order that is not on the chart. Empty if nothing"
    )
    notes: str = Field(description="Calculation results, and what you searched for but did not find")


class ReadChart(BaseModel):
    question: str = Field(description="The missing facts to look up")


class Decision(BaseModel):
    order_needed: bool
    reason: str = Field(description="The facts and the rule from the task that lead to this")


class OrderRequest(BaseModel):
    kind: Literal["medication", "service", "vital"] = Field(
        description="medication: a drug. service: a lab, imaging, procedure or referral. vital: record a measurement"
    )
    status: Literal["active", "stopped"] = Field(description="stopped: discontinue a medication")
    patient_id: str
    code_system: Optional[str] = Field(
        description="The full address, such as http://loinc.org, or http://hl7.org/fhir/sid/ndc for an NDC"
    )
    code: Optional[str] = Field(description="The exact code given in the task")
    name: str = Field(description="Name of the drug, test, procedure or measurement")
    date: str = Field(description="When it is ordered or measured, as an ISO date and time")
    due: Optional[str] = Field(description="When it should be done, if not right away")
    dose: Optional[str] = Field(description="Medication: dose and rate or frequency, with units")
    route: Optional[str] = Field(description="Medication: route")
    value: Optional[str] = Field(
        description="Vital: the measured value exactly as the task writes it, with its unit, as one entry"
    )
    note: Optional[str] = Field(description="Free text for the order, word for word from the task")


def problem_with(request, patient_id):
    """Why an order request cannot go to the writer, or None."""
    if request.patient_id != patient_id:
        return f"patient_id must be {patient_id}"
    needed = {"medication": ["dose", "route"], "service": ["code"], "vital": ["value"]}[request.kind]
    if request.status == "stopped":
        needed = []
    missing = [field for field in needed if not getattr(request, field)]
    return f"missing for a {request.kind} order: {', '.join(missing)}" if missing else None


def handoff(name, description, schema):
    return Tool(name=name, description=description, input_schema=schema, process=lambda args: args)


ROUTE = handoff("route", "Choose where the task starts", Route)
WRITE_NOTEPAD = handoff("write_notepad", "Give your findings to the team and end your turn", Notepad)
DECIDE = handoff("decide", "Record whether the task calls for an order", Decision)
READ_CHART = handoff("read_chart", "Send the chart reader to look up missing facts", ReadChart)
REQUEST_ORDER = handoff("request_order", "Hand one order to the order writer", OrderRequest)
