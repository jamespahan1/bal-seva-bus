# Architecture notes (Milestone 1)

## Money model
- All amounts are `Numeric(12,2)`, handled as `Decimal` (`balseva/money.py`). The `Money` column type quantises SQLite's float results back to 2-place Decimals.
- **FeeCharge**: one row per student x session x month (`kind=monthly`), plus one `kind=opening` row per session for a carried or previous balance. Charges are **materialised as months arrive** (`sync_all`, run once per month on the first page load, or by `flask generate-charges`).
  - **Due** means outstanding on charges up to the current month. An opening balance is due at once.
  - **Upcoming** means the rest of the session, projected and never counted as due. This fixes the old app's whole-session "due".
- **PaymentAllocation** links money from a payment to a charge. Allocation is oldest charge first, oldest payment first. Any unallocated money is the student's **credit**; `apply_credit` uses it as soon as a new charge appears. Credit marked as *held* (`credit_hold`) is never auto-applied.
- **FeeAdjustment** covers settlements that are not cash: a one-off discount, a waiver, or `carry_forward`, which closes old-session charges when their balance moves into the next session's opening charge. Nothing is counted twice.
- **Fee rate** for a month:
  - `StudentFeeRate` is the student's versioned history: an override fee, or NULL to use the slab, plus a recurring monthly discount. The latest version with `effective_from <= month` wins.
  - With no override, the fee comes from `FeeSlab`: `min_km <= distance < max_km`, latest `effective_from` wins. The distance is the student's own, or else the pickup stop's.
  - Changing a rate or a slab re-prices existing charges from that month. Any excess payment is released back to credit.
- **Chargeable months**: from the joining month to the fee-till month (default April), minus paused months.
  - A student marked **Left** stays billed up to the left month. The old app wiped those unpaid months.
  - Left with no left month means no monthly billing at all; this is used for "carried for old dues only".
- **Nothing financial is deleted.** A payment is cancelled with a `PaymentReversal` (reason, user, time): its allocations are released and its discounts reversed. Masters are deactivated, not deleted.

## Receipt numbers
- `ReceiptCounter` holds one row per series: `BS/2026-27` for new payments and `BSL/2025-26` for legacy ones.
- `next_receipt_number` inserts the series row if it is missing (`ON CONFLICT DO NOTHING`), then increments it with a single `UPDATE ... RETURNING`.
  - On PostgreSQL the UPDATE row-locks until commit, which is equivalent to `SELECT ... FOR UPDATE` followed by an increment.
  - On SQLite every transaction begins `IMMEDIATE` (see the app factory), so writers queue for the lock.
- A test runs 12 threads × 10 numbers and gets 120 unique, gap-free numbers, plus 10 concurrent payments.
- A payment's series is the session its payment date falls in.

## Duplicate prevention
- **Idempotency key.** Every collection form and driver form carries a one-time token, and `payments.idempotency_key` and `payment_submissions.idempotency_key` are UNIQUE. A double click or refresh returns the payment that already exists.
- **Signature warning.** The signature is student|amount|discount|mode|reference|date. If it matches an active payment, the save stops with "possible duplicate" until the user explicitly confirms.

## RBAC
- `permissions.py` maps each role to its permissions. Every view uses `@require(...)`.
- A global `before_request` confines drivers to `driver.*` endpoints, whatever URL they try.
- Driver queries go through `services/scope.py`, which filters on `Bus.driver_id == user.driver_id` on the server.
- Tests request every staff GET URL as a driver and expect 403, and check that one driver cannot see another bus's students, submissions or receipts.

## Audit
`services/audit.record()` writes the actor's user id, action, entity, summary, and before/after JSON. It is called for:
- every master or student create/update
- fee terms and slab changes
- charge re-pricing and voiding
- payment create and reverse
- submission create, approve and reject
- user changes
- account lockouts
- the legacy import

## Extension points for later milestones
- **Fuel/OCR, expenses, accounts.** Add tables beside `payments`. Payments should post to an `account_transactions` ledger: add a hook in `record_payment` and `reverse_payment`. `Bus` is already the cost centre.
- **WhatsApp.** `Student.parent_phone` is normalised to 10 digits. The dashboard counts students without a phone, and senders must skip and flag those students. Receipt PDFs are produced on demand by `receipt_pdf(payment)`.
- **AI assistant.** Read-only service functions (`student_balance`, `ledger`, `collection_statement`, `dashboard.summary`) are the natural tools. Scope them by role the way `scope.py` does.
- **PWA.** All assets are already self-hosted, and the driver screens are phone-first.
