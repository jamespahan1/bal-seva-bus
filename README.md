# Bal Seva Bus Management & Accounts

School bus management, fees and accounts web app. It replaces the old single-page app at wolf.gamer.gd.

Milestone 3 adds: WhatsApp (official Cloud API) with a background worker, an AI assistant with read-only tools, the PWA (installable, offline queue for drivers, push notifications), payment modes mapped to accounts (Director account, Unclassified receipts), and the finished dashboard and monthly report.

Milestone 2 adds: secure uploads, fuel entries with bill/odometer photo OCR and full-tank mileage, the expense register, double-entry accounts (cash/bank/UPI balances, transfers, reconciliation, income/expense/cash-flow/P&L reports), fees per stop, and held-credit review.

Milestone 1 covers: logins and roles, masters (sessions, buses, drivers, conductors, routes and stops, fee slabs, students), the fee engine, payments and receipts, the driver collection and approval flow, the ledger and collection statement, bulk entry of parent details, the audit log, the legacy importer, the dashboard and backups.

**Stack:** Python 3.12, Flask (app factory), SQLAlchemy 2, Alembic (Flask-Migrate), Flask-Login, Flask-WTF CSRF, argon2. Pages are server-rendered with Jinja and HTMX. Bootstrap 5, Chart.js, Bootstrap Icons and the Inter font are all vendored. PDFs use reportlab and Excel files use openpyxl. PostgreSQL 16 is the production database; development and tests run on SQLite.

## 1. Set up (development)

```bash
# Python 3.12 without a system-wide install, via uv (https://docs.astral.sh/uv/)
uv python install 3.12
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements-dev.txt

cp .env.example .env
# then edit .env: set SECRET_KEY (python -c "import secrets; print(secrets.token_hex(32))")
export FLASK_APP=balseva:create_app
.venv/bin/flask db upgrade            # creates instance/balseva.db (SQLite) from the Alembic migrations
```

## 2. Create the first admin

There is no default password. Create the first login from the command line:

```bash
.venv/bin/flask create-admin --username owner --name "Owner Name"   # asks for the password twice
```

That account is a **superadmin**. It can create the other logins under *Admin → Users & roles*.

Roles:

| Role | Can do |
|---|---|
| superadmin | Everything, including users and roles |
| admin | Masters, students, fees, counter collection, approving driver collections, reversals, bulk entry, sessions |
| accountant | Read everything, export reports, record counter collections. Cannot edit masters or fees, approve or reverse. |
| driver | Only the driver portal. Sees only the students, stops and parent phones of the bus(es) assigned to their driver record, plus those students' pending fees. Can submit collections for approval. |

The role map lives in one file, `balseva/permissions.py`.

**Deleting a login** (*Settings → Users & roles → Delete*, owner/superadmin only, with the owner's password and a
"Delete <username>?" confirm). Nobody can delete their own login or the last active superadmin. A login that no
record points at is erased. A login that records point at (found from every foreign key to `users.id`) becomes a
tombstone: `deleted_at` is set, it loses its role, password, driver link and push subscriptions, is signed out
everywhere, its username is freed (it becomes `deleted~<id>`, the old one is kept in `deleted_username`) and it is
hidden from the users list (*Show deleted* brings it back) and every picker; receipts, reports and the audit log keep
showing the name, marked "(deleted)". Every delete is in the audit log. See `balseva/services/users.py`. A driver login must be linked to a driver record. The driver sees the buses whose *Assigned driver* is that record.

**Notifications (item 21).** The owner's notification centre: a bell in the top bar, the *Notifications* page (Today
summary, category tabs, filters) and phone notifications (Web Push). Services call `notifications.emit()`; the row is
written by a commit hook in the same transaction, so an event that did not save is never announced, and the job worker
sends the push within a few seconds. Open pages poll `/notifications/feed` every 20 s while visible (and at once when
a push arrives), not SSE, to keep gunicorn's 8 threads free. The owner receives by default; admins and the accountant
opt in under *Settings → Notifications* (per category and event, quiet hours, 15-minute fee bundling). Drivers never
see it. Kept 90 days. See `balseva/services/notifications.py`.

## 3. Run

```bash
.venv/bin/flask run --port 5050        # http://127.0.0.1:5050
```

To try the app with **synthetic** data (invented names), use an empty throwaway database:

```bash
DATABASE_URL=sqlite:///instance/demo.db .venv/bin/flask db upgrade
DATABASE_URL=sqlite:///instance/demo.db .venv/bin/flask seed-demo     # logins demo-admin / demo-driver, password Demo-pass-2026
DATABASE_URL=sqlite:///instance/demo.db .venv/bin/flask run --port 5050
```

Monthly charges are created automatically on the first page load of each month. To create them on a schedule instead (cron), run `flask generate-charges`. It is safe to run repeatedly.

## 4. Import the old app's data

In the old app, use **Data → Export Data**. It produces `bal_seva_transfer_<session>.csv`. Then:

```bash
.venv/bin/flask import-legacy /path/to/bal_seva_transfer_2026-2027.csv --dry-run   # verify only, saves nothing
.venv/bin/flask import-legacy /path/to/bal_seva_transfer_2026-2027.csv
```

The importer recomputes every figure with the **old app's own formulas** and compares the results with the new database:

- row counts per record type and session
- payment totals and discounts per session
- the payment-mode split
- deleted payments
- opening balances
- carry-forward
- each student's paid amount, discount, previous balance remaining and session due

If anything differs, it prints `VERIFICATION FAILED`, saves nothing and exits with code 2. It is idempotent: re-running it, or importing a newer export, adds only the new records. The data file stays outside the repository; `*.csv` is gitignored. Mapping rules and decisions are in [docs/LEGACY_IMPORT.md](docs/LEGACY_IMPORT.md).

Imported users keep their old password hash but **have no role**, so they cannot log in until a superadmin assigns one. They must change their password at the first login.

## 4b. Fuel bill OCR (optional)

Drivers photograph the fuel bill and the odometer. Claude vision reads the values; the driver checks them, and an admin approves them.

- To turn OCR on, set `ANTHROPIC_API_KEY` in `.env`. The key is read from the environment only and is never stored in the database.
- The model comes from `OCR_MODEL` (default `claude-haiku-5-5`).
- With no key, or `OCR_PROVIDER=none`, the same screens work with manual entry and say so.
- Uploaded files are stored under `UPLOAD_DIR/files`, which is never served directly: only permission-checked routes can read them.

## 4c. Fees and accounts setup

- **Fees:** enter the fee list under *Fleet & setup → Stop fees*, on screen or by Excel. A student pays their pickup stop's fee unless they have an override. Imported students keep their old fee as an override; *Students whose fee differs from their stop fee* lists them, and nothing is changed automatically. Distance (km) slabs are off by default; a switch on the Stop fees screen turns them on.
- **Accounts:** enter each account's opening balance per session under *Accounts & reports*. Until you do, balances start at 0 and the screens say so. Balances are always derived from postings.
- **UPI:** whether UPI receipts settle straight into Bank is a switch on the same screen.

## 4d. WhatsApp, push notifications and the assistant (all optional)

- **WhatsApp:** follow [docs/WHATSAPP_SETUP.md](docs/WHATSAPP_SETUP.md). Messages are queued and sent by the worker:
  ```bash
  .venv/bin/flask run-worker          # keep running (also sends push notifications)
  .venv/bin/flask run-worker --once   # or from cron every minute
  ```
- **Push notifications:**
  - Run `.venv/bin/flask vapid-keys` and put the three lines it prints into `.env`. Pushes go out through the same worker.
  - On iPhone, push works only after "Add to Home Screen".
- **Assistant:**
  - Uses `ANTHROPIC_API_KEY`, with the model set by `AI_MODEL` (default `claude-sonnet-5-5`). Requests use server-side refusal fallbacks (`fallbacks: "default"`).
  - It can only read data through fixed tools that check permissions. Any action it suggests must be confirmed by an admin clicking the card.
  - Every question is logged under *Admin → AI audit*.
- **Install as an app:** open the site on an Android phone in Chrome and tap *Install app*; on iPhone, use Share → Add to Home Screen. Entries a driver makes while offline are kept on the phone and sent when the connection returns.

## 5. Backup and restore

```bash
.venv/bin/flask backup                      # -> backups/balseva-backup-YYYYMMDD-HHMMSS.tar.gz (database + uploads)
.venv/bin/flask restore backups/<file>.tar.gz --yes
```

- **SQLite:** the backup is a consistent online copy. **PostgreSQL:** `pg_dump --format=custom` and `pg_restore --clean`; the client tools are in the Docker image.
- Restore always writes a `pre-restore` safety backup of the current state first. It refuses to run without `--yes`, and it refuses an archive made from a different database type.
- Archives are created with mode `0600`. Copy them off the server, for example with a nightly cron job that runs `flask backup` and then syncs `backups/` to object storage. Test a restore on a spare machine now and then.

## 6. Tests

```bash
.venv/bin/pytest            # 120 tests, synthetic fixtures only; OCR, WhatsApp, push and AI clients are mocked (no real API calls)
```

The suite covers:

- **Fees:** slabs and versions, overrides and recurring discounts, pauses, left students, as-of-today dues versus upcoming months.
- **Payments:** partial, advance and credit, carry-forward, receipt numbering under concurrency (12 threads), PDF contents, reversals, idempotency and duplicate warnings.
- **Drivers:** the approval flow, and RBAC isolation checked on every staff URL.
- **Logins:** lockout and IP throttling.
- **Importer:** verification, idempotency and rollback on mismatch.
- **Other:** bulk entry, backup and restore, and Alembic/model parity.

## 7. Deploy

Production runs on the VPS with Docker Compose: the app (gunicorn), the job worker (`flask run-worker`), PostgreSQL 16 and Caddy (automatic HTTPS for the domain and `www.`). Server setup, the `.env`, backups and recovery are in [docs/DEPLOY.md](docs/DEPLOY.md).

To ship a new version, commit (and push) it, then from your Mac:

```bash
scripts/deploy.sh          # git archive of HEAD -> /opt/balseva, rebuild, restart; migrations run on start
```

To run the tests against PostgreSQL 16 (needs Docker): `scripts/test-postgres.sh`.

## Layout

```
balseva/
  models.py            schema (money = Numeric(12,2)); nothing financial is ever deleted
  permissions.py       role -> permission map
  services/fees.py     rates, chargeable months, charge sync, credit, balances, ledger
  services/payments.py receipts (atomic counter), record/allocate, reversal, driver submissions
  services/sessions.py carry-forward to the next session
  services/receipts.py PDF receipt;  reports.py collection statement (PDF/Excel)
  legacy/              old-app formulas (verification only) + importer
  blueprints/          web routes; templates/; static/ (vendored assets)
migrations/            Alembic
tests/                 pytest
```

Extension points for later milestones are described in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): fuel and OCR, expenses, accounts, WhatsApp, the AI assistant and the PWA.
