"""Explicit business tools. Each mutation receives an authenticated actor and an open transaction."""
import re
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from fastapi import HTTPException

from app.repositories.assistant_tools import INVOICE_FIELDS, invoice_row, room_exists

REQUIRED = {
    "invoice_read": ("invoice_id",),
    "invoice_update": ("invoice_id",),
    "leave_apply": ("kind", "start_date", "end_date"),
    "meeting_book": ("room", "title", "starts_at", "ends_at"),
    "attendance_mark": ("employee_id", "working_date", "working_hours", "working_location"),
}
QUESTIONS = {
    "invoice_id": "Which invoice ID?", "column": "Which field: status, due date, or total amount?",
    "status": "What should the new status be?", "due_date": "What is the new due date (YYYY-MM-DD)?",
    "total_amount": "What is the new total amount?", "kind": "Annual or sick leave?",
    "start_date": "What is the first day of leave (YYYY-MM-DD)?",
    "end_date": "What is the last day of leave (YYYY-MM-DD)?", "room": "Which room should I reserve?",
    "title": "What is the meeting title?", "starts_at": "When does it start? Include the timezone offset.",
    "ends_at": "When does it end? Include the timezone offset.",
    "employee_id": "Which employee ID?", 
    "working_date": "Which date (YYYY-MM-DD)?",
    "working_hours": "How many hours you worked on that date?",
    "working_location": "Tell me you working location from Office or Home?",
}


def clean(field, raw):
    if type(raw) is not str:
        raw = str(raw)
    value = raw.strip()
    if not value or len(value) > 160 or not value.isprintable():
        raise ValueError
    if field == "total_amount":
        try:
            amount = Decimal(value)
            if not amount.is_finite() or not 0 <= amount < 10**12 or amount != amount.quantize(Decimal(".01")):
                raise ValueError
            return format(amount, ".2f")
        except InvalidOperation as exc:
            raise ValueError from exc
    if field in ("due_date", "start_date", "end_date"):
        return date.fromisoformat(value).isoformat()
    if field in ("starts_at", "ends_at"):
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is None:
            raise ValueError
        return dt.astimezone(timezone.utc).isoformat()
    if field == "kind":
        value = value.lower()
        if value not in ("annual", "sick"):
            raise ValueError
    if field == "invoice_id" and not re.fullmatch(r"[\w.-]{1,80}", value):
        raise ValueError
    return value


def clarification(plan, field, prefix=""):
    return {"type": "clarification", "id": str(uuid.uuid4()), "plan": plan, "field": field,
            "question": (prefix + " " + QUESTIONS[field]).strip()}


def prepare(conn, actor, plan):
    tool, fields = plan["tool"], plan["fields"]
    if tool == "invoice_update" and not actor["editor"]:
        raise HTTPException(403, "Invoice editor permission is required.")
    allowed = REQUIRED[tool] + (INVOICE_FIELDS if tool == "invoice_update" else ())
    # print(f"Allowed fields for {tool}: {allowed}")
    if fields.keys() - set(allowed):
        return None, "Please request one supported operation and specify the fields to change."
    for field in allowed:
        if field not in fields and field not in REQUIRED[tool]:
            continue
        try:
            fields[field] = clean(field, fields.get(field, ""))
        except ValueError:
            return clarification(plan, field), None
    version = None
    if tool.startswith("invoice_"):
        row = invoice_row(conn, actor, fields["invoice_id"])
        if not row:
            return None, "Invoice not found or unavailable to this account."
        if tool == "invoice_read":
            return None, (f"Invoice {row['invoice_id']}: status {row['status']}, "
                          f"amount {row['total_amount']}, due {row['due_date'] or 'unspecified'}.")
        if not set(fields).intersection(INVOICE_FIELDS):
            return clarification(plan, "column"), None
        version = row["version"]
    if tool == "leave_apply":
        if fields["end_date"] < fields["start_date"]:
            return clarification(plan, "end_date", "The end precedes the start."), None
    if tool == "meeting_book":
        start, end = (datetime.fromisoformat(fields[k]) for k in ("starts_at", "ends_at"))
        if start <= datetime.now(timezone.utc):
            return clarification(plan, "starts_at", "Choose a future start."), None
        if not timedelta(0) < end-start <= timedelta(hours=8):
            return clarification(plan, "ends_at", "Choose a duration of up to eight hours."), None
        if not room_exists(conn, actor, fields["room"]):
            return clarification(plan, "room", "That room is unavailable."), None
    if tool == "attendance_mark":
        fields["working_date"] = datetime.fromisoformat(fields["working_date"]).date()
        fields["working_hours"] = float(fields["working_hours"])
        if fields["working_date"] > date.today():
            return clarification(plan, "working_date", "Choose a date that is not in the future."), None
        if fields["working_date"] < date.today() - timedelta(days=30):
            return clarification(plan, "working_date", "Choose a date within the last 30 days."), None
        if not isinstance(fields["working_hours"], (int, float)):
            return clarification(plan, "working_hours", "Choose a number of hours between 0 and 24."), None
        if fields["working_hours"] <= 0 or fields["working_hours"] > 24:
            return clarification(plan, "working_hours", "Choose a number of hours between 0 and 24."), None
    summary = ", ".join(f"{k.replace('_',' ')} = {v}" for k,v in fields.items())
    verb = {"invoice_update": "Update invoice", "leave_apply": "Submit leave request",
            "meeting_book": "Reserve meeting room", "attendance_mark": "Mark attendance"}[tool]
    return {"type": "approval", "id": str(uuid.uuid4()), "plan": plan, "version": version,
            "question": f"{verb}: {summary}?"}, None
