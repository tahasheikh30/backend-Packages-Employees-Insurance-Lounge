-- Indexes behind the policy search and the staff dashboard, each measured on 149,000 policies (docs/PERFORMANCE.md).
-- pg_trgm lets "contains" searches use an index. It is a trusted extension, so the database owner can create it.
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE INDEX persons_full_name_trgm_idx ON persons USING gin (full_name gin_trgm_ops);
CREATE INDEX employments_employee_no_trgm_idx ON employments USING gin (employee_no gin_trgm_ops);
CREATE INDEX policies_number_trgm_idx ON policies USING gin (policy_number gin_trgm_ops);

-- Cover in force: who holds it (dashboard take-up) and when it ends (search, reminders, the daily expiry run).
CREATE INDEX policies_active_employment_idx ON policies (employment_id) WHERE status = 'active';
CREATE INDEX policies_active_end_idx ON policies (end_date, id) WHERE status = 'active';

-- Payroll totals by month across every company.
CREATE INDEX deduction_lines_period_idx ON deduction_lines (period) INCLUDE (status, amount);
