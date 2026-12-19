-- An employee may buy a plan for a family member they pay for. NULL means the plan is for the employee themself.
ALTER TABLE applications ADD COLUMN insured_dependent_id uuid REFERENCES dependents(id);
CREATE INDEX applications_insured_dependent_idx ON applications (insured_dependent_id) WHERE insured_dependent_id IS NOT NULL;
