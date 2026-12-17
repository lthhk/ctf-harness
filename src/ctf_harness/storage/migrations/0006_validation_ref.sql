-- The validation row keeps the validator that produced the verdict: the
-- console shows the judge, not only the verdict.
ALTER TABLE validations ADD COLUMN validator_ref TEXT NOT NULL DEFAULT '';
