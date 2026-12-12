-- Display choices (theme, density, text size, animations) saved per account so they follow the person to every device.
-- The application validates them on the way in and ignores anything it does not recognise on the way out.

ALTER TABLE users ADD COLUMN preferences jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(preferences) = 'object');
