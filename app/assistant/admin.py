"""Offline administration: provision a bearer credential or atomically replace a policy corpus."""
import argparse
import secrets
import uuid
from pathlib import Path

from app.assistant.db import database, digest, execute


def ingest(tenant, directory):
    from pypdf import PdfReader
    passages = []
    for path in sorted(directory.glob("*.pdf")):
        if path.stat().st_size > 20_000_000:
            raise ValueError(f"Oversized PDF: {path.name}")
        reader = PdfReader(path)
        for number, page in enumerate(reader.pages, 1):
            lines = (page.extract_text() or "").splitlines()
            if lines and " ".join(lines[0].split()) == "EXAMPLE COMPANY / SAMPLE POLICY":
                lines = [line for line in lines[2:] if not line.startswith("Training material")]
            words = " ".join(lines).split()
            if not words:
                raise ValueError(f"Page needs OCR: {path.name}, page {number}")
            for chunk, offset in enumerate(range(0, len(words), 150)):
                passages.append((path.name, number, chunk, " ".join(words[offset:offset+180])))
                if offset+180 >= len(words):
                    break
    if not passages:
        raise ValueError("Provide a directory with approved, text-based PDFs.")
    with database().begin() as conn:
        execute(conn, """INSERT INTO assistant.corpus VALUES (:tenant,:revision)
            ON CONFLICT(tenant) DO UPDATE SET revision=excluded.revision""", tenant=tenant, revision=uuid.uuid4())
        execute(conn, "DELETE FROM assistant.passage WHERE tenant=:tenant", tenant=tenant)
        execute(conn, "DELETE FROM assistant.answer_cache WHERE tenant=:tenant", tenant=tenant)
        for doc, page, chunk, content in passages:
            execute(conn, """INSERT INTO assistant.passage(tenant,document,page,chunk,content)
                VALUES (:tenant,:doc,:page,:chunk,:content)""", tenant=tenant, doc=doc,
                    page=page, chunk=chunk, content=content)
    return len(passages)


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    user = commands.add_parser("user")
    user.add_argument("tenant")
    user.add_argument("employee")
    user.add_argument("--display-name")
    user.add_argument("--invoice-editor", action="store_true")
    docs = commands.add_parser("ingest")
    docs.add_argument("tenant")
    docs.add_argument("directory", type=Path)
    args = parser.parse_args()
    if args.command == "ingest":
        print(f"Indexed {ingest(args.tenant, args.directory)} passages.")
        return
    token = secrets.token_urlsafe(40)
    with database().begin() as conn:
        execute(conn, """INSERT INTO assistant.principal
            (tenant,employee,display_name,token_hash,can_edit_invoices)
            VALUES (:tenant,:employee,:display_name,:hashed,:editor)""",
                tenant=args.tenant, employee=args.employee,
                display_name=args.display_name or args.employee,
                hashed=digest(token), editor=args.invoice_editor)
    print(token)


if __name__ == "__main__":
    main()
