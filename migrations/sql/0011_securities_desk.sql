-- The IGI Securities desk can move a request along and tell the employee why, so the request needs a note, a version for safe
-- concurrent changes, and a last-changed time.
ALTER TABLE securities_requests
    ADD COLUMN review_note text,
    ADD COLUMN version     integer NOT NULL DEFAULT 1,
    ADD COLUMN updated_at  timestamptz NOT NULL DEFAULT now();
