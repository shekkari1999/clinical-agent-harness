"""Router, chart reader, supervisor and order writer. Each step is a pair of nodes: `_llm` asks the model,
`_tool` runs the tool it called and picks the next node.

  route_llm -> route_tool      does the task need the chart? a direct instruction skips to act
    |
  read_llm <-> read_tool       search until the notepad is written
    |
  decide_llm -> decide_tool    is an order needed? always its own step
    |
  act_llm -> act_tool -------> finish, or back to read_llm
    |        ^
  write_llm -> write_tool      order check, approval if asked for, then place it; after 2 failed checks or a
                               rejection, back up with the reason

Roles (route, reader, supervisor, writer) name the message histories; the supervisor's decide and act steps
share one history.
"""

import json
from typing import Literal

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

from eval.recording import WRITE_TOOLS
from harness.core import Agent, State, user
from harness.handoffs import DECIDE, READ_CHART, REQUEST_ORDER, ROUTE, WRITE_NOTEPAD, problem_with
from harness.prompts import DIRECT, READER, ROUTER, SUPERVISOR, WRITER, task_message

MAX_FAILED_CHECKS = 2


class Team(Agent):
    def __init__(self, *args):
        super().__init__(*args)
        finish = [t for t in self.fhir_tools if t.name == "finish"]
        self.write_tools = [t for t in self.fhir_tools if t.name in WRITE_TOOLS]
        self.read_tools = [t for t in self.fhir_tools if t not in self.write_tools + finish]
        self.read_tools.append(WRITE_NOTEPAD)
        self.act_tools = [REQUEST_ORDER, READ_CHART, *finish]
        self.no_order_tools = [READ_CHART, *finish]

    def brief(self, state, extra=""):
        """What a role is told when it starts: the task and the notepad."""
        notepad = json.dumps(state["notepad"], default=str)
        return user(f"{task_message(self.task)}<chart>\n{notepad}\n</chart>\n{extra}")

    def retry(self, state, role, node, error):
        """Give a failed call back to the role that made it, at the step's `_llm` node."""
        update = {"messages": self.reply(state, role, error), "errors": state["errors"] + 1}
        return Command(goto=node, update=update)

    # --- routing ---

    def start(self, state):
        return {"messages": {"route": [user(task_message(self.task))]}}

    def route_llm(self, state) -> Command[Literal["route_tool", "route_llm", "__end__"]]:
        return self.model_step(state, "route", "route_llm", ROUTER, [ROUTE], then="route_tool")

    def route_tool(self, state) -> Command[Literal["route_llm", "read_llm", "act_llm"]]:
        """Chart tasks go to the reader. Direct instructions go to the supervisor with the decision made."""
        args, _, error = self.run_tool(state, "route", [ROUTE])
        if error:
            return self.retry(state, "route", "route_llm", error)
        self.trace.add("route", **args.model_dump())
        if args.path == "chart":
            messages = {**state["messages"], "reader": [self.brief(state)]}
            return Command(goto="read_llm", update={"messages": messages, "errors": 0})

        notepad = {**state["notepad"], "decision": {"order_needed": True, "reason": args.reason}}
        messages = {**state["messages"], "supervisor": [self.brief({**state, "notepad": notepad}, DIRECT)]}
        return Command(goto="act_llm", update={"messages": messages, "notepad": notepad, "errors": 0})

    # --- chart reader ---

    def read_llm(self, state) -> Command[Literal["read_tool", "read_llm", "__end__"]]:
        return self.model_step(state, "reader", "read_llm", READER, self.read_tools, then="read_tool")

    def read_tool(self, state) -> Command[Literal["read_llm", "decide_llm"]]:
        args, result, error = self.run_tool(state, "reader", self.read_tools)
        if error:
            return self.retry(state, "reader", "read_llm", error)
        if state["calls"]["reader"]["name"] != "write_notepad":
            return Command(goto="read_llm", update={"messages": self.reply(state, "reader", result), "errors": 0})

        notepad = {
            **state["notepad"],
            "findings": state["notepad"]["findings"] + [f.model_dump() for f in args.findings],
            "not_done_yet": args.not_done_yet,  # replaced, not added to: an older list may be out of date
            "notes": state["notepad"]["notes"] + [args.notes],
        }
        self.trace.add("notepad", **notepad)
        state = {**state, "notepad": notepad}
        if "supervisor" in state["messages"]:  # the supervisor asked for this read
            messages = self.reply(state, "supervisor", self.brief(state)["content"])
        else:
            messages = {**state["messages"], "supervisor": [self.brief(state)]}
        return Command(goto="decide_llm", update={"messages": messages, "notepad": notepad, "errors": 0})

    # --- supervisor ---

    def decide_llm(self, state) -> Command[Literal["decide_tool", "decide_llm", "__end__"]]:
        return self.model_step(state, "supervisor", "decide_llm", SUPERVISOR, [DECIDE], then="decide_tool")

    def decide_tool(self, state) -> Command[Literal["decide_llm", "act_llm"]]:
        args, _, error = self.run_tool(state, "supervisor", [DECIDE])
        if error:
            return self.retry(state, "supervisor", "decide_llm", error)
        notepad = {**state["notepad"], "decision": args.model_dump()}
        self.trace.add("decision", **args.model_dump())
        messages = self.reply(state, "supervisor", "Decision recorded. Now act on it.")
        return Command(goto="act_llm", update={"notepad": notepad, "messages": messages, "errors": 0})

    def tools_to_act(self, state):
        return self.act_tools if state["notepad"]["decision"]["order_needed"] else self.no_order_tools

    def act_llm(self, state) -> Command[Literal["act_tool", "act_llm", "__end__"]]:
        return self.model_step(state, "supervisor", "act_llm", SUPERVISOR, self.tools_to_act(state), then="act_tool")

    def act_tool(self, state) -> Command[Literal["act_llm", "read_llm", "write_llm", "__end__"]]:
        args, _, error = self.run_tool(state, "supervisor", self.tools_to_act(state))
        if error:
            return self.retry(state, "supervisor", "act_llm", error)
        name = state["calls"]["supervisor"]["name"]
        if name == "finish":
            return Command(goto=END, update={"status": "finished", "answer": args.value})
        if name == "read_chart":
            messages = {**state["messages"], "reader": [self.brief(state, f"Look up: {args.question}")]}
            return Command(goto="read_llm", update={"messages": messages, "errors": 0})

        problem = problem_with(args, self.patient_id)
        self.trace.add("order_request", problem=problem, **args.model_dump())
        if problem:
            reply = self.reply(state, "supervisor", f"Invalid order request: {problem}")
            return Command(goto="act_llm", update={"messages": reply, "errors": 0})
        order = f"<order_request>\n{args.model_dump_json()}\n</order_request>"
        messages = {**state["messages"], "writer": [self.brief(state, order)]}
        return Command(goto="write_llm", update={"messages": messages, "errors": 0, "failed_checks": 0})

    # --- order writer ---

    def write_llm(self, state) -> Command[Literal["write_tool", "write_llm", "__end__"]]:
        return self.model_step(state, "writer", "write_llm", WRITER, self.write_tools, then="write_tool")

    def write_tool(self, state) -> Command[Literal["write_llm", "act_llm"]]:
        request = json.loads(state["calls"]["supervisor"]["arguments"])
        if reason := self.blocked(state, "writer", request["status"]):
            failed = state["failed_checks"] + 1
            if failed < MAX_FAILED_CHECKS:
                reply = self.reply(state, "writer", f"Order blocked. {reason}")
                return Command(goto="write_llm", update={"messages": reply, "failed_checks": failed})
            reply = self.reply(state, "supervisor", f"Order not placed. The check refused it: {reason}")
            return Command(goto="act_llm", update={"messages": reply, "failed_checks": failed})

        if reason := self.rejected(state, "writer"):
            text = f"Order not placed. A clinician rejected it: {reason}. Do not request the same order again."
            return Command(goto="act_llm", update={"messages": self.reply(state, "supervisor", text)})

        _, result, error = self.run_tool(state, "writer", self.write_tools)
        if error:
            return self.retry(state, "writer", "write_llm", error)
        reply = self.reply(state, "supervisor", f"Order placed: {result['resourceType']}/{result['id']}")
        return Command(goto="act_llm", update={"messages": reply, "errors": 0})

    def graph(self):
        graph = StateGraph(State)
        nodes = (self.start, self.route_llm, self.route_tool, self.read_llm, self.read_tool, self.decide_llm,
                 self.decide_tool, self.act_llm, self.act_tool, self.write_llm, self.write_tool)  # fmt: skip
        for node in nodes:
            graph.add_node(node.__name__, node)
        graph.add_edge(START, "start")
        graph.add_edge("start", "route_llm")  # every other step picks its next node with Command(goto)
        return graph
