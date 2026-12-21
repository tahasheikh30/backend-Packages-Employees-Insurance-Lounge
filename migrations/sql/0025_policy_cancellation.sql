-- An employee asks to cancel; underwriting confirms from a date. The settlement (what the insurer keeps, what is returned)
-- is stored on the policy when it is cancelled.
ALTER TABLE policies
    ADD COLUMN cancellation_requested_at timestamptz,
    ADD COLUMN cancellation_reason       text,
    ADD COLUMN cancelled_at              timestamptz,
    ADD COLUMN cancelled_by              uuid REFERENCES users(id),
    ADD COLUMN cancel_effective_date     date,
    ADD COLUMN cancel_basis              text CHECK (cancel_basis IN ('free_look','pro_rata')),
    ADD COLUMN cancel_earned             numeric(14,2),
    ADD COLUMN cancel_refund             numeric(14,2),
    ADD COLUMN cancel_shortfall          numeric(14,2),
    ADD COLUMN cancel_note               text,
    ADD CONSTRAINT policies_cancelled_has_settlement
        CHECK (status <> 'cancelled' OR (cancelled_at IS NOT NULL AND cancel_effective_date IS NOT NULL AND cancel_refund IS NOT NULL));
