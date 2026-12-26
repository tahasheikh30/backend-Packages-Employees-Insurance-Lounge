-- When each scheduled job last succeeded and last failed, so a job that stops running can be seen.
CREATE TABLE job_runs (
    job           text PRIMARY KEY,
    succeeded_at  timestamptz,
    failed_at     timestamptz
);
