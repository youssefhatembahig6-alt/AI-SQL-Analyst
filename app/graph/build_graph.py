"""Wires the agent graph.

The edge layout is the safety architecture. `execute_sql` has exactly one inbound
edge, from `validate_sql`'s success branch, so there is no path from model output to
the database that skips validation (Constitution Principle IV). `assert_safety_invariant`
below checks that property explicitly rather than trusting the reader.
"""

from __future__ import annotations

import logging
from typing import Literal

from langgraph.graph import END, StateGraph

from app.graph.nodes import analyze_result, execute_sql, generate_sql, validate_sql_node
from app.graph.state import AgentState
from app.llm.client import LLMClient

logger = logging.getLogger(__name__)

NODE_GENERATE = "generate_sql"
NODE_VALIDATE = "validate_sql"
NODE_EXECUTE = "execute_sql"
NODE_ANALYZE = "analyze_result"


def _route(state: AgentState) -> Literal["continue", "fail"]:
    """Send the graph to END as soon as any node reports an error."""
    return "fail" if state.get("error") is not None else "continue"


def build_graph(client: LLMClient | None = None):  # type: ignore[no-untyped-def]
    """Compile the agent graph.

    `client` is injectable so tests can drive the whole pipeline with a fake LLM.
    """

    async def _generate(state: AgentState) -> AgentState:
        return await generate_sql(state, client)

    async def _analyze(state: AgentState) -> AgentState:
        return await analyze_result(state, client)

    graph: StateGraph = StateGraph(AgentState)

    graph.add_node(NODE_GENERATE, _generate)
    graph.add_node(NODE_VALIDATE, validate_sql_node)
    graph.add_node(NODE_EXECUTE, execute_sql)
    graph.add_node(NODE_ANALYZE, _analyze)

    graph.set_entry_point(NODE_GENERATE)

    # generate -> validate (or END on failure)
    graph.add_conditional_edges(
        NODE_GENERATE, _route, {"continue": NODE_VALIDATE, "fail": END}
    )
    # validate -> execute (or END on rejection). This is the only inbound edge to
    # execute, and the only way SQL reaches the database.
    graph.add_conditional_edges(
        NODE_VALIDATE, _route, {"continue": NODE_EXECUTE, "fail": END}
    )
    # execute -> analyze (or END on failure)
    graph.add_conditional_edges(
        NODE_EXECUTE, _route, {"continue": NODE_ANALYZE, "fail": END}
    )
    graph.add_edge(NODE_ANALYZE, END)

    return graph.compile()


def assert_safety_invariant() -> None:
    """Fail loudly if `execute_sql` becomes reachable from anywhere but `validate_sql`.

    Called at startup. The point is that a future edit adding a "retry" or "repair"
    edge into `execute_sql` breaks the build rather than silently opening a path
    that bypasses the safety gate.
    """
    compiled = build_graph()
    edges = compiled.get_graph().edges

    inbound = {edge.source for edge in edges if edge.target == NODE_EXECUTE}
    if inbound != {NODE_VALIDATE}:
        raise RuntimeError(
            "Constitution Principle I/IV violation: execute_sql must be reachable "
            f"only from validate_sql, but found inbound edges from {sorted(inbound)}."
        )
    logger.info("Graph safety invariant holds: execute_sql <- validate_sql only")
