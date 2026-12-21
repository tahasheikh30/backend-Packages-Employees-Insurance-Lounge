-- Which renewal reminder each policy has been sent, so a daily run never sends the same one twice.
CREATE TABLE policy_reminders (
    company_id uuid NOT NULL REFERENCES companies(id),
    policy_id  uuid NOT NULL REFERENCES policies(id) ON DELETE CASCADE,
    days       integer NOT NULL CHECK (days > 0),
    sent_at    timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (policy_id, days)
);
CREATE INDEX policy_reminders_company_idx ON policy_reminders (company_id, policy_id);
