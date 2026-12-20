-- Taxes and fees added to the premium. premium_net stays the premium after the employee discount; the payroll deduction is
-- premium_net + premium_charges. Existing requests have none.
ALTER TABLE applications ADD COLUMN premium_charges numeric(14,2) NOT NULL DEFAULT 0 CHECK (premium_charges >= 0);
