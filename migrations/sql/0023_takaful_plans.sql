-- Plans of takaful products are marked as takaful, so they are worded as contributions rather than premiums.
-- An underwriter can also set the flag, and an optional wakala fee, on any plan.
UPDATE plans SET terms = terms || '{"takaful": true}'::jsonb
 WHERE product_id IN (SELECT id FROM products WHERE code LIKE '%-takaful') AND NOT (terms ? 'takaful');
