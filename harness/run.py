"""Run one task through the harness, saving the graph state to SQLite after every step."""

import json
import re

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from eval.server import API_BASE
from eval.vendor import MODEL, ChatHistoryItem, TaskResult
from harness.core import APPROVED, Flags, new_state
from harness.loop import Loop
from harness.team import Team


def find_patient_id(task):
    """The one patient the task text names, or None. Never use eval_MRN: that is the grader's."""
    ids = set(re.findall(r"\bS\d{7}\b", f"{task['instruction']} {task['context']}"))
    return ids.pop() if len(ids) == 1 else None


def ask_in_terminal(order):
    print(f"\n{json.dumps(order, indent=2)}")
    answer = input(f"Place this order? Type {APPROVED!r}, or why not: ").strip()
    return APPROVED if answer.lower() == APPROVED else answer or "no reason given"


def run_harness(task, trace, flags=Flags(), approve=None, model=MODEL, thinking=False):
    """approve: a function that is shown each order and returns APPROVED or a reason to reject it.
    Without one, orders that pass the check are placed straight away, as in benchmark runs.

    With Trace(path, resume=True), carries on from the last step saved before the run was killed. An order
    placed just before the kill is not placed again: the order check finds it on the record."""
    patient_id = find_patient_id(task)
    agent = (Team if flags.supervisor else Loop)(task, trace, flags, patient_id)
    agent.needs_approval, agent.model, agent.thinking = approve is not None, model, thinking
    config = {"configurable": {"thread_id": task["id"]}, "recursion_limit": 200}
    try:
        with SqliteSaver.from_conn_string(str(trace.path.with_suffix(".sqlite"))) as saver:
            app = agent.graph().compile(checkpointer=saver)
            saved = trace.resumed and saver.get_tuple(config)
            # "sync": each step is on disk before the next one starts.
            state = app.invoke(None if saved else new_state(patient_id), config, durability="sync")
            while paused := state.get("__interrupt__"):
                state = app.invoke(Command(resume=approve(paused[0].value)), config, durability="sync")
        status, answer = state["status"], state["answer"]
    except Exception as error:
        trace.add("error", message=repr(error))
        status, answer = "crash", []
    return status, TaskResult(result=json.dumps(answer), history=transcript(trace.orders, answer))


def transcript(orders, answer):
    """The format their graders read orders from. They look one message past each accepted order,
    so it has to end with the finish line, as theirs does."""
    history = []
    for order in orders:
        order = {k: v for k, v in order.items() if k != "id"}
        url = f"{API_BASE}{order['resourceType']}"
        history.append(ChatHistoryItem(role="agent", content=f"POST {url}\n{json.dumps(order)}"))
        history.append(ChatHistoryItem(role="agent", content="POST request accepted"))
    history.append(ChatHistoryItem(role="agent", content=f"finish({answer})"))
    return history

