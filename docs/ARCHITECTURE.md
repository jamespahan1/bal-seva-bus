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

## Milestone 2

- **Uploads** (`services/storage.py`, `services/uploads.py`):
  - The `Storage` interface has `LocalStorage` now; an S3-compatible backend plugs in later through `STORAGE_BACKEND`.
  - File type is sniffed from the bytes. Images are re-encoded as JPEG, which applies EXIF rotation and strips metadata, and are downscaled to at most 2000 px. PDFs are accepted for bills only. The limit is 10 MB per file.
  - The SHA-256 of the original upload is kept for duplicate detection.
  - Files are served only through `/files/<id>` (staff with `files.view`) and `/driver/files/<id>` (the uploader).
- **OCR** (`services/ocr.py`):
  - An `OcrProvider` interface with `ClaudeVisionProvider`. It sends one image or PDF per call to `claude-haiku-5-5` and gets structured JSON output (`output_config.format`, json_schema) with a value and a confidence for every field.
  - With no key, or on any error, `NoProvider` returns an explanatory message and the form falls back to manual entry. Tests inject fakes with `set_provider`.
- **Fuel** (`services/fuel.py`): draft (photos plus OCR) → the driver reviews → pending → the admin approves (with corrections) or rejects.
  - Approval creates the fuel `Expense` and its journal posting.
  - An odometer reading lower than the previous approved one, or a duplicate bill (same bus + bill no + date, or the same image hash), blocks approval until the admin gives a reason.
  - Mileage is full tank to full tank: litres = every fill after the previous full tank, up to and including this one. A reading that goes backwards restarts the chain. Fills with an unknown full-tank flag (legacy) never anchor a segment.
- **Expenses** (`services/expenses.py`):
  - Driver bills arrive as pending; admin entries are approved at once.
  - A correction is a reversal plus a new linked expense; a reversal keeps the row and posts a reversing entry.
  - Categories with `document_field` (insurance, permit, fitness, PUC) update the bus's number and expiry on approval.
- **Accounts** (`services/ledger.py`, `services/accounts.py`): a double-entry journal.
  - Every fee receipt, receipt reversal, credit refund, approved expense, expense reversal and transfer posts one balanced `JournalEntry`. Its `source` is unique, which makes posting idempotent (`post_all_missing`).
  - Asset balances are the session opening balance plus postings. Income and expense figures come from the income and expense accounts.
  - Net operating surplus = income − expenses. Receivables are computed from the fee engine and shown separately.
  - Reconciliation records the counted amount, the system balance and the difference; it never changes the books.
- **Stop fees** (`services/stopfees.py`):
  - The fee for a month is: the student override, else the latest `StopFee` of the pickup stop on or before that month, else the km slab when `fee_slabs_enabled` is on.
- **Held credit** (`services/heldcredit.py`):
  - Over-settlement is grouped per student and session. The owner can apply it to the next dues (release the hold), refund it (a `CreditSettlement` plus a journal refund from the chosen account), write it off (a `CreditSettlement`; the money stays income), or reverse a wholly-duplicate receipt.
