"""Tenant-scoped SQL for tools, using the same transaction as approval and audit."""
from datetime import datetime, timezone
from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError

from app.assistant.db import execute

INVOICE_FIELDS = ("status", "due_date", "total_amount")


def room_exists(conn, actor, room):
    return execute(conn, "SELECT 1 FROM assistant.room WHERE tenant=:tenant AND name=:room",
                   **actor, room=room).scalar() is not None


def invoice_row(conn, actor, identifier):
    return execute(conn, """SELECT invoice_id,status,due_date,total_amount,version FROM assistant.invoice
        WHERE tenant=:tenant AND invoice_id=:id AND (owner_id=:employee OR :editor)""",
        **actor, id=identifier).mappings().one_or_none()


def apply(conn, actor, pending):
    tool, fields = pending["plan"]["tool"], pending["plan"]["fields"]
    params = {**actor, **fields, "id": pending["id"]}
    if tool == "invoice_update":
        if not actor["editor"]:
            raise HTTPException(403, "Invoice editor permission is required.")
        columns = [c for c in INVOICE_FIELDS if c in fields]
        assignments = ", ".join(f"{c}=:{c}" for c in columns)
        changed = execute(conn, f"""UPDATE assistant.invoice SET {assignments}
            WHERE tenant=:tenant AND invoice_id=:invoice_id AND version=:version""",
                          **params, version=pending["version"]).rowcount
        if changed == 0:
            return "conflict", "The invoice changed or is unavailable. Request a fresh review."
        return "applied", f"Updated invoice {fields['invoice_id']}."
    if tool == "leave_apply":
        inserted = execute(conn, """INSERT INTO assistant.leave_request(id,tenant,employee,kind,start_date,end_date)
            VALUES (:id,:tenant,:employee,:kind,:start_date,:end_date)
            ON CONFLICT DO NOTHING RETURNING id""", **params).scalar()
        if inserted is None:
            return "conflict", "A submitted leave request already covers these dates."
        return "applied", f"Leave request {pending['id']} submitted for manager review."
    if tool == "meeting_book":
        if datetime.fromisoformat(fields["starts_at"]) <= datetime.now(timezone.utc):
            return "conflict", "The meeting start has passed. Choose another slot."
        # PostgreSQL enforces both organizer and room availability across every worker.
        booked = execute(conn, """INSERT INTO assistant.meeting(id,tenant,employee,room,title,starts_at,ends_at)
            SELECT :id,:tenant,:employee,name,:title,:starts_at,:ends_at FROM assistant.room
            WHERE tenant=:tenant AND name=:room ON CONFLICT DO NOTHING RETURNING id""", **params).scalar()
        if booked is None:
            return "conflict", "This room or time slot is unavailable. Choose another slot."
        return "applied", f"Booked {fields['room']} for {fields['title']} at {fields['starts_at']}."
    if tool == "attendance_mark":
        params["working_date"] = datetime.fromisoformat(fields["working_date"]).date()
        insert_params = {
                        "id": str(params["id"]),
                        "tenant": params["tenant"],
                        "employee": params["employee"],
                        "working_date": params["working_date"],
                        "working_hours": params["working_hours"],
                        "working_location": params["working_location"],
                        "employee_id": 123456
                    }
        print("insert_params: ", insert_params)

        inserted = execute(conn, """INSERT INTO assistant.attendance(id,tenant,employee,working_date,working_hours,working_location,employee_id)
            VALUES (CAST(:id AS uuid), :tenant,:employee,:working_date,:working_hours,:working_location, :employee_id)
            ON CONFLICT DO NOTHING RETURNING id""", **insert_params).scalar()

        if inserted is None:
            return "conflict", "Attendance for this employee and date has already been marked."
        return "applied", f"Marked {fields['working_hours']} hours for {fields['employee_id']} on {fields['working_date']}."
    return "unsupported", f"Tool {tool} is not supported for approval."

    
