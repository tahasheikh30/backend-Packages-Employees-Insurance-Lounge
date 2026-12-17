-- Product categories and extra icons are data that staff manage, not a list fixed in code and in a CHECK constraint.
CREATE TABLE product_categories (
    code        text PRIMARY KEY CHECK (code ~ '^[a-z0-9][a-z0-9-]{1,29}$'),
    label       text NOT NULL CHECK (length(label) BETWEEN 1 AND 40),
    -- The filter chip employees see. Categories that share a chip are listed together (travel sits under "Home and travel").
    chip        text NOT NULL CHECK (length(chip) BETWEEN 1 AND 40),
    sort_order  integer NOT NULL DEFAULT 0,
    is_active   boolean NOT NULL DEFAULT true
);

INSERT INTO product_categories (code, label, chip, sort_order) VALUES
    ('vehicle',    'Vehicle',           'Vehicle',          10),
    ('home',       'Home',              'Home and travel',  20),
    ('travel',     'Travel',            'Home and travel',  30),
    ('device',     'Phone and devices', 'Phone & devices',  40),
    ('health',     'Health',            'Health',           50),
    ('life',       'Life',              'Life',             60),
    ('investment', 'Investment',        'Investments',      70);

ALTER TABLE products DROP CONSTRAINT IF EXISTS products_category_check;
ALTER TABLE products ADD CONSTRAINT products_category_fkey FOREIGN KEY (category) REFERENCES product_categories(code);

-- Icons beyond the built-in set: one SVG path (24 x 24 grid, drawn as an outline), restricted to path-data characters.
CREATE TABLE product_icons (
    code   text PRIMARY KEY CHECK (code ~ '^[a-z0-9][a-z0-9-]{1,29}$'),
    label  text NOT NULL CHECK (length(label) BETWEEN 1 AND 40),
    path   text NOT NULL CHECK (length(path) BETWEEN 5 AND 4000 AND path ~ '^[MmLlHhVvCcSsQqTtAaZz0-9 ,.-]+$')
);
