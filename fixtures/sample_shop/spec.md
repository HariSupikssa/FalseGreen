# Sample Shop Spec v1 (pinned input for M1)

Business rules for the bundled sample target. The mutation key for every
mutant is derived from the SHA-256 of this file plus path, operator, span
and replacement, so editing this spec changes all mutation keys.

## R1 — Discount eligibility (boundary rule under test)
Orders with a total of **INR 1000 or more** qualify for a discount.
`discount_eligible(total_inr)` returns True when `total_inr >= 1000`.

## R2 — Discount amount
Eligible orders get a 10% discount: `discount_amount(total) == total * 0.10`
when eligible, else `0`.

## R3 — Shipping
Members always get free shipping. Non-members get free shipping when
`total_inr >= 500`, otherwise a flat fee of INR 49.

## R4 — Bulk bonus
Quantities strictly greater than 10 earn a bulk bonus of 50 loyalty points.

## R5 — Loyalty points (AMBIGUOUS — expect needs_human)
Orders earn 1 point per INR 10 of total. This spec does **not** state whether
cancelled orders earn, keep, or lose points. Any mutant touching cancelled
order points MUST be classified `needs_human`, never auto-judged.
