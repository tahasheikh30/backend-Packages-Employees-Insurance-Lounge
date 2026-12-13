-- Opening an IGI Securities account is now three pictures (CNIC front, CNIC back, cheque leaf). Everything else about the employee
-- is already on the employee record, so the IBAN, nominee, experience and risk answers are gone from the request.
-- The pictures are stored encrypted (AES-GCM, bound to this column).

ALTER TABLE securities_requests
    DROP COLUMN iban_enc, DROP COLUMN iban_last4, DROP COLUMN nominee_name, DROP COLUMN nominee_relation,
    DROP COLUMN experience, DROP COLUMN risk_comfort;
ALTER TABLE securities_requests ADD CONSTRAINT securities_requests_id_company_key UNIQUE (id, company_id);

CREATE TABLE securities_documents (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id   uuid NOT NULL REFERENCES companies(id),
    request_id   uuid NOT NULL,
    kind         text NOT NULL CHECK (kind IN ('cnic_front','cnic_back','cheque_leaf')),
    filename     text NOT NULL,
    mime_type    text NOT NULL CHECK (mime_type IN ('image/jpeg','image/png')),
    size_bytes   integer NOT NULL CHECK (size_bytes > 0 AND size_bytes <= 10485760),
    sha256       char(64) NOT NULL,
    content_enc  bytea NOT NULL,
    uploaded_by  uuid NOT NULL REFERENCES users(id),
    created_at   timestamptz NOT NULL DEFAULT now(),
    UNIQUE (request_id, kind),
    FOREIGN KEY (request_id, company_id) REFERENCES securities_requests (id, company_id) ON DELETE CASCADE
);
CREATE INDEX securities_documents_request_idx ON securities_documents (company_id, request_id);
