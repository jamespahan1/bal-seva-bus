# Milestone 2 report

This continues from Milestone 1 on branch `m1-core`.

## What was built
- **Uploads:**
  - Storage abstraction (local disk now, S3-compatible later).
  - Type is checked from the file bytes; 10 MB limit; images downscaled to 2000 px with metadata stripped; PDF allowed for bills only.
  - Files are served only through permission-checked routes.
  - Phones open the camera directly (`accept="image/*" capture="environment"`).
- **Fuel with OCR:**
  - The driver uploads the bill photo and the odometer photo in one submission.
  - Claude vision (`claude-haiku-5-5`, set by `OCR_MODEL`; key from `ANTHROPIC_API_KEY` only) returns structured JSON with a confidence per field.
  - The driver reviews and corrects the values and marks full tank yes/no; the submission goes to pending. The admin approves, corrects or rejects with a reason; approval posts a fuel expense.
  - Without a key, or if the call fails, the form says so and works with manual entry.
  - Odometer-decrease and duplicate-bill checks (same bus + bill no + date, or same image hash) need an override reason before approval.
  - Reports: full-tank-to-full-tank mileage, cost per km, distance between fills, and monthly litres, spend, km and km/L per bus.
- **Expense register:**
  - The 10 categories from the brief plus PUC; admins can add more.
  - Drivers submit maintenance bills from the phone; admins add expenses directly and approve, reject or correct them.
  - Corrections and cancellations are reversal records with a reason; nothing is deleted.
  - Insurance, permit, fitness and PUC expenses can update the bus's document number and expiry.
- **Accounts:**
  - Cash, Bank and UPI accounts, with a switch for whether UPI settles straight into Bank. Opening balances are entered per account per session; until then they are 0 and the screens say so.
  - Double-entry journal: every payment, reversal, refund, approved expense, expense reversal and transfer posts a balanced entry, so balances are derived, never typed.
  - Transfers, including to "Owner drawings", with a reference. Reconciliation records the difference without changing the books.
  - Reports, each with PDF and Excel export: income register, expense register, cash flow statement, monthly income vs expenses, bus-wise P&L (with receivables shown separately), yearly summary and collections by mode.
  - Net operating surplus = recorded income − recorded expenses. Outstanding fees are never counted as income.
- **Dashboard:** expenses this month, fuel spend, net surplus (month and session), a collections-vs-expenses chart, recent fuel submissions, and pending approvals covering fees, fuel and bills.
- **Owner decisions from M1, now built:**
  - **Fees per stop:** versioned per-stop fee, with a grid and an Excel import that saves nothing if any row is invalid. An override still wins, and nobody's fee changes automatically.
  - **Override report:** lists students whose override differs from their stop fee.
  - **Km slabs:** hidden behind a setting that is off by default.
  - **Held-credit review:** one case per student and session, with likely-duplicate flags. Actions: apply to next dues, refund from an account with a reference, write off, or reverse a duplicate receipt. All are audited.
- **Importer:** imports the legacy DIESEL row as an approved fuel entry plus fuel expense, posts every legacy payment and reversal to the journal, and verifies both.

## Tests
89 passed (`.venv/bin/pytest`). The 35 new tests cover:
- mileage maths (partial fills, missing full tank, odometer rollback, fills without a reading)
- the OCR mock path, the no-key path, the provider's error and refusal handling, and that the request uses structured output (no real API calls)
- fuel approval, correction and rejection, the odometer override, and duplicate detection by bill number and by image hash
- uploads
- expense approval, reversal and correction, and the bus document update
- balances derived from postings, UPI settling to Bank, idempotent posting, cash flow, reconciliation, and P&L excluding outstanding fees
- report exports
- RBAC: drivers are blocked from accounts, expenses, fuel and files, and from other buses' data; accountants are read-only
- stop fees, the differs report and the slab setting
- held-credit apply, refund, write-off and reverse

## Importer verification on the real export (aggregates only)
Run into the throwaway database `instance/legacy-import-m2b.db` (gitignored):

```
Created this run: buses=3, charges=1002, drivers=3, enrolments=135, fuel_entries=1, journal_entries=683, payments=676, placeholder_students=1, reversals=3, routes=35, sessions=2, students=96, uncarried_students_carried=3, users=2
== Row counts per RecordType and session (export -> database)
  [OK] BUS 2025-2026: expected 2, got 2
  [OK] BUS 2026-2027: expected 3, got 3
  [OK] CURRENT_SESSION -: expected 1, got 1
  [OK] DELETED_PAYMENT 2026-2027: expected 3, got 3
  [OK] DIESEL -: expected 1, got 1
  [OK] PAYMENT 2025-2026: expected 394, got 394
  [OK] PAYMENT 2026-2027: expected 282, got 282
  [OK] STOP 2025-2026: expected 17, got 17
  [OK] STOP 2026-2027: expected 35, got 35
  [OK] STUDENT 2025-2026: expected 46, got 46
  [OK] STUDENT 2026-2027: expected 89, got 89
  [OK] USER -: expected 2, got 2

== Payment totals per session (active payments)
  [OK] 2025-2026 amount: expected Rs 5,39,700, got Rs 5,39,700
  [OK] 2025-2026 discount: expected Rs 0, got Rs 0
  [OK] 2026-2027 amount: expected Rs 4,74,100, got Rs 4,74,100
  [OK] 2026-2027 discount: expected Rs 1,200, got Rs 1,200
  [OK] All sessions amount: expected Rs 10,13,800, got Rs 10,13,800

== Mode split (count)
  [OK] mode cash: expected 328, got 328
  [OK] mode other: expected 5, got 5
  [OK] mode upi: expected 343, got 343

== Deleted payments (imported as payment + reversal)
  [OK] deleted count: expected 3, got 3
  [OK] deleted total: expected Rs 5,700, got Rs 5,700
  [OK] deleted payments with active allocations: expected 0, got 0

== Opening balances
  [OK] 2025-2026 opening balances (export): expected Rs 0, got Rs 0
  [OK] 2026-2027 opening balances (export): expected Rs 77,500, got Rs 77,500
  [INFO] 2026-2027 + students the old app failed to carry (owner decision): 3 students, Rs 14,250 -> adjusted opening balances Rs 91,750

== Per-student figures recomputed with the OLD formulas vs the new database
  [OK] students with a paid mismatch (of 135 student-session rows): expected 0, got 0
  [OK] students with a discount mismatch (of 135 student-session rows): expected 0, got 0
  [OK] students with a previous balance remaining mismatch (of 135 student-session rows): expected 0, got 0
  [OK] students with a session due mismatch (of 135 student-session rows): expected 0, got 0
  [OK] students with a student missing mismatch (of 135 student-session rows): expected 0, got 0
  [OK] previous-balance remaining, all sessions (old formula): expected Rs 9,600, got Rs 9,600
  [OK] over-settlement the old app ignored, kept as HELD credit: expected Rs 12,050, got Rs 12,050
  [INFO] held credit is on 7 student-session rows; owner decides refund / apply / write-off

== Carry-forward
  [OK] 2025-2026 -> 2026-2027: old computeCarryForward equals next opening balance: expected 39, got 39
  [OK] 2025-2026 charges closed by carry-forward: expected Rs 91,750, got Rs 91,750
  [INFO] students missing from 2026-2027: 7 (3 owing Rs 14,250 -> carried for old dues only; 4 owing nothing -> not created)
  [OK] uncarried students carried (count): expected 3, got 3

== Diesel (fuel entries + fuel expenses)
  [OK] diesel amount: expected Rs 2,000, got Rs 2,000
  [OK] diesel litres: expected 0.00, got 0.00
  [OK] diesel posted as approved fuel expenses: expected Rs 2,000, got Rs 2,000
  [INFO] legacy fuel rows have full tank = unknown; a reading or litres of 0 is stored as not recorded

== Accounts journal (every payment, reversal and expense posted, balanced)
  [OK] legacy fee income posted (net of reversals): expected Rs 10,13,800, got Rs 10,13,800
  [OK] legacy payments with a fee posting: expected 679, got 679
  [OK] legacy deleted payments with a reversal posting: expected 3, got 3
  [OK] journal balanced (total debits = total credits): expected True, got True

== New-system position as of today (dues exclude future months)
  outstanding as of Nov 2026: Rs 4,08,150; upcoming (not yet due): Rs 6,59,000; free credit: Rs 0; held credit: Rs 12,050
  left students with inferred left month: 2; payments without a billable month (held): 0

VERIFICATION PASSED
```

Held-credit review on the real data: 7 cases (student and session), Rs 12,050 held. 4 payments (Rs 5,650) are flagged as likely duplicates: a wholly-held payment with the same amount as another payment for the same month.

## Screenshots (synthetic demo data), in `docs/screenshots/`
- `m2-driver-fuel-upload-phone.png`: fuel submission on a phone, camera capture.
- `m2-driver-fuel-review-phone.png`: OCR-filled review with confidence badges, on a phone.
- `m2-admin-fuel-approval.png`: admin fuel approval.
- `m2-mileage-report.png`: mileage report.
- `m2-cash-flow.png`: cash flow statement.
- `m2-bus-pnl.png`: bus-wise P&L.
- Also: `m2-dashboard.png`, `m2-accounts.png`, `m2-expenses.png`, `m2-held-credit.png`, `m2-stop-fees.png`.

## Decisions for the owner
1. **Opening balances:** Cash, Bank and UPI opening balances for 2026-27 (and 2025-26 if wanted). Until they are entered, balances start at 0.
2. **Legacy payments and accounts:**
   - Legacy payments are posted by mode: Cash to Cash, UPI to the UPI account, and the 5 "Other" (with notes) to Bank. Confirm Bank is right for "Other".
   - Legacy cash was never deposited in these books, so the Cash balance will be large until real transfers or deposits are recorded or an opening balance is set.
3. **UPI:** should UPI settle straight into Bank? It is a switch; currently off, so UPI is a separate account.
4. **Legacy diesel row:** it has odometer 0 and litres 0 (stored as not recorded) and paid-from was assumed to be Cash. Its bill image is only on the old host.
5. **Stop fee list:** the fee per stop is needed, by grid or Excel. Then review the "fee differs from stop fee" report.
6. **Verification after go-live:** verification compares the database with the export. If the owner reverses a duplicate legacy receipt in the new system, a later re-import of the same export will report it as a difference. That is expected; a fresh export should be imported into a fresh database at cut-over.
7. **Deferred to the deployment milestone:** an S3 storage backend and an Anthropic API key in production.
