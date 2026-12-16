"""One agent with all the tools. With every flag off, this is the plain tool-loop baseline."""

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

from eval.recording import WRITE_TOOLS
from harness.core import Agent, State, user
from harness.prompts import REFERENCE, task_message


class Loop(Agent):
    def start(self, state):
        return {"messages": {"agent": [user(task_message(self.task))]}}

    def agent(self, state):
        return self.model_step(state, "agent", "agent", REFERENCE, self.fhir_tools, then="tools")

    def tools(self, state):
        name = state["calls"]["agent"]["name"]
        if name in WRITE_TOOLS and (reason := self.blocked(state, "agent")):
            reply = self.reply(state, "agent", f"Order blocked. {reason}")
            return Command(goto="agent", update={"messages": reply})
        if name in WRITE_TOOLS and (reason := self.rejected(state, "agent")):
            reply = self.reply(state, "agent", f"Order not placed. A clinician rejected it: {reason}")
            return Command(goto="agent", update={"messages": reply})

        args, result, error = self.run_tool(state, "agent", self.fhir_tools)
        if error:
            update = {"messages": self.reply(state, "agent", error), "errors": state["errors"] + 1}
            return Command(goto="agent", update=update)
        if name == "finish":
            return Command(goto=END, update={"status": "finished", "answer": args.value})
        return Command(goto="agent", update={"messages": self.reply(state, "agent", result), "errors": 0})

    def graph(self):
        graph = StateGraph(State)
        for node in (self.start, self.agent, self.tools):
            graph.add_node(node.__name__, node)
        graph.add_edge(START, "start")
        graph.add_edge("start", "agent")  # every other step picks its next node with Command(goto)
        return graph
