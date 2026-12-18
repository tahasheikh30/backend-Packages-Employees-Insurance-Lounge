-- A vehicle request tells underwriting only once its papers have been sent, so the email can carry them. This stamps the moment
-- the email was queued, which also stops a second one.
ALTER TABLE applications ADD COLUMN staff_notified_at timestamptz;
UPDATE applications SET staff_notified_at = submitted_at;
