# Deployment

The app runs on one VPS (Bluehost Standard: 1 vCPU, 2 GB RAM, Ubuntu 26.04) at **balsevatransport.online**.

## What runs

`/opt/balseva` holds the code (a `git archive` of a commit; `REVISION` names it) and the `.env`.
`docker compose` (from that folder) runs:

| Service | What | Memory limit |
|---|---|---|
| `db` | PostgreSQL 16, tuned for a small server | 512 MB |
| `app` | gunicorn, 2 processes x 4 threads. Runs `flask db upgrade` and `flask seed-defaults` on start | 640 MB |
| `worker` | `flask run-worker`: sends queued WhatsApp messages and push notifications | 256 MB |
| `caddy` | HTTPS for the domain; `www.` redirects to the bare domain | 128 MB |

All four have `restart: unless-stopped` and Docker starts at boot, so the stack comes back after a reboot.
Container logs use Docker's `local` driver, capped at 3 x 10 MB per container (`/etc/docker/daemon.json`).
Data lives in Docker volumes: `balseva_pgdata`, `balseva_uploads`, `balseva_backups`, `balseva_caddy_data` (certificates).

## Server hardening (done once)

- Firewall (ufw): only 22, 80 and 443 (tcp, plus udp 443 for HTTP/3) are open.
- SSH: keys only, password login off (`/etc/ssh/sshd_config.d/00-balseva-hardening.conf`); root may log in with a key.
- fail2ban bans an IP for 1 hour after 5 failed SSH logins.
- Ubuntu security updates install automatically (unattended-upgrades).
- 2 GB swapfile (`/swapfile`), `vm.swappiness=10`.
- Docker Engine and the compose plugin from Docker's own apt repository.

## The `.env`

`/opt/balseva/.env` exists only on the server (mode 600) and is never committed. It holds `SECRET_KEY`,
`POSTGRES_PASSWORD`, `DOMAIN`, the VAPID keys and `VAPID_SUBJECT`. To turn on optional features, edit it and
run `cd /opt/balseva && docker compose up -d` (this recreates the app and worker with the new values):

- `ANTHROPIC_API_KEY`: fuel bill OCR and the assistant.
- `WHATSAPP_*`: see [WHATSAPP_SETUP.md](WHATSAPP_SETUP.md). The webhook URL is `https://balsevatransport.online/webhooks/whatsapp`.
- `VAPID_SUBJECT=mailto:<owner email>`: contact address sent with push notifications.

Never change `SECRET_KEY` (it logs everyone out) or `POSTGRES_PASSWORD` (the database keeps the old one).

## Updating the app

From the Mac, with the change committed and pushed:

```bash
scripts/deploy.sh
```

It refuses to run with uncommitted changes, copies HEAD to the server over SSH (no GitHub credentials on the
server), rebuilds the image and restarts the app and worker. Migrations run on start. The database, uploads,
backups and `.env` are not touched.

## Backups

Every night, on the server:

1. **02:30 India time** (21:00 UTC, plus up to 10 minutes): `balseva-backup.timer` runs `deploy/backup.sh`:
   `flask backup` (database + uploads into the `backups` volume), then deletes archives older than 14 days.
2. **Straight after**, if that worked, systemd starts `balseva-offsite.service` (`deploy/offsite.sh`): it
   encrypts the new archive with [age](https://age-encryption.org), checks the encrypted file opens and matches,
   uploads it to the owner's Google Drive in the folder **BalSeva-Backups** as
   `balseva-backup-YYYYMMDD-HHMMSS.tar.gz.age`, and deletes old copies there: it keeps the last 30 nightly copies
   plus the newest copy of each of the last 12 months. It uploads at most 2 MB/s, one file at a time, with retries.
3. Each off-site run is recorded in the app: **Settings > Backups** shows "Last off-site backup: <time>, OK /
   Failed", and the dashboard shows a warning if no copy has reached Drive for more than 36 hours.

```bash
systemctl list-timers balseva-backup.timer           # next run
systemctl start balseva-backup.service               # back up now (the Drive copy follows by itself)
systemctl start balseva-offsite.service              # only re-send the newest backup to Drive
journalctl -u balseva-backup -u balseva-offsite -n 50   # what the last runs did
docker compose exec app ls -l /app/backups           # list archives on the server
docker compose cp app:/app/backups/<file> .          # copy one out of the container
```

Restore on the server from a local archive (writes a safety backup of the current state first):

```bash
docker compose exec app flask restore /app/backups/<file>.tar.gz --yes
```

### Data reset (Settings > Data reset, superadmin only)

The owner can clear transactions, students or drivers, or reset everything, and undo any of them. Each action needs
the owner's password and a typed English phrase (`DELETE TRANSACTIONS`, `DELETE STUDENTS`, `DELETE DRIVERS`,
`RESET EVERYTHING`, `RESTORE BACKUP`), at most 5 tries per 15 minutes, and:

1. writes a full backup first (`balseva-backup-<time>-pre-<action>.tar.gz`, same format as `flask backup`, with a
   `.json` note beside it: who, when, what, row counts). If it cannot be written, nothing is deleted;
2. writes the archive name to `/app/backups/offsite-request`; on the host `balseva-offsite-request.path` sees it and
   runs `deploy/offsite-request.sh`, which sends that archive to Google Drive with `deploy/offsite.sh <name>`;
3. deletes in one database transaction together with its audit-log entry.

Undo is on the same page: **Restore** puts back the database and uploads from one of those backups (taking a
`pre-restore` backup first, so a restore can itself be undone). `pg_restore` runs as one transaction, so a failed
restore leaves the database as it was. These archives are kept 90 days on the server (`deploy/backup.sh`) and are never
deleted from Drive by the retention rule. **Clear drivers** is refused while any fuel entry, odometer reading,
expense or collection still names a driver (clear transactions first), so no money record is lost or orphaned.

### Off-site setup (done once, December 2026)

- `rclone` and `age` from Ubuntu's packages.
- `/root/.config/balseva-backup/` (mode 700, root only, never in git) holds `age-key.txt` (the private key),
  `age-recipient.txt` (its public half, used to encrypt) and `rclone.conf` (remote `gdrive`, scope `drive.file`:
  rclone sees only the files it created, not the rest of the Drive). All mode 600.
- The owner has a copy of the key, with these instructions, in `balseva-backup-key.txt`. Without that key the
  Drive copies cannot be opened by anyone, so keep a second copy (password manager or a printout).
- If Google ever stops accepting the sign-in (the run fails with `invalid_grant`, for example after the Google
  password changes), sign in again on a Mac: `rclone authorize "drive" "$(printf '{"scope":"drive.file"}' | base64 | tr '+/' '-_' | tr -d '=')"`,
  then replace the `token = ...` line in the server's `rclone.conf` with the new one.

### Restoring from Google Drive

Use this when the server is lost or broken. You need the key file (`balseva-backup-key.txt`) and a Mac.

1. **Install the tool once.** Open Terminal and type `brew install age` (if `brew` is missing, install Homebrew
   from https://brew.sh first).
2. **Download the backup.** Open https://drive.google.com, open the folder **BalSeva-Backups**, right-click the
   newest file (the name holds the date: `balseva-backup-20261208-...`) and choose Download. It lands in Downloads.
3. **Unlock it.** In Terminal (put the real file name in place of `balseva-backup-XXXX`):

   ```bash
   cd ~/Downloads
   age -d -i ~/Desktop/balseva-backup-key.txt -o backup.tar.gz balseva-backup-XXXX.tar.gz.age
   ```

   No message means it worked: `backup.tar.gz` is a normal app backup (database + uploaded photos). "no identity
   matched" means the wrong key file.
4. **Put it back into the app.** On a working server (the old one, or a new one set up with this document and
   `scripts/deploy.sh`):

   ```bash
   scp ~/Downloads/backup.tar.gz root@<server>:/tmp/
   ssh root@<server>
   cd /opt/balseva
   docker compose cp /tmp/backup.tar.gz app:/app/backups/restore.tar.gz
   docker compose exec app flask restore /app/backups/restore.tar.gz --yes
   rm /tmp/backup.tar.gz
   ```

   It takes a safety backup of whatever is there first, then replaces the database and uploads. Sign in and check
   the students and the last payments.
5. Delete `backup.tar.gz` and the downloaded file from Downloads when done: unlike the Drive copy, they are not
   locked.

## HTTPS

Caddy asks Let's Encrypt for certificates for `balsevatransport.online` and `www.balsevatransport.online`. Until
both DNS A records point at this server it keeps retrying with growing pauses (the logs show the errors; that is
expected). Once DNS resolves it gets the certificates by itself, no restart needed. To hurry it along:
`docker compose restart caddy`. Check with `docker compose logs caddy --tail 50`.

## Useful commands

```bash
cd /opt/balseva
docker compose ps                       # status and health
docker compose logs -f app worker       # logs
docker compose exec app flask create-admin --username someone --name "Name" --must-change-password
docker compose exec db psql -U balseva balseva
```
