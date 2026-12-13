"""Supervisor, chart reader and order writer.

  router                   does the task need the chart? a direct instruction skips to act
    |
  reader <-> read          search until the notepad is written
    |
  supervisor: decide       is an order needed? always its own step
    |
  supervisor: act -------> finish, or back to the reader
    |        ^
  writer -> write          order check, approval if asked for, then place it; after 2 failed checks or a
                           rejection, back up with the reason
"""

import json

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
        """What a role is told when it starts: the task, and the notepad or the raw responses."""
        chart = state["notepad"] if self.flags.memory else state["reads"]
        return user(f"{task_message(self.task)}<chart>\n{json.dumps(chart, default=str)}\n</chart>\n{extra}")

    def retry(self, state, role, error):
        """Give a failed call back to the role that made it."""
        update = {"messages": self.reply(state, role, error), "errors": state["errors"] + 1}
        return Command(goto=role, update=update)

    # --- routing ---

    def start(self, state):
        return {"messages": {"route": [user(task_message(self.task))]}}

    def route(self, state):
        return self.model_step(state, "route", ROUTER, [ROUTE], then="routed")

    def routed(self, state):
        """Chart tasks go to the reader. Direct instructions go to the supervisor with the decision made."""
        args, _, error = self.run_tool(state, "route", [ROUTE])
        if error:
            return self.retry(state, "route", error)
        self.trace.add("route", **args.model_dump())
        if args.path == "chart":
            messages = {**state["messages"], "reader": [self.brief(state)]}
            return Command(goto="reader", update={"messages": messages, "errors": 0})

        notepad = {**state["notepad"], "decision": {"order_needed": True, "reason": args.reason}}
        messages = {**state["messages"], "supervisor": [self.brief({**state, "notepad": notepad}, DIRECT)]}
        return Command(goto="supervisor", update={"messages": messages, "notepad": notepad, "errors": 0})

    # --- chart reader ---

    def reader(self, state):
        return self.model_step(state, "reader", READER, self.read_tools, then="read")

    def read(self, state):
        args, result, error = self.run_tool(state, "reader", self.read_tools)
        if error:
            return self.retry(state, "reader", error)
        call = state["calls"]["reader"]
        if call["name"] != "write_notepad":
            reads = state["reads"] + [{"call": call["name"], "arguments": call["arguments"], "response": result}]
            update = {"messages": self.reply(state, "reader", result), "reads": reads, "errors": 0}
            return Command(goto="reader", update=update)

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
        return Command(goto="decide", update={"messages": messages, "notepad": notepad, "errors": 0})

    # --- supervisor ---

    def decide(self, state):
        step = self.model_step(state, "supervisor", SUPERVISOR, [DECIDE], then="decided")
        return Command(goto="decide", update=step.update) if step.goto == "supervisor" else step

    def decided(self, state):
        args, _, error = self.run_tool(state, "supervisor", [DECIDE])
        if error:
            return Command(goto="decide", update=self.retry(state, "supervisor", error).update)
        notepad = {**state["notepad"], "decision": args.model_dump()}
        self.trace.add("decision", **args.model_dump())
        messages = self.reply(state, "supervisor", "Decision recorded. Now act on it.")
        return Command(goto="supervisor", update={"notepad": notepad, "messages": messages, "errors": 0})

    def tools_to_act(self, state):
        return self.act_tools if state["notepad"]["decision"]["order_needed"] else self.no_order_tools

    def supervisor(self, state):
        return self.model_step(state, "supervisor", SUPERVISOR, self.tools_to_act(state), then="act")

    def act(self, state):
        args, _, error = self.run_tool(state, "supervisor", self.tools_to_act(state))
        if error:
            return self.retry(state, "supervisor", error)
        name = state["calls"]["supervisor"]["name"]
        if name == "finish":
            return Command(goto=END, update={"status": "finished", "answer": args.value})
        if name == "read_chart":
            messages = {**state["messages"], "reader": [self.brief(state, f"Look up: {args.question}")]}
            return Command(goto="reader", update={"messages": messages, "errors": 0})

        problem = problem_with(args, self.patient_id)
        self.trace.add("order_request", problem=problem, **args.model_dump())
        if problem:
            reply = self.reply(state, "supervisor", f"Invalid order request: {problem}")
            return Command(goto="supervisor", update={"messages": reply, "errors": 0})
        order = f"<order_request>\n{args.model_dump_json()}\n</order_request>"
        messages = {**state["messages"], "writer": [self.brief(state, order)]}
        return Command(goto="writer", update={"messages": messages, "errors": 0, "failed_checks": 0})

    # --- order writer ---

    def writer(self, state):
        return self.model_step(state, "writer", WRITER, self.write_tools, then="write")

    def write(self, state):
        request = json.loads(state["calls"]["supervisor"]["arguments"])
        if reason := self.blocked(state, "writer", request["status"]):
            failed = state["failed_checks"] + 1
            if failed < MAX_FAILED_CHECKS:
                reply = self.reply(state, "writer", f"Order blocked. {reason}")
                return Command(goto="writer", update={"messages": reply, "failed_checks": failed})
            reply = self.reply(state, "supervisor", f"Order not placed. The check refused it: {reason}")
            return Command(goto="supervisor", update={"messages": reply, "failed_checks": failed})

        if reason := self.rejected(state, "writer"):
            text = f"Order not placed. A clinician rejected it: {reason}. Do not request the same order again."
            return Command(goto="supervisor", update={"messages": self.reply(state, "supervisor", text)})

        _, result, error = self.run_tool(state, "writer", self.write_tools)
        if error:
            return self.retry(state, "writer", error)
        reply = self.reply(state, "supervisor", f"Order placed: {result['resourceType']}/{result['id']}")
        return Command(goto="supervisor", update={"messages": reply, "errors": 0})

    def graph(self):
        graph = StateGraph(State)
        nodes = (self.start, self.route, self.routed, self.reader, self.read, self.decide, self.decided,
                 self.supervisor, self.act, self.writer, self.write)  # fmt: skip
        for node in nodes:
            graph.add_node(node.__name__, node)
        graph.add_edge(START, "start")
        graph.add_edge("start", "route")  # every other step picks its next node with Command(goto)
        return graph
