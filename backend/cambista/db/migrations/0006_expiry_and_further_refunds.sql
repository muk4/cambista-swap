ALTER TABLE swaps ADD COLUMN watch_until timestamptz;

ALTER TABLE chain_state ADD COLUMN watch_cursor text;
ALTER TABLE chain_state ADD COLUMN read_through timestamptz;
UPDATE chain_state SET watch_cursor = cursor;

CREATE FUNCTION refuse_a_refund_without_its_swap_and_deposit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'a_refund_has_its_swap_and_deposit' USING ERRCODE = 'check_violation', CONSTRAINT = 'a_refund_has_its_swap_and_deposit';
END
$$;

CREATE TRIGGER a_refund_has_its_swap_and_deposit BEFORE INSERT OR UPDATE ON payments
FOR EACH ROW WHEN (NEW.kind = 'refund' AND (NEW.swap_id IS NULL OR NEW.deposit_id IS NULL))
EXECUTE FUNCTION refuse_a_refund_without_its_swap_and_deposit();
