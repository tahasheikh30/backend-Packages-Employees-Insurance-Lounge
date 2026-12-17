-- How a product is described and drawn for employees, so it is managed in the staff portal and not in code.
ALTER TABLE products ADD COLUMN description text;
ALTER TABLE products ADD COLUMN icon text;

UPDATE products SET icon='car',      description='Comprehensive cover for your car against accidents, theft and natural events.' WHERE code='motor';
UPDATE products SET icon='car',      description='Comprehensive cover for your bike against accidents, theft and natural events.' WHERE code='bike';
UPDATE products SET icon='handset',  description='Theft and screen cover for your phone, in tiers to match its value.' WHERE code='handset';
UPDATE products SET icon='plane',    description='Medical cover and trip protection abroad.' WHERE code='travel';
UPDATE products SET icon='heart',    description='Hospital cover for you and your family.' WHERE code IN ('health-takaful','health-conventional');
UPDATE products SET icon='umbrella', description='Looking after the people who depend on you.' WHERE code='term-life';
