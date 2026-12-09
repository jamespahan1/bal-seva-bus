#!/bin/sh
# Nightly backup (run by balseva-backup.timer): database + uploads into the `backups` volume, then delete archives
# older than 14 days, except the ones taken before a data reset or restore (Settings > Data reset, label pre-...):
# those are kept 90 days on the server (their Google Drive copies are never deleted).
# On success systemd starts balseva-offsite.service (deploy/offsite.sh), which sends an encrypted copy to Google Drive.
set -eu
cd /opt/balseva
docker compose exec -T app flask backup
docker compose exec -T app find /app/backups -maxdepth 1 -name 'balseva-backup-*.tar.gz' ! -name '*-pre-*' -mtime +13 -print -delete
docker compose exec -T app find /app/backups -maxdepth 1 -name 'balseva-backup-*-pre-*.tar.gz*' -mtime +89 -print -delete
