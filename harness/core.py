"""What the single agent and the team share: flags, state, one model step, one tool call."""

import json
from dataclasses import dataclass
from typing import TypedDict

import requests
from langgraph.graph import END
from langgraph.types import Command, interrupt

from eval.recording import RecordingClient, record_tool
from eval.server import API_BASE
from eval.vendor import MODEL, medagent
from harness.check import check_order
from harness.search import MedicationSearch, search_all_medications, search_all_vitals

MAX_STEPS = 20  # model calls per task, all roles together. A team task needs about 8.
MAX_RETRIES = 3  # per tool call, when the tool fails
APPROVED = "yes"  # any other answer rejects the order and is passed on as the reason
NUDGE = "You replied without calling a tool. Continue the task by calling a tool."


@dataclass(frozen=True)
class Flags:
    recovery: bool = True  # tool errors go back to the model; text-only replies get a nudge
    check: bool = True  # rules run before every order
    supervisor: bool = True  # supervisor, reader and writer instead of one agent
    memory: bool = True  # the team shares a notepad instead of raw FHIR JSON
    all_vitals: bool = True  # the vitals search returns every result, not the first 20
    all_medications: bool = True  # every medication (theirs: 200), as short lines, and no category or date input


BASELINE = Flags(
    recovery=False, check=False, supervisor=False, memory=False, all_vitals=False, all_medications=False
)  # fmt: skip


class State(TypedDict):
    """Saved to SQLite after every step. Built fresh for each task, so nothing carries over."""

    messages: dict  # role -> its conversation
    calls: dict  # role -> the tool call it is waiting on
    notepad: dict  # patient_id, findings, not_done_yet, notes, decision
    reads: list  # raw FHIR responses, shown to the team when memory is off
    steps: int
    errors: int  # failed attempts at the current tool call
    failed_checks: int  # for the current order
    status: str
    answer: list


def new_state(patient_id):
    notepad = {"patient_id": patient_id, "findings": [], "not_done_yet": [], "notes": [], "decision": None}
    return State(
        messages={}, calls={}, notepad=notepad, reads=[], steps=0, errors=0, failed_checks=0,
        status="", answer=[],
    )


def user(text):
    return {"role": "user", "content": text}


class Agent:
    needs_approval = False  # run_harness turns it on when it is given someone to ask

    def __init__(self, task, trace, flags, patient_id):
        self.task, self.trace, self.flags, self.patient_id = task, trace, flags, patient_id
        # The reference agent's tools, recorded in the trace.
        self.fhir_tools = medagent.MedAgent("", fhir_api_base=API_BASE).tools
        for tool in self.fhir_tools:
            if tool.name == "fhir_vitals_search" and flags.all_vitals:
                tool.process = search_all_vitals
            if tool.name == "fhir_medication_request_search" and flags.all_medications:
                tool.process, tool.input_schema = search_all_medications, MedicationSearch
                tool.description = "Get all of a patient's medication orders."
            tool.process = record_tool(tool, trace)

    def model_step(self, state, role, prompt, tools, then):
        """Ask the model once. Go to `then` if it called a tool."""
        if state["steps"] >= MAX_STEPS:
            return Command(goto=END, update={"status": "step_limit"})

        history = state["messages"][role]
        response = RecordingClient(self.trace, role).create(
            model=MODEL,
            input=[{"role": "system", "content": prompt}, *history],
            tools=[tool.json_schema() for tool in tools],
            parallel_tool_calls=False,
            temperature=0,
        )
        output = [item.to_dict() for item in response.output]
        call = next((item for item in output if item["type"] == "function_call"), None)
        update = {"steps": state["steps"] + 1}

        if call:
            update["calls"] = {**state["calls"], role: call}
        elif self.flags.recovery:
            self.trace.add("nudge", role=role)
            output.append(user(NUDGE))
            then = role
        else:
            update["status"] = "early_stop"
            then = END
        update["messages"] = {**state["messages"], role: history + output}
        return Command(goto=then, update=update)

    def run_tool(self, state, role, tools):
        """Run the role's pending call. Returns (args, result, None) or (None, None, error)."""
        call = state["calls"][role]
        try:
            tool = {t.name: t for t in tools}[call["name"]]
            args = tool.input_schema.model_validate(json.loads(call["arguments"]))
            return args, tool(args), None
        except (requests.ConnectionError, requests.Timeout):
            raise  # the server is down: not the model's fault, and no use telling it
        except Exception as error:
            if not self.flags.recovery or state["errors"] >= MAX_RETRIES:
                raise
            self.trace.add("retry", role=role, attempt=state["errors"] + 1, error=repr(error))
            return None, None, f"Error: {error!r}. Fix the call and try again."

    def blocked(self, state, role, asked_status=None):
        """Why the order check refuses the role's pending order, or None if it may be placed."""
        if not self.flags.check:
            return None
        call = state["calls"][role]
        try:
            order, text = json.loads(call["arguments"]), f"{self.task['instruction']} {self.task['context']}"
            reason = check_order(call["name"], order, self.patient_id, text, asked_status, self.trace.orders)
        except requests.RequestException:
            self.trace.infra_failure = "fhir_error"
            raise
        self.trace.add("check", role=role, passed=reason is None, reason=reason)
        return reason

    def rejected(self, state, role):
        """Pause until a person answers. Returns their reason to reject the order, or None if approved.

        On resume LangGraph runs the whole node again, so the order check is repeated after the wait.
        """
        if not self.needs_approval:
            return None
        answer = interrupt(json.loads(state["calls"][role]["arguments"]))
        self.trace.add("approval", role=role, answer=answer)
        return None if answer == APPROVED else answer

    def reply(self, state, role, text):
        """The messages update that answers the role's pending call."""
        output = {
            "type": "function_call_output",
            "call_id": state["calls"][role]["call_id"],
            "output": str(text),
        }
        return {**state["messages"], role: state["messages"][role] + [output]}
