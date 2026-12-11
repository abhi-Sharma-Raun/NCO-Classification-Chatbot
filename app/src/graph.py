from langgraph.graph import StateGraph
from langgraph.types import interrupt
from typing import TypedDict, List, Annotated, Optional, Any
from langchain_core.messages import BaseMessage, HumanMessage, AIMessage
from langgraph.graph.message import add_messages
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.constants import END
from langchain_google_genai import ChatGoogleGenerativeAI
from pydantic import Field
import uuid
from langchain_groq import ChatGroq
from .prompts import expander_prompt, analyzer_prompt
from . import schemas
from . import utils  #src.utils
from ..config import settings
from ..database import checkpointer_pool




class State(TypedDict):
    messages: Annotated[List[BaseMessage], add_messages]
    expander_analysis: Annotated[Optional[dict], Field(description="This stores the analysis done by expander")]
    retrieved_results: Annotated[Any, Field(description="This stores the results retrieved after semantic search on the search_query sent by node1(expander_node)")]
    analyzer_analysis: Annotated[Optional[dict], Field(description="This stores the result of analysis done by the analyzer node")]
    improved_search: Annotated[bool, Field(description="This is an indicator for retrieval_node used to indicate whether the query has come from analyzer or not")]=False
    improved_search_count: Annotated[int, Field(description="This tells us if improved_search has been used before or not by Analyzer.")]=1
    
def make_expander_node(llm_expander):    
    async def expander_node(state: State):
        expander_msgs = [*expander_prompt.expander_system_message, HumanMessage(content=utils.make_final_message(state["messages"]))]
        expander_raw_response=await llm_expander.ainvoke(expander_msgs)

        expander_response=schemas.ExpanderOutputSchema.model_validate(expander_raw_response)
        return{                       # while return state modifications from this node
            "expander_analysis": expander_response,
            "retrieved_results": None,
            "analyzer_analysis": None,
            "improved_search": False,
            "improved_search_count": 1
        }
    return expander_node
    
def make_retrieval_node():
    async def retrieval_node(state: State):
        results=None
        search_query=None
        
        if state['improved_search']:
            search_query=state['analyzer_analysis'].system_directive
        elif state['expander_analysis'].is_query_generated:
            search_query=state['expander_analysis'].query
        elif not state['expander_analysis'].query and not state['expander_analysis'].is_query_generated:
            search_query=None
        else:
            raise ValueError(f"Inconsistent state: Value for is_query_generated is not algined with Value for search_query.")
            
        if search_query is not None:
            results=await utils.search_chroma_async(query_text=search_query, n_results=5)

        if state['improved_search']:
            results = utils.merge_retrieved_results(state['retrieved_results'], results)
        return {
            "retrieved_results": results,
            "improved_search": False
        }
    return retrieval_node

def make_analyzer_node(llm_analyzer):
    async def analyzer_node(state: State):
        analyzer_chat_prompt=analyzer_prompt.analyzer_chat_prompt

        user_input=utils.make_final_message(state['messages'])
        expander_reasoning=state['expander_analysis'].reasoning
        expander_division_reason=state['expander_analysis'].division_reason
        expander_title_reason=state['expander_analysis'].title_reason
        expander_query=state['expander_analysis'].query
        expander_note_for_analyzer=state['expander_analysis'].note_for_analyzer
        expander_clarification_question=state['expander_analysis'].clarification_question
        retrieved_results=state['retrieved_results']

        analyzer_formatted_messages=analyzer_chat_prompt.format_messages(
                user_input=user_input,
                expander_reasoning=expander_reasoning,
                expander_division_reason=expander_division_reason,
                expander_title_reason=expander_title_reason,
                expander_query=expander_query,
                expander_note_for_analyzer=expander_note_for_analyzer,
                expander_clarification_question=expander_clarification_question,
                retrieved_results=retrieved_results,
                improved_search_counter=state['improved_search_count']
        )
        
        improved_search=False
        count=state['improved_search_count']
        
        analyzer_raw_response=await llm_analyzer.ainvoke(analyzer_formatted_messages)
            
        analyzer_result=schemas.AnalyzerOutputSchema.model_validate(analyzer_raw_response)
        if analyzer_result.status=="IMPROVED_SEARCH" and count>0:
            improved_search=True
            count=count-1       
            return {
                "analyzer_analysis": analyzer_result,
                "improved_search": improved_search,
                "improved_search_count": count            # It is decreased if improved_search 
            }
        return {
            "messages": [AIMessage(content=analyzer_result.user_message)],
            "analyzer_analysis": analyzer_result,
            "improved_search": False,
            "improved_search_count": count
        }
    return analyzer_node

def make_improved_search_router():
    def improved_search_router(state: State):
        if state['improved_search'] and state['improved_search_count']==0:
            return "retrieval_node"
        else:
            return "more_info_node"
    return improved_search_router
    
def make_more_info_node():
    def more_info_node(state: State) :
        current_status=state['analyzer_analysis'].status
#        assert current_status!="IMPROVED_SEARCH", "Improved_search must have resolved earlier."        
        if current_status=="MORE_INFO":
            clarification_response=interrupt(state['analyzer_analysis'].user_message)
            return {                          # In the return from this node only messages remain everything else needs to be cleared/reset
                "messages": [HumanMessage(content=clarification_response)],
                "expander_analysis": None,
                "retrieved_results": None,
                "analyzer_analysis": None,
                "improved_search": False,
                "improved_search_count": 1
                }
        else:           # When status == MATCH_FOUND
            return {}  
    return more_info_node 
    
def make_more_info_router():
    def more_info_router(state: State):
        analysis = state.get("analyzer_analysis")
        if analysis is None:
            return "expander_node"
        if analysis.status == "MATCH_FOUND" or (analysis.status=="IMPROVED_SEARCH" and state['improved_search_count']<=0):
            return END
        else:   # when status == MORE_INFO.   IMPROVED_SEARCH will not reach here
            return "expander_node"
    return more_info_router
    
    
def build_app_graph(api_key, model: str, checkpointer = None):
    if model=="groq":
        llm=ChatGroq(model="openai/gpt-oss-20b", temperature=0.01, max_retries=3, api_key=api_key, reasoning_effort="low")
    else:
        llm = ChatGoogleGenerativeAI(model="gemini-3.6-flash", api_key=api_key, max_retries=3, temperature=0.01, reasoning_effort="low")
        
    llm_expander=llm.with_structured_output(schemas.ExpanderOutputSchema, method="json_schema")
    llm_analyzer=llm.with_structured_output(schemas.AnalyzerOutputSchema, method="json_schema")
    
    expander_node = make_expander_node(llm_expander)
    retrieval_node = make_retrieval_node()
    analyzer_node = make_analyzer_node(llm_analyzer)
    improved_search_router = make_improved_search_router()
    more_info_node = make_more_info_node()
    more_info_router = make_more_info_router()
    
    
    builder = StateGraph(State)
    builder.add_node("expander_node", expander_node)
    builder.add_node("analyzer_node", analyzer_node)
    builder.add_node("retrieval_node", retrieval_node)
    builder.add_node("more_info_node", more_info_node)
    
    builder.add_edge("expander_node","retrieval_node")
    builder.add_edge("retrieval_node","analyzer_node")
    builder.add_conditional_edges("analyzer_node",improved_search_router, {"more_info_node": "more_info_node", "retrieval_node": "retrieval_node"})
    builder.add_conditional_edges("more_info_node", more_info_router, {"expander_node": "expander_node", END: END})

    builder.set_entry_point("expander_node")
    if checkpointer is not None:
        graph = builder.compile(checkpointer=checkpointer)
    else:
        graph = builder.compile()
    return graph

checkpointer = AsyncPostgresSaver(checkpointer_pool)

groq_app_graph = build_app_graph(settings.groq_app_api_key,"groq", checkpointer)
gemini_app_graph = build_app_graph(settings.gemini_app_api_key, "gemini", checkpointer)

config={"configurable": {"thread_id": uuid.uuid4()}}


# Just for testing.You can use it to understand the behaviour of interrupt otherwise ignore
'''
import asyncio
user_input=input("Enter the job description: ")
initial_input_state={
    "messages": [HumanMessage(content=user_input)],
    "expander_analysis": None,
    "retrieved_results": None,
    "analyzer_analysis": None,
    "improved_search": False,
    "improved_search_count": 0
}
test_graph=builder.compile()
async def call_graph(input_state):
    result = await test_graph.ainvoke(input_state)
    return result
result=asyncio.run(call_graph(initial_input_state))

while True:
    if "__interrupt__" in result:
        user_response=input(f"{result['__interrupt__'][0].value}:")
    
        result=asyncio.run(call_graph(Command(resume=user_response)))
        break
    else:
        pass
        
print("Ok till now")
print("/n")
print(result)

# print("Detailed Analyzer Response:")
# print(json.dumps(result['analyzer_response'], indent=4))
'''