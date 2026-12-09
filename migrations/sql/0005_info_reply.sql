-- What the employee answers when an underwriter asks for more information. Cleared when a new request is made.
ALTER TABLE applications ADD COLUMN reply_note text CHECK (reply_note IS NULL OR length(reply_note) <= 1000);
