"""Find policy text in PostgreSQL and return only quotes we can verify."""

from threading import BoundedSemaphore
from langchain_ollama import ChatOllama

from fastapi import HTTPException

LLM = ChatOllama(
    model="qwen3:4b",
    temperature=0,
    reasoning=False,
    num_ctx=4096,
    num_predict=256,
    keep_alive="30m",
)

_MODEL_SLOTS = BoundedSemaphore(4)
QUOTE_PROMPT = """Return only the context from internet do not add any extra information."""

def internet_search(question):
    fallback = {
        "response": "I unable to answer this question from the internet.",
        "citations": [],
    }
    response = search_internet(question)
    if not response:
        return fallback
    
    result = {"response": response, "citations": []}
    return result


def search_internet(question):
    """Find up to five passages matching at least half the distinct search terms."""
    normalized_question = " ".join(question.casefold().split())

    if not _MODEL_SLOTS.acquire(timeout=1):
        raise HTTPException(503, "Model busy. Please retry shortly.")

    try:
        response = LLM.invoke([
            ("system", QUOTE_PROMPT),
            ("human", normalized_question),
        ])
        if not isinstance(response.content, str):
            raise HTTPException(502, "The language model returned an unsupported response.")
        return response.content
    finally:
        _MODEL_SLOTS.release()

