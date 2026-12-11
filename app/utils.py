import groq
from pydantic import BaseModel
import time
from langgraph.types import Command
import uuid
from typing import List, Optional, Literal
from .config import settings, EMBEDDINGS_PATH
from .src.graph import groq_app_graph, gemini_app_graph
from .src.utils import groq_state
from . import schemas
    

def parse_uuid(value: str) -> Optional[uuid.UUID]:
    try:
        return uuid.UUID(value)
    except:
        return None
    

def can_use_groq() -> bool:
    if groq_state["can_use"]:
        return True 
    now = time.time()
    if now>=groq_state["tokens_reset_at"]:
        groq_state["can_use"]=True
        return True 
    else:
        return False

async def invoke_graph(initial_state, config):
    if can_use_groq():
        try:
            print("using groq_graph")
            response = await groq_app_graph.ainvoke(initial_state, config, durability="exit")
            print("graph complete")
            return response
        except Exception as e:
            print(str(e))
            if isinstance(e, groq.RateLimitError):
                groq_state["can_use"]=False
                groq_state["tokens_reset_at"] = time.time() + 3600
            else:
                raise 
    try:
        print("using gemini")
        response = await gemini_app_graph.ainvoke(initial_state, config, durability="exit")
        print("graph complete")
        return response
    except Exception as e:
        print(e)
        raise schemas.AppError(message="gemini unavilable/token limit reached", status_code=429)


async def resume_graph(user_message, config):
    if can_use_groq():
        try:
            response = await groq_app_graph.ainvoke(Command(resume=user_message), config=config, durability="exit")
            return response
        except Exception as e:
            if isinstance(e, groq.RateLimitError):
                groq_state["can_use"] = False
                groq_state["tokens_reset_at"] = time.time() + 3600
            else:
                raise
    try:        
        curr_state = await gemini_app_graph.aget_state(config=config)
    except Exception as e:
        print(e)
        raise schemas.AppError(message="checkpointer database error", status_code=500)
    
    try:
        next_nodes = curr_state.next or ()
        if "more_info_node" in next_nodes:
            response = await gemini_app_graph.ainvoke(Command(resume=user_message), config=config, durability="exit")
        elif next_nodes:
            response = await gemini_app_graph.ainvoke(None, config=config, durability="exit")
        else:
            response = curr_state.values
        return response
    except Exception as e:
        print(e)
        raise schemas.AppError(message="gemini unavilable/token limit reached", status_code=429)
    