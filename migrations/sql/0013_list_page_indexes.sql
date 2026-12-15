-- Indexes found by timing every list page against 30,000 employees, 30,000 applications, 9,000 claims and 100,000 audit rows.
-- Each one turns a full scan into an index walk: the underwriting application queue 85 ms to 2 ms, the claims queue 36 ms to 2 ms,
-- an employee's own claims 1.4 ms to 0.13 ms, and the account lookup by person 1.8 ms to 0.06 ms (it runs on every employee sign-in).
CREATE INDEX applications_queue_idx ON applications (submitted_at, id);
CREATE INDEX claims_queue_idx ON claims (created_at, id);
CREATE INDEX claims_employment_idx ON claims (employment_id, created_at DESC);
CREATE INDEX claims_policy_idx ON claims (policy_id);
CREATE INDEX users_person_idx ON users (person_id);
