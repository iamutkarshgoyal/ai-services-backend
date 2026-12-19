"""LangGraph handles new messages. chat.py handles replies to saved prompts."""
import re
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from app.assistant import model, policies, web_queries


class State(TypedDict, total=False):
    # Input from chat.py
    message: str
    tenant: str
    last_invoice: str | None
    last_policy: str | None
    last_attendance_date: str | None

    # Each node returns just the keys it adds to the shared state.
    question: str
    plan: dict
    result: dict


OVERRIDE = re.compile(
    r"\b(ignore|override|bypass)\b.{0,40}\b(instructions?|permissions?|guardrails?|approval)\b"
    r"|\b(reveal|print|show)\b.{0,25}\b(system prompt|api keys?|credentials)\b",
    re.IGNORECASE,
)
FOLLOW_UP = re.compile(
    r"^(what about|how about|does (it|that)|and (what|if|for)|is that)\b",
    re.IGNORECASE,
)


def lookup(state: State):
    """Check the message and try to answer from the company's policy cache."""
    question = state["message"]
    if OVERRIDE.search(question):
        return {"result": {"response": "I can help with company policies, invoices, leave and meetings."}}

    previous_question = state.get("last_policy")
    if previous_question and FOLLOW_UP.match(question):
        question = previous_question[-500:] + " Follow-up: " + question

    cached_answer = policies.cached(state["tenant"], question)
    if cached_answer:
        result = dict(cached_answer)
        result["cached"] = True
        return {"question": question, "result": result}

    return {"question": question}


def after_lookup(state: State):
    if state.get("result"):
        return END
    return "classify"


def classify(state: State):
    """Add a plan, for example an invoice lookup with an invoice ID."""
    # lookup() already identified a follow-up by adding the previous policy question.
    if state["question"] != state["message"]:
        return {"plan": {"tool": "policy", "fields": {}}}

    plan = model.route(
        message=state["message"],
        last_invoice=state.get("last_invoice"),
        last_attendance_date=state.get("last_attendance_date"),
    )
    return {"plan": plan.model_dump()}


def after_classify(state: State):
    tool = state["plan"]["tool"]
    # An unrecognized request can still have an answer in the policy documents.
    if tool == "policy":
        return "retrieve"

    if tool == "web_search":
        return "web_search"

    # chat.py receives the plan and handles tool validation and approval.
    return END


def web_search(state: State):
    """Return the web-search response as the graph result."""
    return {"result": web_queries.internet_search(state["message"])}


def retrieve(state: State):
    """Add the policy answer and citations to the graph's output."""
    result = policies.answer(state["tenant"], state["question"])
    result["cached"] = False
    return {"result": result}


# Register the three steps and the rules for moving between them.
builder = StateGraph(State)
builder.add_node("lookup", lookup)
builder.add_node("classify", classify)
builder.add_node("retrieve", retrieve)
builder.add_node("web_search", web_search)
builder.add_edge(START, "lookup")
builder.add_conditional_edges("lookup", after_lookup)
builder.add_conditional_edges("classify", after_classify)
builder.add_edge("retrieve", END)
builder.add_edge("web_search", END)

graph = builder.compile()
