-- An underwriter can name the papers a plan asks for, so a paper's kind is no longer one of a fixed few.
ALTER TABLE application_documents DROP CONSTRAINT application_documents_kind_check;
ALTER TABLE application_documents ADD CONSTRAINT application_documents_kind_check CHECK (kind ~ '^[a-z][a-z0-9_]{0,39}$');
