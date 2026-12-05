-- Packages Employees Insurance Lounge: baseline schema.
-- Rules: every tenant table has company_id NOT NULL; child rows carry a composite foreign key
-- (parent_id, company_id) so a row can never point at a parent of another company.
-- Sensitive identifiers (CNIC, B-form, IBAN) are stored encrypted (*_enc) with a keyed blind
-- index (*_bidx) and the last four digits (*_last4) only. Money is numeric(14,2).

-- ============ companies and identity ============
CREATE TABLE companies (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    code        text NOT NULL UNIQUE CHECK (code ~ '^[a-z0-9-]{2,40}$'),
    name        text NOT NULL CHECK (length(btrim(name)) > 0),
    is_active   boolean NOT NULL DEFAULT true,
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE persons (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    full_name       text NOT NULL CHECK (length(btrim(full_name)) > 0),
    email           text,
    mobile          text,
    date_of_birth   date,
    gender          text CHECK (gender IN ('female','male')),
    cnic_enc        bytea NOT NULL,
    cnic_bidx       bytea NOT NULL UNIQUE,
    cnic_last4      char(4) NOT NULL,
    created_at      timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE employments (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id      uuid NOT NULL REFERENCES companies(id),
    person_id       uuid NOT NULL REFERENCES persons(id),
    employee_no     text NOT NULL CHECK (length(btrim(employee_no)) > 0),
    work_email      text NOT NULL,
    department      text,
    grade           text,
    joining_date    date,
    leaving_date    date,
    status          text NOT NULL DEFAULT 'active' CHECK (status IN ('active','inactive')),
    extra           jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (company_id, employee_no),
    UNIQUE (id, company_id),
    CHECK (leaving_date IS NULL OR joining_date IS NULL OR leaving_date >= joining_date)
);
-- One person may hold employments in several companies, but only one active one per company.
CREATE UNIQUE INDEX employments_one_active_per_company
    ON employments (person_id, company_id) WHERE status = 'active';
CREATE INDEX employments_company_status_idx ON employments (company_id, status);
CREATE INDEX employments_person_idx ON employments (person_id);

CREATE TABLE dependents (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    person_id       uuid NOT NULL REFERENCES persons(id),
    relation        text NOT NULL CHECK (relation IN ('spouse','child')),
    full_name       text NOT NULL CHECK (length(btrim(full_name)) > 0),
    date_of_birth   date NOT NULL,
    id_number_enc   bytea,
    id_number_bidx  bytea,
    id_number_last4 char(4),
    is_active       boolean NOT NULL DEFAULT true,
    created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX dependents_person_idx ON dependents (person_id);

CREATE TABLE users (
    id                    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    person_id             uuid REFERENCES persons(id),
    username              text NOT NULL,
    email                 text NOT NULL,
    role                  text NOT NULL CHECK (role IN ('employee','company_hr','group_admin','underwriter','super_admin')),
    password_hash         text NOT NULL,
    must_change_password  boolean NOT NULL DEFAULT true,
    pwd_changed_at        timestamptz NOT NULL DEFAULT now(),
    is_active             boolean NOT NULL DEFAULT true,
    failed_attempts       integer NOT NULL DEFAULT 0 CHECK (failed_attempts >= 0),
    locked_until          timestamptz,
    last_login_at         timestamptz,
    created_at            timestamptz NOT NULL DEFAULT now(),
    CHECK (role <> 'employee' OR person_id IS NOT NULL)
);
CREATE UNIQUE INDEX users_username_lower_uq ON users (lower(username));
CREATE UNIQUE INDEX users_email_lower_uq ON users (lower(email));

-- company_hr: the companies a group admin granted. Tenant table (company_id).
CREATE TABLE user_company_access (
    user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    company_id  uuid NOT NULL REFERENCES companies(id),
    granted_by  uuid REFERENCES users(id),
    granted_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, company_id)
);
CREATE INDEX user_company_access_company_idx ON user_company_access (company_id);

CREATE TABLE otp_challenges (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id       uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    purpose       text NOT NULL CHECK (purpose IN ('login','password_reset')),
    code_hash     text NOT NULL,
    expires_at    timestamptz NOT NULL,
    attempts      integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    max_attempts  integer NOT NULL DEFAULT 5 CHECK (max_attempts BETWEEN 1 AND 10),
    consumed_at   timestamptz,
    created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX otp_challenges_user_idx ON otp_challenges (user_id, created_at DESC);

-- ============ catalogue (global; maintained by underwriters) ============
CREATE TABLE providers (
    id    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    code  text NOT NULL UNIQUE,
    name  text NOT NULL,
    kind  text NOT NULL CHECK (kind IN ('general','life','securities'))
);

CREATE TABLE user_provider_access (
    user_id      uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    provider_id  uuid NOT NULL REFERENCES providers(id),
    PRIMARY KEY (user_id, provider_id)
);

CREATE TABLE products (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    provider_id  uuid NOT NULL REFERENCES providers(id),
    code         text NOT NULL UNIQUE,
    name         text NOT NULL,
    category     text NOT NULL CHECK (category IN ('vehicle','home','travel','device','health','life','investment')),
    is_active    boolean NOT NULL DEFAULT true,
    created_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE plans (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    product_id     uuid NOT NULL REFERENCES products(id),
    code           text NOT NULL,
    name           text NOT NULL,
    description    text,
    sum_insured    numeric(14,2) CHECK (sum_insured IS NULL OR sum_insured >= 0),
    terms          jsonb NOT NULL DEFAULT '{}'::jsonb,
    is_active      boolean NOT NULL DEFAULT true,
    effective_from date NOT NULL DEFAULT current_date,
    effective_to   date,
    version        integer NOT NULL DEFAULT 1,
    created_by     uuid REFERENCES users(id),
    created_at     timestamptz NOT NULL DEFAULT now(),
    UNIQUE (product_id, code),
    CHECK (effective_to IS NULL OR effective_to >= effective_from)
);

CREATE TABLE plan_rates (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    plan_id        uuid NOT NULL REFERENCES plans(id) ON DELETE CASCADE,
    method         text NOT NULL CHECK (method IN ('fixed','percent_of_value')),
    criteria       jsonb NOT NULL DEFAULT '{}'::jsonb,
    amount         numeric(14,4) NOT NULL CHECK (amount >= 0),
    effective_from date NOT NULL DEFAULT current_date
);
CREATE INDEX plan_rates_plan_idx ON plan_rates (plan_id);

-- One flat percentage per product, effective-dated so history is kept.
CREATE TABLE product_discounts (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    product_id     uuid NOT NULL REFERENCES products(id),
    percent        numeric(5,2) NOT NULL CHECK (percent >= 0 AND percent <= 100),
    effective_from date NOT NULL,
    set_by         uuid REFERENCES users(id),
    created_at     timestamptz NOT NULL DEFAULT now(),
    UNIQUE (product_id, effective_from)
);

-- ============ tenant data ============
CREATE TABLE employee_upload_batches (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id     uuid NOT NULL REFERENCES companies(id),
    filename       text NOT NULL,
    uploaded_by    uuid NOT NULL REFERENCES users(id),
    rows_total     integer NOT NULL DEFAULT 0 CHECK (rows_total >= 0),
    rows_created   integer NOT NULL DEFAULT 0 CHECK (rows_created >= 0),
    rows_updated   integer NOT NULL DEFAULT 0 CHECK (rows_updated >= 0),
    rows_rejected  integer NOT NULL DEFAULT 0 CHECK (rows_rejected >= 0),
    created_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX employee_upload_batches_company_idx ON employee_upload_batches (company_id, created_at DESC);

CREATE TABLE applications (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id       uuid NOT NULL REFERENCES companies(id),
    employment_id    uuid NOT NULL,
    plan_id          uuid NOT NULL REFERENCES plans(id),
    status           text NOT NULL DEFAULT 'draft' CHECK (status IN
                       ('draft','submitted','in_review','info_requested','approved','rejected','withdrawn','issued')),
    details          jsonb NOT NULL DEFAULT '{}'::jsonb,
    premium_gross    numeric(14,2) NOT NULL CHECK (premium_gross >= 0),
    discount_percent numeric(5,2) NOT NULL DEFAULT 0 CHECK (discount_percent >= 0 AND discount_percent <= 100),
    premium_net      numeric(14,2) NOT NULL CHECK (premium_net >= 0),
    frequency        text NOT NULL DEFAULT 'monthly' CHECK (frequency IN ('monthly','quarterly','half_yearly','annual')),
    review_note      text,
    reviewed_by      uuid REFERENCES users(id),
    reviewed_at      timestamptz,
    submitted_at     timestamptz,
    version          integer NOT NULL DEFAULT 1,
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now(),
    UNIQUE (id, company_id),
    FOREIGN KEY (employment_id, company_id) REFERENCES employments (id, company_id),
    CHECK (premium_net <= premium_gross)
);
CREATE INDEX applications_company_status_idx ON applications (company_id, status);
CREATE INDEX applications_employment_idx ON applications (employment_id);
CREATE INDEX applications_plan_status_idx ON applications (plan_id, status);

-- Who is covered by an application: the employee (dependent_id NULL) and/or dependents.
CREATE TABLE application_members (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id      uuid NOT NULL REFERENCES companies(id),
    application_id  uuid NOT NULL,
    dependent_id    uuid REFERENCES dependents(id),
    FOREIGN KEY (application_id, company_id) REFERENCES applications (id, company_id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX application_members_uq
    ON application_members (application_id, COALESCE(dependent_id, '00000000-0000-0000-0000-000000000000'::uuid));
CREATE INDEX application_members_company_idx ON application_members (company_id, application_id);

CREATE TABLE policies (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id      uuid NOT NULL REFERENCES companies(id),
    employment_id   uuid NOT NULL,
    application_id  uuid NOT NULL UNIQUE,
    plan_id         uuid NOT NULL REFERENCES plans(id),
    provider_id     uuid NOT NULL REFERENCES providers(id),
    policy_number   text,
    status          text NOT NULL DEFAULT 'pending_number' CHECK (status IN
                      ('pending_number','active','expired','cancelled')),
    start_date      date,
    end_date        date,
    premium_net     numeric(14,2) NOT NULL CHECK (premium_net >= 0),
    issued_by       uuid REFERENCES users(id),
    issued_at       timestamptz,
    version         integer NOT NULL DEFAULT 1,
    created_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (id, company_id),
    UNIQUE (provider_id, policy_number),
    FOREIGN KEY (employment_id, company_id) REFERENCES employments (id, company_id),
    FOREIGN KEY (application_id, company_id) REFERENCES applications (id, company_id),
    CHECK (end_date IS NULL OR start_date IS NULL OR end_date >= start_date),
    CHECK (status = 'pending_number' OR policy_number IS NOT NULL)
);
CREATE INDEX policies_company_status_idx ON policies (company_id, status);
CREATE INDEX policies_employment_idx ON policies (employment_id);

CREATE TABLE deduction_consents (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id      uuid NOT NULL REFERENCES companies(id),
    employment_id   uuid NOT NULL,
    application_id  uuid NOT NULL,
    text_version    text NOT NULL,
    instalments     integer NOT NULL CHECK (instalments BETWEEN 1 AND 12),
    consented_at    timestamptz NOT NULL DEFAULT now(),
    consent_ip      inet,
    UNIQUE (application_id),
    FOREIGN KEY (employment_id, company_id) REFERENCES employments (id, company_id),
    FOREIGN KEY (application_id, company_id) REFERENCES applications (id, company_id)
);
CREATE INDEX deduction_consents_company_idx ON deduction_consents (company_id);

CREATE TABLE deduction_lines (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id      uuid NOT NULL REFERENCES companies(id),
    employment_id   uuid NOT NULL,
    policy_id       uuid NOT NULL,
    period          date NOT NULL CHECK (extract(day FROM period) = 1),
    amount          numeric(14,2) NOT NULL CHECK (amount > 0),
    status          text NOT NULL DEFAULT 'scheduled' CHECK (status IN
                      ('scheduled','approved','deducted','failed','cancelled')),
    approved_by     uuid REFERENCES users(id),
    approved_at     timestamptz,
    deducted_at     timestamptz,
    version         integer NOT NULL DEFAULT 1,
    UNIQUE (policy_id, period),
    FOREIGN KEY (employment_id, company_id) REFERENCES employments (id, company_id),
    FOREIGN KEY (policy_id, company_id) REFERENCES policies (id, company_id),
    CHECK (status <> 'approved' OR (approved_by IS NOT NULL AND approved_at IS NOT NULL))
);
CREATE INDEX deduction_lines_company_period_idx ON deduction_lines (company_id, period, status);

CREATE TABLE payroll_export_formats (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id  uuid NOT NULL REFERENCES companies(id),
    code        text NOT NULL,
    name        text NOT NULL,
    config      jsonb NOT NULL DEFAULT '{}'::jsonb,
    is_active   boolean NOT NULL DEFAULT true,
    UNIQUE (company_id, code),
    UNIQUE (id, company_id)
);

CREATE TABLE payroll_exports (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id    uuid NOT NULL REFERENCES companies(id),
    format_id     uuid NOT NULL,
    period        date NOT NULL CHECK (extract(day FROM period) = 1),
    generated_by  uuid NOT NULL REFERENCES users(id),
    row_count     integer NOT NULL CHECK (row_count >= 0),
    total_amount  numeric(14,2) NOT NULL CHECK (total_amount >= 0),
    content       bytea NOT NULL,
    sha256        char(64) NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (format_id, company_id) REFERENCES payroll_export_formats (id, company_id)
);
CREATE INDEX payroll_exports_company_period_idx ON payroll_exports (company_id, period DESC);

CREATE TABLE claims (
    id                    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id            uuid NOT NULL REFERENCES companies(id),
    employment_id         uuid NOT NULL,
    policy_id             uuid NOT NULL,
    reference             text NOT NULL UNIQUE,
    claim_type            text NOT NULL,
    incident_date         date NOT NULL,
    description           text,
    status                text NOT NULL DEFAULT 'intimated' CHECK (status IN
                            ('intimated','documents_requested','under_review','approved','rejected','settled','closed')),
    routed_provider_id    uuid NOT NULL REFERENCES providers(id),
    version               integer NOT NULL DEFAULT 1,
    created_at            timestamptz NOT NULL DEFAULT now(),
    updated_at            timestamptz NOT NULL DEFAULT now(),
    UNIQUE (id, company_id),
    FOREIGN KEY (employment_id, company_id) REFERENCES employments (id, company_id),
    FOREIGN KEY (policy_id, company_id) REFERENCES policies (id, company_id)
);
CREATE INDEX claims_company_status_idx ON claims (company_id, status);
CREATE INDEX claims_provider_status_idx ON claims (routed_provider_id, status);

CREATE TABLE claim_documents (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id   uuid NOT NULL REFERENCES companies(id),
    claim_id     uuid NOT NULL,
    filename     text NOT NULL,
    mime_type    text NOT NULL CHECK (mime_type IN ('application/pdf','image/jpeg','image/png')),
    size_bytes   integer NOT NULL CHECK (size_bytes > 0 AND size_bytes <= 10485760),
    sha256       char(64) NOT NULL,
    content      bytea NOT NULL,
    uploaded_by  uuid NOT NULL REFERENCES users(id),
    created_at   timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (claim_id, company_id) REFERENCES claims (id, company_id) ON DELETE CASCADE
);
CREATE INDEX claim_documents_claim_idx ON claim_documents (company_id, claim_id);

CREATE TABLE securities_requests (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id     uuid NOT NULL REFERENCES companies(id),
    employment_id  uuid NOT NULL,
    iban_enc       bytea NOT NULL,
    iban_last4     char(4) NOT NULL,
    nominee_name   text NOT NULL,
    nominee_relation text NOT NULL,
    experience     text NOT NULL CHECK (experience IN ('new','some','experienced')),
    risk_comfort   text NOT NULL CHECK (risk_comfort IN ('cautious','balanced','growth')),
    status         text NOT NULL DEFAULT 'submitted' CHECK (status IN ('submitted','in_progress','opened','rejected')),
    created_at     timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (employment_id, company_id) REFERENCES employments (id, company_id)
);
CREATE INDEX securities_requests_company_idx ON securities_requests (company_id, status);

-- ============ system tables ============
CREATE TABLE idempotency_keys (
    user_id       uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    key           text NOT NULL CHECK (length(key) BETWEEN 8 AND 128),
    request_hash  char(64) NOT NULL,
    status_code   integer,
    response      jsonb,
    created_at    timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, key)
);

CREATE TABLE notifications_outbox (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    recipient     text NOT NULL,
    template      text NOT NULL,
    payload       jsonb NOT NULL DEFAULT '{}'::jsonb,
    status        text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','sent','failed')),
    attempts      integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    available_at  timestamptz NOT NULL DEFAULT now(),
    sent_at       timestamptz,
    created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX notifications_outbox_due_idx ON notifications_outbox (status, available_at);

CREATE TABLE audit_log (
    id           bigserial PRIMARY KEY,
    ts           timestamptz NOT NULL DEFAULT now(),
    actor_id     uuid,
    company_id   uuid,
    action       text NOT NULL,
    entity_type  text,
    entity_id    text,
    details      jsonb NOT NULL DEFAULT '{}'::jsonb,
    prev_hash    char(64) NOT NULL,
    hash         char(64) NOT NULL
);
CREATE INDEX audit_log_company_ts_idx ON audit_log (company_id, ts DESC);

-- Hash chain: each row's hash covers its content and the previous row's hash.
CREATE FUNCTION audit_log_chain() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE last_hash char(64);
BEGIN
    PERFORM pg_advisory_xact_lock(727001);
    SELECT hash INTO last_hash FROM audit_log ORDER BY id DESC LIMIT 1;
    NEW.prev_hash := COALESCE(last_hash, repeat('0', 64));
    NEW.hash := encode(sha256(convert_to(
        NEW.prev_hash || '|' || COALESCE(NEW.actor_id::text,'') || '|' || COALESCE(NEW.company_id::text,'')
        || '|' || NEW.action || '|' || COALESCE(NEW.entity_type,'') || '|' || COALESCE(NEW.entity_id,'')
        || '|' || NEW.details::text, 'UTF8')), 'hex');
    RETURN NEW;
END $$;
CREATE TRIGGER audit_log_chain_trg BEFORE INSERT ON audit_log
    FOR EACH ROW EXECUTE FUNCTION audit_log_chain();

CREATE FUNCTION audit_log_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'audit_log is append-only';
END $$;
CREATE TRIGGER audit_log_no_update BEFORE UPDATE OR DELETE ON audit_log
    FOR EACH ROW EXECUTE FUNCTION audit_log_immutable();
CREATE TRIGGER audit_log_no_truncate BEFORE TRUNCATE ON audit_log
    FOR EACH STATEMENT EXECUTE FUNCTION audit_log_immutable();
