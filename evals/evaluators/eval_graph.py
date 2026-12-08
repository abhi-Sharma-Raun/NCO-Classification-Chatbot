from app.utils import eval_app_helper
eval_app_helper("eval")
from langgraph.graph import StateGraph, END
from app.src.graph import State, expander_node, retrieval_node, analyzer_node, improved_search_router
from langchain_core.messages import HumanMessage

def build_evaluation_graph():
    eval_builder = StateGraph(State)
    eval_builder.add_node("expander_node", expander_node)
    eval_builder.add_node("retrieval_node", retrieval_node)
    eval_builder.add_node("analyzer_node", analyzer_node)
    eval_builder.add_edge("expander_node", "retrieval_node")
    eval_builder.add_edge("retrieval_node", "analyzer_node")
    eval_builder.add_conditional_edges(
        "analyzer_node",
        improved_search_router,
        {
            "retrieval_node": "retrieval_node",
            "user_info_node": END,
        },
    )
    eval_builder.set_entry_point("expander_node")
    return eval_builder.compile()
