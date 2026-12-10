-- SAP SuccessFactors: the employee's SuccessFactors user ID (what the SAML sign-in matches on), the short-lived records of a
-- sign-in in progress, and a log of directory sync runs.
ALTER TABLE employments ADD COLUMN sf_user_id text CHECK (sf_user_id IS NULL OR length(sf_user_id) BETWEEN 1 AND 100);
CREATE UNIQUE INDEX employments_sf_user_id_uq ON employments (sf_user_id) WHERE sf_user_id IS NOT NULL;

-- One row per SAML request we sent. The IdP's answer must name it (InResponseTo) and it can be used once, so a captured
-- response cannot be replayed and an unsolicited response is refused.
CREATE TABLE sso_requests (
    id           text PRIMARY KEY CHECK (length(id) BETWEEN 20 AND 80),
    created_at   timestamptz NOT NULL,
    expires_at   timestamptz NOT NULL,
    consumed_at  timestamptz
);

-- A one-time code handed to the frontend after a good sign-in, exchanged for the session token. Only its hash is stored.
CREATE TABLE sso_codes (
    code_hash    char(64) PRIMARY KEY,
    user_id      uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at   timestamptz NOT NULL,
    expires_at   timestamptz NOT NULL,
    consumed_at  timestamptz
);

CREATE TABLE directory_sync_runs (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    source           text NOT NULL DEFAULT 'successfactors',
    trigger          text NOT NULL CHECK (trigger IN ('manual','schedule')),
    status           text NOT NULL DEFAULT 'running' CHECK (status IN ('running','succeeded','failed')),
    started_by       uuid REFERENCES users(id),
    started_at       timestamptz NOT NULL,
    finished_at      timestamptz,
    fetched          integer NOT NULL DEFAULT 0,
    created          integer NOT NULL DEFAULT 0,
    updated          integer NOT NULL DEFAULT 0,
    deactivated      integer NOT NULL DEFAULT 0,
    rejected         integer NOT NULL DEFAULT 0,
    rejected_detail  jsonb NOT NULL DEFAULT '[]'::jsonb,
    error            text CHECK (error IS NULL OR length(error) <= 300)
);
CREATE INDEX directory_sync_runs_started_idx ON directory_sync_runs (started_at DESC);
-- Only one run at a time.
CREATE UNIQUE INDEX directory_sync_runs_one_running_uq ON directory_sync_runs (source) WHERE status = 'running';
