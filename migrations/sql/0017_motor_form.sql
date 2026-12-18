-- The customer fields the motor form shows read-only (father or husband name, CNIC issue date, city, address, NTN and so on)
-- come from SAP and are kept as one encrypted JSON blob on the person, like the CNIC.
ALTER TABLE persons ADD COLUMN profile_enc bytea;

-- Pictures and papers sent with a vehicle request, stored encrypted, one per kind (a new upload replaces the old one).
CREATE TABLE application_documents (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id     uuid NOT NULL REFERENCES companies(id),
    application_id uuid NOT NULL,
    kind           text NOT NULL CHECK (kind IN ('delivery_order','registration_certificate','cnic_front','cnic_back',
                       'picture_1','picture_2','picture_3','picture_4','picture_5','picture_6','picture_7','picture_8')),
    filename       text NOT NULL,
    mime_type      text NOT NULL CHECK (mime_type IN ('application/pdf','image/jpeg','image/png')),
    size_bytes     integer NOT NULL CHECK (size_bytes > 0 AND size_bytes <= 10485760),
    sha256         char(64) NOT NULL,
    content_enc    bytea NOT NULL,
    uploaded_by    uuid NOT NULL REFERENCES users(id),
    created_at     timestamptz NOT NULL DEFAULT now(),
    UNIQUE (application_id, kind),
    FOREIGN KEY (application_id, company_id) REFERENCES applications (id, company_id) ON DELETE CASCADE
);
CREATE INDEX application_documents_company_idx ON application_documents (company_id, application_id);
