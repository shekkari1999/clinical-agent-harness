"""Agents under test. An agent is a function: (task, trace) -> (status, TaskResult).

status is one of:
  finished    the agent gave a final answer
  early_stop  the agent stopped without giving one
  step_limit  the agent ran out of steps
  crash       the agent's own code or a tool call raised
"""

import functools
import threading

from eval.recording import RecordingClient, record_tool
from eval.server import API_BASE
from eval.vendor import MODEL, PROMPT, MedAgentBenchWrapper, TaskResult, medagent
from harness.core import BASELINE
from harness.run import run_harness

MAX_STEPS = 8  # their setting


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


AGENTS = {
    "do_nothing": do_nothing,
    "reference": reference,
    "loop": functools.partial(run_harness, flags=BASELINE),
    "harness": run_harness,
}
