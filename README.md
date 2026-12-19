# Company assistant

A FastAPI chatbot for company policy questions, invoice lookup and updates, leave applications, and internal room reservations. Run the browser UI at `/` or use Swagger at `/docs`.

## Run locally

Prerequisites: Python 3.14, uv, PostgreSQL with the standard btree_gist extension available, and an Ollama server. Use a new development database. The scripts assume PostgreSQL's default READ COMMITTED isolation. The implementation has been exercised on PostgreSQL 14.

1. Install application dependencies with `uv sync --locked`. Install the PDF reader into the same environment with `uv pip install -r policies/requirements.txt` (ingestion only).
2. Copy `.env.example` to `.env`. Set `DATABASE_URL` to the runtime account's PostgreSQL SQLAlchemy URL. Set `OLLAMA_URL` and `OLLAMA_MODEL` if needed. Start Ollama and run `ollama pull qwen3:4b` for the default model.
3. As database owner, apply the schema and display-name migration. The server never creates tables at startup. Provision separate PostgreSQL login roles for administration and runtime in your normal credential store. The runtime login must have CONNECT on the database. Use a libpq URL (starting with postgresql://) for psql. In the examples below, ADMIN_DB_URL is that URL and ADMIN_SQLALCHEMY_URL is the admin connection URL for the Python CLI.

```bash
psql "$ADMIN_DB_URL" -v ON_ERROR_STOP=1 -f sql/001_assistant.sql
psql "$ADMIN_DB_URL" -v ON_ERROR_STOP=1 -f sql/003_principal_display_name.sql
psql "$ADMIN_DB_URL" -v ON_ERROR_STOP=1 -v runtime_role=assistant_runtime -f sql/runtime_grants.sql
DATABASE_URL="$ADMIN_SQLALCHEMY_URL" uv run --no-sync python -m app.assistant.admin user demo sam --display-name "Sam Smith" --invoice-editor
DATABASE_URL="$ADMIN_SQLALCHEMY_URL" uv run --no-sync python -m app.assistant.admin ingest demo policies
psql "$ADMIN_DB_URL" -v ON_ERROR_STOP=1 -f sql/demo.sql
uv run --no-sync uvicorn app.main:app --host 127.0.0.1 --port 8000
```

The user command prints a new high-entropy employee token once. Paste it into the browser UI at http://127.0.0.1:8000 or into Swagger's Authorize dialog. Store it as a secret. `--display-name` sets the name shown in the browser greeting; it defaults to the employee identifier. Omit `--invoice-editor` for a normal employee. Revoke access by setting that principal's active flag to false. Use HTTPS for remote access.

For an existing database, apply `sql/003_principal_display_name.sql` and rerun `sql/runtime_grants.sql` as the database owner before deploying this version. Existing employees will temporarily see their employee identifier in the greeting; update `assistant.principal.display_name` with their preferred names.

The new schema isolates tenant-scoped records in `assistant.*`. To use existing public.invoices data, explicitly map each record to its company and owner during import. Legacy invoice and policy demonstration modules are outside this application's request path.

## Try these conversations

| Message | Expected flow |
|---|---|
| How many days per week may employees work remotely? | Returns relevant policy text with PDF and page. Ask the same question again to see a cache hit in the API. |
| Change invoice INV-1001 to Paid. | Finance editor reviews the proposed fields. Approve or reject. Only approved writes commit. |
| Show invoice INV-1001. | An employee can read their own invoice. A finance editor can read invoices in their tenant. |
| Apply for annual leave. | Supply missing dates and confirm submission. The application goes to the database with status submitted. |
| Book room Birch for Planning. | Supply start and end timestamps with a timezone, e.g. 2030-06-10T10:00:00+05:30. Confirm the reservation. |

Leave submission records an application for subsequent manager review. The room calendar reserves a room and the organizer's time in PostgreSQL. External invitations, video links and HR/payroll synchronization require provider integrations. The bundled documents are fictional training policies.

## How a turn works

1. `app/api/routes/chat.py` authenticates the bearer token, binds the conversation to its employee and tenant, checks the request key, and loads the pending operation.
2. For a fresh turn, `app/assistant/workflow.py` runs a LangGraph that checks the policy cache, asks Ollama to propose one supported action, and routes policy questions to retrieval. PostgreSQL stores the durable conversation and pending decision. The graph handles routing for an individual turn.
3. `app/assistant/policies.py` searches tenant-specific PostgreSQL full-text indexes. Ingestion stores overlapping page chunks. The model selects evidence from retrieved text. The server accepts only exact candidate sentences and supplies the document name and page itself. Weak or missing evidence produces an abstention. This is English lexical retrieval. Synonyms and scanned PDFs require additional retrieval or OCR work.
4. `app/assistant/actions.py` checks allowed fields, collects missing values, and creates a time-limited proposal. A clarification resumes the stored plan without classifying the user's reply as a fresh task. Recent invoice ID and recent policy context support simple follow-ups.
5. `app/repositories/assistant_tools.py` applies confirmed actions. An invoice version check catches stale approvals. PostgreSQL exclusion constraints prevent overlapping meetings and leave applications, including concurrent submissions. The write, audit record, conversation advancement and idempotency receipt commit in one transaction.

### API contract

All business routes require `Authorization: Bearer <employee-token>`. Every chat turn and approval also requires a UUID in the `Idempotency-Key` header. Generate a new key for each intentional turn. Reuse it only when retrying the same HTTP request. Duplicate submissions return the saved response. A key reused with different input returns HTTP 409.

| Endpoint | Input and result |
|---|---|
| POST /new_conversation | Returns conversation_id. |
| GET /me | Returns the authenticated employee's display name. |
| POST /chat | JSON with conversation_id and message. For a pending clarification, include its interrupt_id and send the answer as message. Send cancel with the interrupt ID to abandon a proposal. |
| POST /approval_status?conversation_id=UUID | JSON with interrupt_id and boolean approved. Requires the latest approval for the same employee and conversation. |
| GET /conversations/{id} | Returns the current prompt and the latest 30 turns so a client can reconnect. |
| GET /health and /ready | Process liveness and database/schema readiness. |

For example, after receiving the clarification prompt, send:

```json
{"conversation_id":"<conversation UUID>","message":"INV-1001","interrupt_id":"<clarification UUID>"}
```

The response is either interrupted (interrupts with id, type and question) or completed (result.response, plus citations for policies or outcome for decisions). Handle a 409 by refreshing the conversation. On a transient 503 retry the same input and key. The browser keeps only the conversation ID in session storage. Re-enter your employee token after refresh to reopen it. The CLI and database migrations run separately from the web service.

## Guardrails and cost controls

- Trusted credentials establish employee identity, tenant and finance capability. Inputs and model output cannot override that identity. The model has no database credentials, raw SQL tool, shell or general network tool. Review text is built from the validated arguments that will be executed.
- Only the admin CLI ingests trusted text-based PDFs. Each ingestion replaces the tenant corpus atomically and changes its revision. Limit each corpus to documents readable by every employee in its tenant. Department-restricted policies need finer document authorization before ingestion.
- Exact normalized policy questions cache for one hour across a tenant and corpus revision. The key also includes the model and answer format. Repeats bypass model calls. Transactional data and tool decisions use live database reads and per-request retry receipts.
- Limits include a 16 KiB request body, 2,000-character messages, 60 authenticated requests per employee per minute, bounded model concurrency per worker, and model/database timeouts. Add ingress rate limits and TLS in deployment. An instruction-override filter is supplemental; authorization and confirmation remain mandatory regardless of model output.
- Each HTTP response carries a request ID. Logs record route, status and latency. Business writes record actor, proposed fields and decision in assistant.audit. Configure retention, backups, restore drills, access controls and alerting for your deployment. Run sql/maintenance.sql periodically with a maintenance credential. Approval prompts expire after 30 minutes. Audit and conversation receipts have separate retention requirements, determined by your organization.
- Disable external model tracing unless your organization has approved exporting employee messages. Evaluate retrieval with your own policy questions, adversarial content and unsupported questions before rollout. Production SSO, external integrations, load testing and an independent security review are deployment work.

## Verification

Use a separate database whose name starts with assistant_test_. Apply sql/001_assistant.sql to it first. The suite inserts uniquely scoped fixtures. Routing is mocked deterministically in integration tests, while HTTP handling, PostgreSQL transactions, retrieval, caching and concurrency run normally.

```bash
ASSISTANT_TEST_DATABASE_URL="$TEST_SQLALCHEMY_URL" uv run --no-sync python -m unittest discover -s tests -v
```
