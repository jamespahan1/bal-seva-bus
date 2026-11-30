# Milestone 1 report

## What was built
- **App:** Flask 3 app factory, SQLAlchemy 2 + Alembic, Flask-Login, CSRF, argon2.
  - Money is `Numeric(12,2)`/Decimal.
  - Runs on SQLite for development and is PostgreSQL-ready.
  - `docker-compose.yml` runs the app, PostgreSQL 16 and Caddy.
- **Roles:** superadmin, admin, accountant (read-mostly, may record counter collections) and driver.
  - Lockout and IP throttling.
  - Forced password change; no default admin (`flask create-admin`).
- **Drivers** are confined to `/driver/*` and scoped on the server to their buses.
- **Masters:** sessions (June to April), buses (registration, capacity, insurance/permit/fitness/PUC with expiry, driver, conductor), drivers, conductors, routes with ordered stops and km, fee slabs, and students with per-session billing (join, fee-till, pauses, left month). Records are deactivated, never deleted.
- **Fee engine:**
  - Distance slabs with effective-from versions, and versioned per-student overrides with a recurring discount.
  - Monthly charges.
  - Dues are as of today; future months show as upcoming.
  - A student who left keeps unpaid months up to the left month.
- **Payments:**
  - Modes: cash, UPI, bank, cheque (with reference).
  - Partial and advance payments, allocated oldest first; extra money becomes credit that is auto-applied.
  - Carry-forward to the next session.
  - Idempotency key plus duplicate-signature warning.
  - Atomic receipt numbers per session.
  - Reversals keep a record and never delete.
- **Driver flow:** submit, then the admin verifies (can correct amount, discount or mode) or rejects with a reason. Approval creates a payment, a receipt, a PDF and a ledger entry. Drivers can see the status of their submissions.
- **Outputs:**
  - PDF receipt (parent and office copies, logo slot).
  - Student ledger.
  - Bus-wise monthly collection statement with bus, driver and month filters, exported as PDF or Excel.
- **Bulk entry:** per-bus keyboard grid for parent details, and an Excel download/upload that is all-or-nothing validated.
- **Audit log**, a **dashboard** with Chart.js, and **backup/restore** CLI commands.
- **Legacy importer:** `flask import-legacy`.

## Tests
54 passed (`.venv/bin/pytest`).

## Importer verification on the real export (aggregates only)
Run into a throwaway SQLite database at `instance/legacy-import.db` (gitignored) on 2026-11-30:

```
Created this run: nothing (already imported)
== Row counts per RecordType and session (export -> database)
  [OK] BUS 2025-2026: expected 2, got 2
  [OK] BUS 2026-2027: expected 3, got 3
  [OK] CURRENT_SESSION -: expected 1, got 1
  [OK] DELETED_PAYMENT 2026-2027: expected 3, got 3
  [SKIP] DIESEL -: 1 row(s) not imported in this milestone (total Rs 2,000)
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

== New-system position as of today (dues exclude future months)
  outstanding as of Nov 2026: Rs 4,08,150; upcoming (not yet due): Rs 6,59,000; free credit: Rs 0; held credit: Rs 12,050
  left students with inferred left month: 0; payments without a billable month (held): 0

VERIFICATION PASSED (dry run, rolled back)
```

Re-running the import creates nothing ("already imported"), and running `flask generate-charges` afterwards changes nothing.

Cross-check: outstanding to date Rs 4,08,150 + upcoming Rs 6,59,000 = Rs 10,67,150. That equals the old 2026-27 whole-session due (Rs 10,43,300) + previous balance remaining (Rs 9,600) + the 3 carried students (Rs 14,250).

## Decisions for the owner
1. **Held credit:** Rs 12,050 across 7 student-session rows was settled above the fee in the old app, which ignored it. It is now visible as held credit. For each case: refund it, apply it, or write it off. Some cases look like double entries (2 payments for the same month).
2. **Left months:** the export has none. They were inferred from the last payment for the 2 students marked left in 2026-27 who had payments, and flagged for confirmation. With this data no new dues arise.
3. **Receipt numbers:**
   - Format is `BS/2026-27/00001` for new payments and `BSL/2025-26/0001` for legacy ones.
   - The year is the academic session (June to April), not the April-to-March financial year.
   - Confirm both choices.
4. **Accountant role:** confirm that the accountant may record counter collections. It is one line in `permissions.py`.
5. **Fee slabs:** no km slabs or stop distances exist yet, so imported students keep their old monthly fee as an override.
6. **Diesel:** 1 diesel row (Rs 2,000) was not imported; fuel is a later milestone.
