# Sessions (item 16)

A session runs **June to May** (for example June 2026 to May 2027). Fees are charged for **11 months, June to
April**; May has no fee. Receipts are numbered per session: `BS/2026-27/00001`, `BS/2027-28/00001`; imported
old-app receipts use `BSL/<session>/NNNN`.

## What already existed before this item
- `academic_sessions` (start year, label, `is_current`, `is_closed`) and one `student_enrolments` row per
  student and session (join month, fee-till month, pauses, left month).
- The fee engine billed only the 11 months (`months.session_months`), so May was never charged, and dues were
  "as of today" (later months are upcoming, never due).
- One `opening` charge per enrolment holds a balance brought in from the session before; the old session's
  charges are closed with `carry_forward` adjustments of the same amount (nothing counted twice).
- A one-step "Close & carry forward" on Settings > Sessions, and a session chip in the top bar that only showed
  the current session. Pages always showed the current session (reports and accounts had their own selector).
- The M3 import loaded every session in the old app's file and verified it with the old formulas.

## Session states
| State | Meaning |
|---|---|
| current | New payments and billing belong to it by default. |
| upcoming | Created ahead of time (e.g. in May). Students are listed for it; nothing is billed and no balance moves until the owner starts it. |
| past | Closed. Read-only unless the owner switches on "Allow changes to this session". |

Columns added (migration `b8c3d5e7f9a2`): `academic_sessions.is_upcoming`, `allow_changes`, `started_at`,
`closed_at`; `student_enrolments.class_name` (the class in that session). A deploy changes no data: every
existing session keeps its state.

## Session switcher
The top-bar chip opens a menu of all sessions (Current / Upcoming / Closed). The choice is kept in the login
cookie. While another session is viewed every page shows a banner ("You are viewing 2025-2026, a past session.
Read-only.") with a button back to the current one. Following the viewed session:
- Dashboard: its students, dues, payments, collections chart (a past session shows April, as it ended).
- Students: the students enrolled in it, their class/bus in that session, "Unpaid" and "Brought forward" for a
  closed session. Student page: that session's ledger rows, payments and totals.
- Payments register, receipts, expenses and fuel (by its dates, June 1 to May 31; pending items always show),
  odometer, collection statement, accounts and every accounts report and their PDF/Excel exports.
- The AI assistant is told which session is viewed and its tools default to that session's dates; "who owes"
  for a past session lists what was left unpaid and what was brought forward.
Drivers are not affected.

## Read-only past sessions
- While a closed session is viewed, any change to students, payments, approvals, expenses, fuel, accounts, fee
  settings, WhatsApp or masters is refused.
- Whatever is viewed, the services refuse by date: a payment, reversal or mode change in a closed session, an
  expense or fuel fill dated in it, a transfer/reconciliation/opening balance in it, an odometer correction.
  Billing months and fee terms of a closed session are never changed.
- Held-credit decisions (apply / refund / write-off) are today's actions and stay allowed.
- **Allow changes to this session** (Settings > Sessions, superadmin only, reason required) lifts the lock for
  late corrections; on and off are written to the audit log, and a banner shows it is open. The session stays
  closed (nothing is re-billed).

## Starting a new session (Settings > Sessions, superadmin only)
1. **Preview** lists every active student of the current session, ticked, with bus, route, stop, class now →
   class next (promoted by one; each can be edited), June's monthly fee and the unpaid balance that will be
   brought forward; and the students who already left but still owe. Untick students who are leaving.
2. **Confirm.** Before 1 June the session is created as **upcoming**. From 1 June it is started at once.
   An upcoming session is started with its **Start** button from 1 June. It is never started automatically;
   from 1 June the dashboard reminds the office until it is started.
3. **Start** bills the old session's remaining months up to April, uses any advance credit, closes each
   student's outstanding charges with `carry_forward` and opens one opening charge in the new session for the
   total, shown as "Brought forward from 2026-27". Unticked students are marked left; if they owe, they are
   brought forward for the old dues only (no monthly fee). The old session becomes closed and read-only. Fee
   settings are per student and per stop with effective dates, so they simply continue.

## The 2025-26 import and why nothing is counted twice
**What the old app exports.** Data > Export CSV writes *every* session in one file, whatever session is
selected. `bal_seva_transfer_2025-2026.csv` and `bal_seva_transfer_2026-2027.csv` are identical except the
`CURRENT_SESSION` row (the session selected when exporting). Both hold 2025-26 (46 students, 394 payments) and
2026-27 (89 students, 282 payments, 3 deleted payments).

**Production already has 2025-26.** The first import (M3) loaded both sessions from the 2026-27 file:
2025-26 is closed with 46 enrolments, 394 payments (Rs 5,39,700); its unpaid Rs 91,750 was closed by
carry-forward into the 2026-27 opening balances (Rs 77,500 exported by the old app + Rs 14,250 for three
students the old app failed to carry, owner decision of 2026-11-30).

**How a 2026-27 opening balance relates to 2025-26 dues.** In the old app, a 2026-27 student's
`OpeningBalance` *is* their 2025-26 unpaid amount (`computeCarryForward`). The importer checks this for every
student. So the same debt appears twice in the export: as unpaid 2025-26 months and as the 2026-27 opening.
The new system keeps it once: the 2025-26 charges are closed with `carry_forward` adjustments equal to the
2026-27 opening balance, so 2025-26 shows Rs 0 unpaid ("brought forward") and the debt lives only in 2026-27.

**Importing a past session's file.** `flask import-legacy <file> [--session 2025-2026] [--dry-run]`:
- The file's `CURRENT_SESSION` never wins over a newer current session already in the database, and a closed
  session is never reopened (before this change the 2025-26 file would have made 2025-26 current again).
- A session older than the current one is loaded closed.
- If the next session is already in the database (2025-26 imported after 2026-27), its charges are closed by
  carry-forward up to each student's opening balance there; students the old app did not carry get an "old
  dues only" enrolment (as before).
- Students already in the database keep the details the office has; an older file only fills blanks.
- A placeholder made earlier for a deleted payment is merged into the real student when it arrives.
- Verification (same gates as M3) plus **No double counting**: carry-forward closed on 2025-26 = the 2026-27
  opening balances of those students; 2025-26 left unpaid; today's total due before and after, which may grow
  only by balances that were not already in 2026-27.

**Tested on a scratch PostgreSQL 16 with the real files (aggregates only):**
| Scenario | Result |
|---|---|
| Whole file in one go (as production) | 2025-26 closed, 6,20,000 billed, 91,750 carried, 0 unpaid; 2026-27 current, total due Rs 5,39,950, held 12,050 — identical to production |
| Only 2026-27, then the 2025-26 file `--session 2025-2026` | Due 5,25,700 → 5,39,950 (+14,250 = the three uncarried students only); end state identical to the one-go import; verification passed |
| The same again | Nothing created |
| Production-like database, then the whole 2025-26 file, then `--session 2025-2026` | Nothing created; 2026-27 stays current, 2025-26 stays closed; verification passed |

So importing the owner's 2025-26 file into production adds nothing; the only effect is filling the class of
each 2025-26 enrolment for the past-session view.
