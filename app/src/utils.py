import asyncio
import chromadb
from langchain_core.messages import BaseMessage, AIMessage, HumanMessage
from chromadb.utils import embedding_functions
from langchain_chroma import Chroma
from chromadb.utils import embedding_functions
import uuid
from typing import List, Optional, Literal
from groq import Groq
from ..config import settings, EMBEDDINGS_PATH


#groq tokens tracking
groq_client = Groq(api_key=settings.groq_app_api_key)
groq_state = {
    "can_use": True,
    "tokens_reset_at": 0.0
}


client = chromadb.PersistentClient(EMBEDDINGS_PATH)
default_ef=embedding_functions.DefaultEmbeddingFunction()
collection=client.get_collection("EmbeddingsV-0.2_all-MiniLM-L6-v2", embedding_function=default_ef)


async def search_chroma_async(query_text: str, n_results: int = 5):
    def blocking_search():
        return collection.query(query_texts=[query_text], n_results=n_results)
    results = await asyncio.to_thread(blocking_search)
    return results

def make_final_message(messages: List[BaseMessage]) -> str:
    final_message = ' '.join([msg.content for msg in messages if isinstance(msg, HumanMessage)])
    return final_message


def merge_retrieved_results(old: dict, new: dict):
    for key in ["distances", "documents", "metadatas", "ids"]:
        try:
            old[key][0].extend(new[key][0])
        except AttributeError:
            raise Exception("The retrieved_results do not have the necessary attributes")
        return old
   
def generate_initial_state(msg: str):
    initial_state_dict={
        "messages":[HumanMessage(content=msg)],
        "expander_analysis": None,
        "retrieved_results": None,
        "analyzer_response": None,
        "improved_search": False,
        "improved_search_count": 1
    }
    return initial_state_dict
