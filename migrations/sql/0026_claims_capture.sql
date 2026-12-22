-- What a claim captures beyond its type and date: the amount claimed, the facts the claim type asks for (hospital, police report
-- number, claimant), what the claims team approved and settled, and when. Turnaround is worked out from these dates.
ALTER TABLE claims
    ADD COLUMN amount_claimed  numeric(14,2) CHECK (amount_claimed > 0),
    ADD COLUMN claim_details   jsonb NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN approved_amount numeric(14,2) CHECK (approved_amount >= 0),
    ADD COLUMN settled_amount  numeric(14,2) CHECK (settled_amount >= 0),
    ADD COLUMN decided_at      timestamptz,
    ADD COLUMN settled_at      timestamptz;

UPDATE claims SET decided_at = updated_at WHERE status IN ('approved','rejected','settled');
UPDATE claims SET settled_at = updated_at WHERE status = 'settled';

ALTER TABLE claims
    ADD CONSTRAINT claims_settled_has_date CHECK (status <> 'settled' OR settled_at IS NOT NULL);

-- Which line of the claim type's checklist a document answers ('other' for anything else).
ALTER TABLE claim_documents ADD COLUMN kind text NOT NULL DEFAULT 'other';

-- The nominee of a term life policy is asked for when the cover is requested, so a death claim knows who to deal with.
UPDATE plans SET terms = terms || '{"detail_keys": {"beneficiary_name": "text", "beneficiary_relationship": "text", "beneficiary_cnic": "text"}, "optional_keys": ["beneficiary_cnic"]}'::jsonb
WHERE product_id IN (SELECT id FROM products WHERE code = 'term-life') AND NOT terms ? 'detail_keys';
