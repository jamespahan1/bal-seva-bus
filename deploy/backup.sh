#!/bin/sh
# Nightly backup (run by balseva-backup.timer): database + uploads into the `backups` volume,
# then delete archives older than 14 days. Copy them off the server separately.
set -eu
cd /opt/balseva
docker compose exec -T app flask backup
docker compose exec -T app find /app/backups -maxdepth 1 -name 'balseva-backup-*.tar.gz' -mtime +13 -print -delete
