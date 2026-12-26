-- Row level security: the database itself keeps each caller to their own rows. The app sets app.access, app.person_id and
-- app.company_ids for every transaction. With none set, these tables show nothing. FORCE makes the rules bind the table owner
-- too; only a superuser or a BYPASSRLS role passes them by, so the app must not connect as one.

CREATE FUNCTION app_sees_all() RETURNS boolean LANGUAGE sql STABLE AS
$$ SELECT COALESCE(current_setting('app.access', true), '') = 'all' $$;
CREATE FUNCTION app_person() RETURNS uuid LANGUAGE sql STABLE AS
$$ SELECT NULLIF(current_setting('app.person_id', true), '')::uuid $$;
CREATE FUNCTION app_companies() RETURNS uuid[] LANGUAGE sql STABLE AS
$$ SELECT COALESCE(NULLIF(current_setting('app.company_ids', true), ''), '{}')::uuid[] $$;
CREATE FUNCTION app_employments() RETURNS SETOF uuid LANGUAGE sql STABLE AS
$$ SELECT id FROM employments WHERE person_id = app_person() $$;

DO $$
DECLARE
    -- (SELECT fn()) is evaluated once per statement instead of once per row.
    everything constant text := '(SELECT app_sees_all())';
    own_company constant text := 'company_id = ANY ((SELECT app_companies())::uuid[])';
    own_job constant text := 'employment_id IN (SELECT app_employments())';
    rule record;
BEGIN
    FOR rule IN SELECT * FROM (VALUES
        ('employments',           format('person_id = (SELECT app_person()) OR %s', own_company)),
        ('dependents',            'person_id = (SELECT app_person()) OR EXISTS (SELECT 1 FROM employments e WHERE e.person_id = dependents.person_id AND e.company_id = ANY ((SELECT app_companies())::uuid[]))'),
        ('persons',               'id = (SELECT app_person()) OR EXISTS (SELECT 1 FROM employments e WHERE e.person_id = persons.id AND e.company_id = ANY ((SELECT app_companies())::uuid[]))'),
        -- payroll staff and the employee
        ('applications',          format('%s OR %s', own_job, own_company)),
        ('policies',              format('%s OR %s', own_job, own_company)),
        ('deduction_consents',    format('%s OR %s', own_job, own_company)),
        ('deduction_lines',       format('%s OR %s', own_job, own_company)),
        ('application_members',   'EXISTS (SELECT 1 FROM applications a WHERE a.id = application_members.application_id)'),
        ('policy_reminders',      'EXISTS (SELECT 1 FROM policies p WHERE p.id = policy_reminders.policy_id)'),
        -- never company staff: claims, identity documents and account-opening requests
        ('claims',                own_job),
        ('securities_requests',   own_job),
        ('claim_documents',       'EXISTS (SELECT 1 FROM claims c WHERE c.id = claim_documents.claim_id)'),
        ('securities_documents',  'EXISTS (SELECT 1 FROM securities_requests s WHERE s.id = securities_documents.request_id)'),
        ('application_documents', 'EXISTS (SELECT 1 FROM applications a WHERE a.id = application_documents.application_id AND a.employment_id IN (SELECT app_employments()))'),
        -- company payroll paperwork
        ('payroll_exports',       own_company),
        ('payroll_sends',         own_company),
        ('employee_upload_batches', own_company)
    ) AS r(tbl, visible)
    LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', rule.tbl);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', rule.tbl);
        EXECUTE format('CREATE POLICY row_access ON %I USING (%s OR %s)', rule.tbl, everything, rule.visible);
    END LOOP;
END $$;
