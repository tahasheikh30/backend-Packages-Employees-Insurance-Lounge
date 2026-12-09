-- What the provider's claims team tells the employee when it asks for documents or turns a claim down.
ALTER TABLE claims ADD COLUMN review_note text CHECK (review_note IS NULL OR length(review_note) <= 1000);

-- One open request to IGI Securities per employment, enforced by the database so two simultaneous requests cannot both be stored.
CREATE UNIQUE INDEX securities_one_open_idx ON securities_requests (employment_id) WHERE status IN ('submitted','in_progress','opened');
