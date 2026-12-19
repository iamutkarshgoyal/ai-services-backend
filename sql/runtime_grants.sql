-- psql -v runtime_role=assistant_runtime -f sql/runtime_grants.sql
-- The runtime role must already exist, without ownership, superuser, or membership in the owner role.
BEGIN;

GRANT USAGE ON SCHEMA assistant TO :"runtime_role";
GRANT SELECT ON assistant.conversation,assistant.quota,assistant.answer_cache,assistant.turn,
    assistant.corpus,assistant.passage,assistant.room,assistant.invoice, assistant.attendance TO :"runtime_role";
GRANT SELECT(id) ON assistant.leave_request,assistant.meeting, assistant.attendance TO :"runtime_role";
GRANT SELECT(tenant,employee,display_name,active,token_hash,can_edit_invoices)
    ON assistant.principal TO :"runtime_role";
GRANT INSERT,UPDATE ON assistant.conversation,assistant.quota,assistant.answer_cache, assistant.attendance TO :"runtime_role";
GRANT INSERT ON assistant.turn,assistant.leave_request,assistant.meeting,assistant.audit, assistant.attendance TO :"runtime_role";
GRANT UPDATE(status,total_amount,due_date) ON assistant.invoice TO :"runtime_role";


COMMIT;
