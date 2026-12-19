-- Run once as the schema owner. All chatbot business tables live in this schema.
BEGIN;
CREATE EXTENSION IF NOT EXISTS btree_gist;
CREATE SCHEMA assistant;
CREATE TABLE assistant.principal (
    tenant text NOT NULL, employee text NOT NULL, display_name text NOT NULL DEFAULT '',
    can_edit_invoices boolean NOT NULL DEFAULT false,
    token_hash char(64) NOT NULL UNIQUE, active boolean NOT NULL DEFAULT true,
    PRIMARY KEY (tenant, employee)
);
CREATE TABLE assistant.conversation (
    id uuid PRIMARY KEY, tenant text NOT NULL, employee text NOT NULL,
    version bigint NOT NULL DEFAULT 0, pending jsonb, last_invoice text, last_policy text,
    FOREIGN KEY (tenant, employee) REFERENCES assistant.principal
);
CREATE TABLE assistant.turn (
    conversation uuid REFERENCES assistant.conversation ON DELETE CASCADE, request_id uuid NOT NULL,
    fingerprint text NOT NULL, position bigint NOT NULL, user_text text NOT NULL, response jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (conversation, request_id), UNIQUE(conversation,position)
);
CREATE TABLE assistant.quota (
    tenant text, employee text, minute timestamptz, calls integer NOT NULL,
    PRIMARY KEY (tenant, employee, minute)
);
-- Identity and tenant are mandatory even for read-only invoice users.
CREATE TABLE assistant.invoice (
    tenant text, invoice_id text, owner_id text NOT NULL, status text NOT NULL,
    due_date date, total_amount numeric(14,2) NOT NULL CHECK(total_amount >= 0),
    version bigint NOT NULL DEFAULT 1, PRIMARY KEY(tenant, invoice_id),
    FOREIGN KEY(tenant, owner_id) REFERENCES assistant.principal
);
-- Count external edits too, so an approval cannot overwrite a newer invoice.
CREATE FUNCTION assistant.bump_invoice_version() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN NEW.version := OLD.version + 1; RETURN NEW; END;
$$;
CREATE TRIGGER invoice_changed BEFORE UPDATE ON assistant.invoice FOR EACH ROW
EXECUTE FUNCTION assistant.bump_invoice_version();
CREATE TABLE assistant.leave_request (
    id uuid PRIMARY KEY, tenant text NOT NULL, employee text NOT NULL, kind text NOT NULL,
    start_date date NOT NULL, end_date date NOT NULL CHECK(end_date >= start_date),
    status text NOT NULL DEFAULT 'submitted', FOREIGN KEY(tenant, employee) REFERENCES assistant.principal
);
ALTER TABLE assistant.leave_request ADD EXCLUDE USING gist
    (tenant WITH =, employee WITH =, daterange(start_date,end_date,'[]') WITH &&) WHERE (status='submitted');
CREATE INDEX leave_calendar ON assistant.leave_request(tenant, employee, start_date);
CREATE TABLE assistant.room (tenant text, name text, PRIMARY KEY(tenant, name));
CREATE TABLE assistant.meeting (
    id uuid PRIMARY KEY, tenant text NOT NULL, employee text NOT NULL, room text NOT NULL,
    title text NOT NULL, starts_at timestamptz NOT NULL, ends_at timestamptz NOT NULL CHECK(ends_at > starts_at),
    FOREIGN KEY(tenant,room) REFERENCES assistant.room, FOREIGN KEY(tenant,employee) REFERENCES assistant.principal
);
ALTER TABLE assistant.meeting ADD EXCLUDE USING gist
    (tenant WITH =, room WITH =, tstzrange(starts_at,ends_at,'[)') WITH &&);
ALTER TABLE assistant.meeting ADD EXCLUDE USING gist
    (tenant WITH =, employee WITH =, tstzrange(starts_at,ends_at,'[)') WITH &&);
CREATE INDEX meeting_calendar ON assistant.meeting(tenant,room,starts_at);
CREATE TABLE assistant.corpus (tenant text PRIMARY KEY, revision uuid NOT NULL);
CREATE TABLE assistant.passage (
    tenant text REFERENCES assistant.corpus, document text, page integer, chunk integer, content text NOT NULL,
    search tsvector GENERATED ALWAYS AS (to_tsvector('english', content)) STORED,
    PRIMARY KEY(tenant, document, page, chunk)
);
CREATE INDEX passage_search ON assistant.passage USING gin(search);
CREATE TABLE assistant.answer_cache (
    tenant text, revision uuid, question_hash text, response jsonb NOT NULL, expires_at timestamptz NOT NULL,
    PRIMARY KEY(tenant, revision, question_hash)
);
CREATE TABLE assistant.audit (
    action_id uuid PRIMARY KEY, tenant text NOT NULL, employee text NOT NULL, action text NOT NULL,
    conversation uuid NOT NULL REFERENCES assistant.conversation, decision text NOT NULL, proposal jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
COMMIT;
