from .state import AgentState
from langgraph.graph import StateGraph, END
from .nodes import tool_node, matching_node

def conditional_edge(state: AgentState):
    if state.get("fallback_used"):
        return END
    messages = state.get("messages") or []
    if not messages:
        return END
    last_message = messages[-1]
    if last_message.tool_calls:
        return "tool_node"
    else:
        return END

builder = StateGraph(AgentState)
builder.add_node("tool_node", tool_node)
builder.add_node("matching_node", matching_node)
builder.add_conditional_edges("matching_node",conditional_edge)
builder.add_edge("tool_node", "matching_node")
builder.set_entry_point("matching_node")
graph = builder.compile()







