-- Employees can list their parents as dependents, next to a spouse and children.
-- The relation check was created inline with the table, so Postgres named it dependents_relation_check.
ALTER TABLE dependents DROP CONSTRAINT dependents_relation_check;
ALTER TABLE dependents ADD CONSTRAINT dependents_relation_check CHECK (relation IN ('spouse','child','parent'));
