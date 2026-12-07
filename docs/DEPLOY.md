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

`balseva-backup.timer` runs `deploy/backup.sh` every night at 02:30 India time: `flask backup` (database +
uploads into the `backups` volume) and then deletes archives older than 14 days.

```bash
systemctl list-timers balseva-backup.timer           # next run
systemctl start balseva-backup.service               # back up now
docker compose exec app ls -l /app/backups           # list archives
docker compose cp app:/app/backups/<file> .          # copy one out of the container
```

Off-site copies are not set up yet. Until they are, a server loss loses the data: copy an archive off now and then.

Restore (writes a safety backup of the current state first):

```bash
docker compose exec app flask restore /app/backups/<file>.tar.gz --yes
```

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
