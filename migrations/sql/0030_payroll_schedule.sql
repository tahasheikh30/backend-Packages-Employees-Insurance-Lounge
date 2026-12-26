-- The monthly day and time the deduction files are emailed to each company's HR (Pakistan time). One row for all companies.
CREATE TABLE payroll_schedule (
    id          boolean PRIMARY KEY DEFAULT true CHECK (id),
    enabled     boolean NOT NULL,
    day         smallint NOT NULL CHECK (day BETWEEN 1 AND 28),
    send_time   time NOT NULL,
    updated_by  uuid NOT NULL REFERENCES users(id),
    updated_at  timestamptz NOT NULL
);

-- One row per company and month already sent, so a file goes out once however often the job runs.
CREATE TABLE payroll_sends (
    company_id  uuid NOT NULL REFERENCES companies(id),
    period      date NOT NULL CHECK (extract(day FROM period) = 1),
    export_id   uuid NOT NULL REFERENCES payroll_exports(id),
    sent_at     timestamptz NOT NULL,
    PRIMARY KEY (company_id, period)
);
