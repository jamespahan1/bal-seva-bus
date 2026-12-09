# Legacy import: mapping and decisions

The input is the old app's **Data → Export Data** file (`TRANSFER_COLUMNS`, old client code L:8-18). The command is `flask import-legacy <csv> [--dry-run]`.

## Mapping
| Export | New schema |
|---|---|
| CURRENT_SESSION | `academic_sessions.is_current`. Earlier sessions are marked closed. |
| BUS Name / DriverName / DriverPhone | `buses.name`. A `drivers` row (deduplicated by name) becomes the bus's assigned driver. Registration and documents are entered later. |
| STOP (the old "routes") | One `routes` row and one `stops` row per name. Real stops and distances are entered later. |
| STUDENT | `students`, matched across sessions by the old `Id`, plus one `student_enrolments` row per session (join, fee-till, paused, left). |
| STUDENT.MonthlyFee | A `student_fee_rates` override effective from that session's June. |
| STUDENT.OpeningBalance | A `fee_charges` row of kind `opening`. |
| PAYMENT | `payments` (source `legacy`, `legacy_key` = PaymentKey, which is UNIQUE), allocated to the month the payment was entered against. |
| PAYMENT.Discount | `payments.discount` plus a `fee_adjustments` row (discount) on that month. |
| PAYMENT.Mode / PaymentNote | `cash` / `upi` / `other`, with the note kept as `reference`. |
| DELETED_PAYMENT | `payments` (status reversed) plus `payment_reversals`, keeping the old reason, deleter and time. |
| USER | `users`: argon2 hash kept, **role NULL** (cannot log in), password change forced. |
| DIESEL and others | Reported as SKIP. Fuel and expenses are a later milestone. |

Legacy receipt numbers use the series `BSL/<session>/NNNN`, numbered per session in payment-date order. Deleted payments are included in the numbering.

## Decisions
1. **Over-settlement the old app ignored.** In the old app, settlement above the fee or opening balance counted toward "paid" but was ignored in "due". The new system keeps it as **held credit** on the payment: visible, never auto-applied. The real export has 7 such student-session rows, Rs 12,050 in total. The owner decides per case whether to refund it, apply it (*Release held credit* on the payment) or write it off.
2. **Left students.** The export has no left month. It is inferred as the last month with a payment and flagged on the student page ("please confirm"). If there are no payments in the session, there is no monthly billing. With the real data this produces no new dues.
3. **Uncarried students (owner decision, 2026-11-30).** Some 2025-26 students have an old `computeCarryForward` greater than 0 but no 2026-27 record. They are created in 2026-27 with that amount as an opening balance, carrying **the old dues only**: enrolment status left, no 2026-27 monthly billing. The owner can switch any of them to active. Students who owe nothing are not created.
4. **Carry-forward link.** For students present in both sessions, the old-session charges are closed with `carry_forward` adjustments equal to the next session's opening balance, so the debt is never counted twice.
5. **Orphan deleted payment.** A deleted payment whose student is in neither session is attached to a placeholder student (status left, no enrolment), so the reversal is kept.

## Verification gates (any failure means a rollback and exit code 2)
- Row counts per RecordType and session.
- Payment amount and discount per session, and the total.
- Mode split.
- Deleted payments: count and total, and none still allocated.
- Opening balances per session, as exported, plus the adjusted figure.
- Per student, recomputed with the old formulas (`legacy/formulas.py`, a direct port of L:991, L:1166, L:1378-1452, L:7550):
  - paid, discount and previous balance remaining
  - session due, compared against the new due to date + upcoming + amount carried out
- Held credit equals the over-settlement found by the old formulas.
- Carry-forward:
  - the old formula equals the next session's opening balance for every carried student
  - the total of closed charges equals the opening balances plus the uncarried amounts

## Past sessions (item 16)
`flask import-legacy <file> --session 2025-2026` imports one session's rows. A file's CURRENT_SESSION never
overrides a newer current session in the database, closed sessions are never reopened, and an older session is
linked to the next session's opening balances already in the database (no double counting). See
[SESSIONS.md](SESSIONS.md).
