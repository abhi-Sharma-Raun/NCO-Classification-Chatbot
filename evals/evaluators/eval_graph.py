from langgraph.graph import StateGraph, END
from app.src import schemas
from app.src.graph import State, make_expander_node, make_retrieval_node, make_analyzer_node, make_improved_search_router, make_more_info_router, make_more_info_node
from langchain_core.messages import HumanMessage
from langchain_groq import ChatGroq

def build_evaluation_graph(api_key):
    llm=ChatGroq(model="openai/gpt-oss-20b", temperature=0.01, max_retries=3, api_key=api_key, reasoning_effort="low")
        
    llm_expander=llm.with_structured_output(schemas.ExpanderOutputSchema, method="json_schema", include_raw=False)
    llm_analyzer=llm.with_structured_output(schemas.AnalyzerOutputSchema, method="json_schema", include_raw=False)
    
    expander_node = make_expander_node(llm_expander)
    retrieval_node = make_retrieval_node()
    analyzer_node = make_analyzer_node(llm_analyzer)
    improved_search_router = make_improved_search_router()
    improved_search_router = make_improved_search_router()
#    more_info_node = make_more_info_node()
#    more_info_router = make_more_info_router()
    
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
            "more_info_node": END,
        },
    )
    eval_builder.set_entry_point("expander_node")
    return eval_builder.compile()
