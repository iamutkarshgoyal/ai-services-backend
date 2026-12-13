BEGIN;
CREATE TABLE IF NOT EXISTS assistant.attendance (
    id uuid PRIMARY KEY, tenant text NOT NULL, employee text NOT NULL, kind text NOT NULL, working_date DATE NOT NULL, working_hours NUMERIC(5,2) NOT NULL, 
    working_location text NOT NULL, employee_id INTEGER NOT NULL, 
    FOREIGN KEY(tenant, employee) REFERENCES assistant.principal, 
    UNIQUE(tenant, employee, working_date)
);

ALTER TABLE assistant.attendance ADD EXCLUDE USING gist
    (tenant WITH =, employee WITH =, daterange(working_date, working_date, '[]') WITH &&);


ALTER TABLE assistant.conversation ADD COLUMN IF NOT EXISTS last_attendance_date DATE;

COMMIT;