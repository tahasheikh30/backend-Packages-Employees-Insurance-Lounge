-- PostgreSQL does not use an index for ILIKE on a table with row level security (0031), so these only slowed down every write.
DROP INDEX persons_full_name_trgm_idx;
DROP INDEX employments_employee_no_trgm_idx;
DROP INDEX policies_number_trgm_idx;
