"""Authenticated chat API. Only confirmed, owner-bound proposals can reach write tools."""
import hmac
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import JSONResponse

from app.assistant import actions
from app.repositories.assistant_tools import apply
from app.assistant.db import database, digest, encode, execute
from app.assistant.workflow import graph
from app.assistant.http import RequestLimits

app = FastAPI(title="Company Assistant", version="1.0")
app.add_middleware(RequestLimits)
bearer = HTTPBearer(auto_error=False)
log = logging.getLogger(__name__)
Key = Annotated[uuid.UUID, Header(alias="Idempotency-Key")]


class Chat(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    conversation_id: uuid.UUID
    message: str = Field(min_length=1, max_length=2000)
    interrupt_id: uuid.UUID | None = None


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    interrupt_id: uuid.UUID
    approved: StrictBool


@app.exception_handler(SQLAlchemyError)
def database_error(request, exc):
    log.error("Database operation failed: %s", type(exc).__name__)
    return JSONResponse({"detail": "Database unavailable. Retry using the same request key."}, status_code=503)


def identity(credential: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
    if credential is None or len(credential.credentials) > 256:
        raise HTTPException(401, "Bearer credential required.")
    # HTTPBearer has already separated the scheme ("Bearer") from the token.
    token = credential.credentials
    token_hash = digest(token)

    with database().begin() as conn:
        employee_result = execute(
            conn,
            """
            SELECT tenant, employee, COALESCE(NULLIF(display_name, ''), employee) AS display_name,
                   can_edit_invoices AS editor
            FROM assistant.principal
            WHERE active AND token_hash = :token_hash
            """,
            token_hash=token_hash,
        )
        employee_rows = employee_result.mappings()
        actor = employee_rows.one_or_none()
        if actor is None:
            raise HTTPException(401, "Invalid credential.")

        # Count this employee's requests in the current calendar minute.
        quota_result = execute(
            conn,
            """
            INSERT INTO assistant.quota (tenant, employee, minute, calls)
            VALUES (:tenant, :employee, date_trunc('minute', now()), 1)
            ON CONFLICT (tenant, employee, minute)
            DO UPDATE SET calls = assistant.quota.calls + 1
            RETURNING calls
            """,
            tenant=actor["tenant"],
            employee=actor["employee"],
        )
        calls = quota_result.scalar_one()
    if calls > 60:
        raise HTTPException(429, "Too many requests.", headers={"Retry-After": "60"})
    return dict(actor)


Actor = Annotated[dict, Depends(identity)]


def conversation(conn, cid, actor, lock=False):
    row = execute(conn, """SELECT version,pending,last_invoice,last_policy FROM assistant.conversation
        WHERE id=:cid AND tenant=:tenant AND employee=:employee""" + (" FOR UPDATE" if lock else ""),
                  cid=cid, **actor).mappings().one_or_none()
    if row is None:
        raise HTTPException(404, "Conversation unavailable.")
    return row


def replay(conn, cid, key, fingerprint):
    row = execute(conn, """SELECT fingerprint,response FROM assistant.turn
        WHERE conversation=:cid AND request_id=:key""", cid=cid, key=key).mappings().one_or_none()
    if row and not hmac.compare_digest(row["fingerprint"], fingerprint):
        raise HTTPException(409, "Request key already used for different input.")
    return row["response"] if row else None


def public_pending(cid, pending):
    value = {k: pending[k] for k in ("type", "question", "field", "expires_at") if k in pending}
    return {"conversation_id": str(cid), "status": "interrupted",
            "interrupts": [{"id": pending["id"], "value": value}]}


def advance(conn, actor, pending, body, fresh, cid):
    plan = None
    if pending:
        if body.interrupt_id is None or str(body.interrupt_id) != pending["id"]:
            raise HTTPException(409, "Supply the current interrupt ID.")
        if datetime.fromisoformat(pending["expires_at"]) <= datetime.now(timezone.utc):
            return None, {"response": "This request expired. Start a fresh request."}, None
        if isinstance(body, Decision):
            if pending["type"] != "approval":
                raise HTTPException(409, "This prompt requires a clarification.")
            outcome, message = ("rejected", "Request rejected.")
            if body.approved:
                outcome, message = apply(conn, actor, pending)
            plan = pending["plan"]
            execute(conn, """INSERT INTO assistant.audit(action_id,tenant,employee,action,conversation,decision,proposal)
                VALUES (:id,:tenant,:employee,:action,:cid,:decision,CAST(:proposal AS jsonb))""",
                    **actor, id=pending["id"], action=plan["tool"], cid=cid, decision=outcome, proposal=encode(plan))
            return None, {"response": message, "outcome": outcome}, plan["fields"].get("invoice_id")
        if body.message.casefold() == "cancel":
            return None, {"response": "Request cancelled."}, None
        if pending["type"] != "clarification":
            raise HTTPException(409, "Submit an approval decision for this prompt.")
        plan, field = pending["plan"], pending["field"]
        if field == "column":
            field = body.message.lower().replace(" ", "_")
            if field not in actions.INVOICE_FIELDS:
                return actions.clarification(plan, "column"), {}, None
            return actions.clarification(plan, field), {}, None
        plan["fields"][field] = body.message
    elif isinstance(body, Decision) or body.interrupt_id:
        raise HTTPException(409, "There is no matching pending request.")
    elif fresh.get("result"):
        return None, fresh["result"], None
    else:
        plan = fresh["plan"]
    if plan["tool"] not in actions.REQUIRED:
        return None, {"response": "Ask a policy question or request one invoice, leave, or meeting action."}, None
    next_prompt, message = actions.prepare(conn, actor, plan)
    return next_prompt, {"response": message}, plan["fields"].get("invoice_id")


def plan_new_message(body, actor, conversation_state):
    """Interpret a new message. Replies and approvals use the already saved plan."""
    if not isinstance(body, Chat):
        return {}
    if conversation_state["pending"] or body.interrupt_id:
        return {}

    return graph.invoke({
        "message": body.message,
        "tenant": actor["tenant"],
        "last_invoice": conversation_state["last_invoice"],
        "last_policy": conversation_state["last_policy"],
        "last_attendance_date": conversation_state.get("last_attendance_date"),
    })


def load_active_actor(conn, actor):
    result = execute(
        conn,
        """
        SELECT tenant, employee, can_edit_invoices AS editor
        FROM assistant.principal
        WHERE tenant = :tenant AND employee = :employee AND active
        """,
        tenant=actor["tenant"],
        employee=actor["employee"],
    )
    current_actor = result.mappings().one_or_none()
    if current_actor is None:
        raise HTTPException(403, "Account unavailable.")
    return current_actor


def update_conversation(conn, cid, pending, invoice, policy_question):
    pending_json = encode(pending) if pending else None
    execute(
        conn,
        """
        UPDATE assistant.conversation
        SET version = version + 1,
            pending = CAST(:pending AS jsonb),
            last_invoice = COALESCE(:invoice, last_invoice),
            last_policy = :policy
        WHERE id = :cid
        """,
        cid=cid, pending=pending_json, invoice=invoice, policy=policy_question,
    )


def record_turn(conn, cid, key, fingerprint, position, body, response):
    if isinstance(body, Chat):
        user_text = body.message
    elif body.approved:
        user_text = "Approve"
    else:
        user_text = "Reject"

    execute(
        conn,
        """
        INSERT INTO assistant.turn
            (conversation, request_id, fingerprint, position, user_text, response)
        VALUES (:cid, :key, :fingerprint, :position, :user_text, CAST(:response AS jsonb))
        """,
        cid=cid, key=key, fingerprint=fingerprint, position=position,
        user_text=user_text, response=encode(response),
    )


def turn(cid, body, actor, key):
    """Handle one chat message or approval in an existing conversation."""
    request_type = type(body).__name__
    request_json = encode(body.model_dump())
    fingerprint = digest(request_type + request_json)

    # Read the starting state. A completed retry already has an answer.
    with database().connect() as conn:
        before = conversation(conn, cid, actor)
        saved_response = replay(conn, cid, key, fingerprint)
        if saved_response is not None:
            return saved_response

    # Release the first connection before running the potentially slow workflow.
    fresh = plan_new_message(body, actor, before)
    print(f"Fresh plan for {request_type}: {fresh}")

    # Apply the action and save its history together in one transaction.
    with database().begin() as conn:
        current_actor = load_active_actor(conn, actor)
        current = conversation(conn, cid, actor, lock=True)


        # Another request may have finished while we were planning or waiting for the lock.
        saved_response = replay(conn, cid, key, fingerprint)
        if saved_response is not None:
            return saved_response
        if current["version"] != before["version"]:
            raise HTTPException(409, "Conversation advanced. Refresh its current state.")
        
        pending, answer, invoice = advance(conn, current_actor, current["pending"], body, fresh, cid)
        if pending:
            expires_at = datetime.now(timezone.utc) + timedelta(minutes=30)
            pending["expires_at"] = expires_at.isoformat()
            response = public_pending(cid, pending)
        else:
            response = {"status": "completed", "conversation_id": str(cid), "result": answer}

        policy_question = fresh.get("question") if answer.get("citations") else None
        update_conversation(conn, cid, pending, invoice, policy_question)
        record_turn(conn, cid, key, fingerprint, current["version"] + 1, body, response)
        return response


@app.get("/me")
def current_user(actor: Actor):
    return {"employee_name": actor["display_name"]}


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/ready")
def ready():
    with database().connect() as conn:
        execute(conn, "SELECT 1 FROM assistant.conversation LIMIT 0")
    return {"status": "ready"}


@app.post("/new_conversation", status_code=201)
def new_conversation(actor: Actor):
    cid = uuid.uuid4()
    with database().begin() as conn:
        execute(conn, "INSERT INTO assistant.conversation(id,tenant,employee) VALUES (:cid,:tenant,:employee)",
                cid=cid, **actor)
    return {"conversation_id": str(cid)}


@app.get("/conversations/{conversation_id}")
def get_conversation(conversation_id: uuid.UUID, actor: Actor):
    with database().connect() as conn:
        current = conversation(conn, conversation_id, actor)
        rows = execute(conn, """SELECT user_text,response FROM assistant.turn WHERE conversation=:cid
            AND position<=:version ORDER BY position DESC LIMIT 30""", cid=conversation_id,
                       version=current["version"]).mappings().all()
    response = {"status": "ready", "conversation_id": str(conversation_id)}
    if current["pending"]:
        response = public_pending(conversation_id, current["pending"])
    response["history"] = [dict(row) for row in reversed(rows)]
    return response


@app.post("/chat")
def chat(body: Chat, actor: Actor, idempotency_key: Key):
    return turn(body.conversation_id, body, actor, idempotency_key)


@app.post("/approval_status")
def approve(conversation_id: uuid.UUID, body: Decision, actor: Actor, idempotency_key: Key):
    return turn(conversation_id, body, actor, idempotency_key)
