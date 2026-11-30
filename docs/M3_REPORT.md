# Milestone 3 report

This continues from M1 and M2 on branch `m1-core`. 119 tests pass (`.venv/bin/pytest`). No real external API was called: the WhatsApp, Anthropic and Web Push clients are mocked in tests.

## What was built
1. **WhatsApp (official Meta Cloud API only)**
   - **Configuration:** comes from the environment (`WHATSAPP_TOKEN`, `_PHONE_NUMBER_ID`, `_BUSINESS_ACCOUNT_ID`, `_APP_SECRET`, `_VERIFY_TOKEN`). If any value is missing, the screens say "not set up" and explain how to set it up; nothing crashes.
   - **Templates:** a registry with five message types: monthly fee reminder, outstanding notice, payment confirmation, receipt sharing (the PDF goes as a document header via media upload) and transport announcement.
     - Variables are filled automatically. Amounts due are always as of today, never future months.
     - An admin screen maps each type to its Meta-approved template name and language and shows a preview.
     - `docs/WHATSAPP_SETUP.md` has the exact texts to submit to Meta (Utility category), sample values, and step-by-step setup for the owner.
   - **Sending:**
     - Send buttons on the student profile and ledger and on the receipt; bulk send from the pending-dues list and the monthly statement.
     - Bulk send can filter by bus, status and "due today". Students without a valid Indian mobile are skipped and listed as **"not sent: no phone"** (also "opted out" or "nothing due"). Numbers are normalised to E.164 (+91).
     - Messages go through a DB-backed **job queue** run by `flask run-worker`, with rate limiting and retries with backoff.
   - **Webhook:** `/webhooks/whatsapp` handles the GET verify step and POSTs checked with **X-Hub-Signature-256**. It records sent, delivered, read and failed with timestamps, plus inbound replies. **STOP** opts a parent out and START opts them back in.
   - **History:** a message history screen with filters, and per-student history on the profile.
   - **Manual fallback:** "Share via WhatsApp (manual)" `wa.me` links, clearly labelled.
2. **AI assistant**
   - **Interface:** a side panel on every page plus a full page. Admins and accountants get the full version. Drivers get a limited version: their own bus's students, those students' dues, and their own submissions.
   - **Model:** Anthropic API, `claude-sonnet-5-5` by default (`AI_MODEL`), key from `ANTHROPIC_API_KEY` only. Requests use server-side refusal fallback (`fallbacks: "default"`).
   - **Read-only tools:** collections, expenses, unpaid students as of today, student payment history, mileage, fuel spend ranking, monthly income vs expenditure, pending submissions and held-credit cases. They run through the same service layer as the screens. Tool sets depend on the role, and the server refuses any tool outside the user's set.
   - **Answers from data only:** every Rs/₹ amount in an answer must appear in the tool output, or the answer is withheld and only the data is shown. The data table behind each answer is shown under it.
   - **Write actions** ("approve submission 12", "send reminders to Bus 1") only create an **action card**. An admin's click posts to the normal permission-checked endpoint. Drivers can never trigger financial actions.
   - **Audit:** an `ai_audit` table logs every question, tool call (name, arguments, row count), answer and confirmed action, with an admin viewer. With no key, the assistant shows "not set up".
3. **Monthly collection report:**
   - Bus, driver and month filters, with PDF and Excel export.
   - A **"Copy WhatsApp text"** button gives a plain-text summary per bus with no children's names; it is also available as `.txt`.
   - A "Remind pending parents" shortcut.
4. **PWA**
   - **Install:** a manifest ("Bal Seva Bus", standalone) with icons generated from a navy/green bus mark (`scripts/make_icons.py`; drop in the real logo later). Android gets an install button.
   - **Service worker:** cache-first for static files (with versioned URLs) and network-first for pages, with an offline page.
   - **Offline driver entries:** fee, fuel and bill entries made offline are queued in IndexedDB, shown as **"Waiting to send"**, and re-sent automatically when the connection returns. Idempotency keys mean a resend never creates a duplicate.
   - **Web Push** (VAPID keys from the environment; `flask vapid-keys` generates them):
     - Admins are notified of new driver fee, fuel and bill submissions.
     - Drivers are notified when theirs are approved or rejected.
     - Subscriptions are kept per user and dead ones are dropped. Where push isn't supported (iOS without install) it silently does nothing and explains why.
   - **Page speed:** scripts are deferred, fonts are self-hosted, and dashboard content no longer depends on animations.
5. **Dashboard:** every card from brief §15:
   - Students, buses and active drivers
   - Monthly collections and outstanding
   - Monthly expenses, fuel expenditure and net surplus or deficit
   - Recent payments, recent fuel submissions and pending approvals (fees + fuel + bills)
   - Charts are clickable: a month bar opens that month's statement, and a bus bar opens reminders for that bus.
6. **Owner decisions made during M3:**
   - **UPI** now posts to a renameable **"Director account"**, applied to legacy imports too. It is its own line in cash flow and reports, and you can record a **Cash → Director account** transfer.
   - **Legacy "Other" payments** (5 receipts, Rs 8,200) post to an **"Unclassified receipts"** clearing account and are listed on **"Payments needing a mode"**.
   - **Change payment mode** is admin-only, needs a reason and is audited. The journal moves the money between accounts and the receipt number does not change.
   - **Custom payment modes:** admins can add their own modes, each mapped to an account.

## Bugs found and fixed during M3
- The job queue lost its attempt counter when a send failed, so retries would never stop.
- A push subscription could be written half-built.
- The cache-first service worker would have kept serving old CSS and JS after a deploy; asset URLs are now versioned.
- WhatsApp reminders could say "due by" a date already in the past.
- Dashboard tiles could stay invisible if the browser paused animations.

## Legacy import still verifies (real CSV, aggregates only)
Fresh throwaway database, all checks passed (0 FAIL):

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

Account balances after import, as of each session's end:
- 2026-27: Cash Rs 1,85,300, Director account Rs 2,94,100, Unclassified receipts Rs 8,200 (the 5 legacy "Other" receipts).
- Opening balances are not entered yet, so they count as 0.

## Screenshots (synthetic demo data), in `docs/screenshots/`
The assistant screenshots use a **scripted stand-in for the model**, because there is no API key here. It calls the real tools; the tables show real query results from the demo database. WhatsApp statuses come from the fake API plus simulated webhook calls.

| File | Shows |
|---|---|
| `m3-whatsapp-bulk-send.png` | Bulk send with preview and per-student skip notes |
| `m3-message-history.png` | Message history: delivered, read, failed and skipped messages, and an inbound reply |
| `m3-ai-pending-fees.png` | Assistant answering a pending-fees question, with the data table it used |
| `m3-ai-action-card.png` | Proposed "approve submission" action card waiting for confirmation |
| `m3-driver-pwa-offline-phone.png` | Driver phone view offline, with entries "waiting to send" |
| `m3-push-prompt-phone.png` | Driver "Get approval alerts" push opt-in |
| `m3-dashboard.png` | Finished dashboard |
| `m3-whatsapp-templates.png` | Template mapping and preview |

**Screenshot limits:**
- The PWA screenshot is the phone-width view the installed app shows. A real home-screen install, and the browser's own install and permission dialogs, can't be captured in the embedded test browser.
- The push opt-in is the in-app card; clicking it opens the browser's permission prompt.

## Go-live list: accounts and keys the owner must create
1. **Server and domain:** a VPS (Docker) and a domain name pointing at it. Caddy gets HTTPS automatically. HTTPS is required for the PWA, push and the WhatsApp webhook.
2. **`SECRET_KEY`:** a long random string in `.env`.
3. **PostgreSQL password:** set `POSTGRES_PASSWORD` in `.env`.
4. **Meta / WhatsApp**, all from the steps in `docs/WHATSAPP_SETUP.md`:
   - **Accounts to create:**
     - a Facebook login for the owner
     - a **Meta Business portfolio**, with business verification completed
     - a **Meta developer app** (Business type) with WhatsApp added
     - a **dedicated phone number** that is not on the WhatsApp app, with an approved display name
     - a **system user** with a permanent token
     - a **payment method** in WhatsApp Manager
     - five **approved templates**
   - **Values for `.env`:** `WHATSAPP_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_BUSINESS_ACCOUNT_ID`, `WHATSAPP_APP_SECRET`, and a self-chosen `WHATSAPP_VERIFY_TOKEN`.
   - **Webhook:** set the URL `https://<domain>/webhooks/whatsapp` in the app and subscribe to `messages`.
5. **Anthropic:** an account at console.anthropic.com with billing, and an **API key** in `ANTHROPIC_API_KEY`. The assistant (`AI_MODEL`, default `claude-sonnet-5-5`) and fuel OCR (`OCR_MODEL`, default `claude-haiku-5-5`) use it. Optionally set a monthly spend limit in the console.
6. **Web Push:** run `flask vapid-keys` once on the server and put `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY` and `VAPID_SUBJECT=mailto:<owner email>` in `.env`. No outside account is needed.
7. **Worker:** run `flask run-worker` as a second container, or `flask run-worker --once` from cron every minute, to send WhatsApp messages and push notifications.
8. **Backups:** off-site storage (for example Backblaze B2 or Cloudflare R2) for the nightly `flask backup` archives. This is planned for the deployment milestone.
9. **Real logo:** a square PNG. Put it at `uploads/branding/logo.png` for receipts and `balseva/static/icons/source.png` for the app icon, then run `python scripts/make_icons.py`.

## Decisions for the owner
1. **Fee due day:** reminders say "due by the 10th" (`FEE_DUE_DAY`). Once the 10th has passed, they say "due by today". Is the 10th right?
2. **Template wording:** check the five texts in `docs/WHATSAPP_SETUP.md` before submitting them to Meta (English; a Marathi or Hindi version could be added as a second language).
3. **Bulk reminders:** confirm that they only go to parents with dues as of today, and that announcements go to all selected parents.
4. **Assistant access:** confirm that accountants should get the assistant without action cards, and that drivers should get the bus-only version.
5. **Legacy receipts and accounts:**
   - The 5 legacy "Other" receipts (Rs 8,200) are waiting on *Payments needing a mode*.
   - The unused separate "UPI" account can be renamed or ignored, now that UPI posts to the Director account.
