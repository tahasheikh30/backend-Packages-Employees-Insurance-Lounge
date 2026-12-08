-- Pricing needs to know HOW a product is priced and over which period an application's premium applies.
ALTER TABLE products ADD COLUMN pricing_strategy text NOT NULL DEFAULT 'criteria_fixed'
    CHECK (pricing_strategy IN ('vehicle_value', 'criteria_fixed', 'age_band'));
ALTER TABLE applications ADD COLUMN premium_period text NOT NULL DEFAULT 'year'
    CHECK (premium_period IN ('year', 'month', 'trip'));
