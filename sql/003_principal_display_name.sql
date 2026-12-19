BEGIN;
ALTER TABLE assistant.principal
    ADD COLUMN IF NOT EXISTS display_name text NOT NULL DEFAULT '';
COMMIT;
