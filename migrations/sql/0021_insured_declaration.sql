-- When an employee buys for a family member they declare that they have an insurable interest and that the insured
-- person knows and agrees. NULL on requests bought for the employee themself.
ALTER TABLE applications ADD COLUMN insured_declared_at timestamptz;
