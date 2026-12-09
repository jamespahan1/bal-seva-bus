#!/bin/bash
# Started by balseva-offsite-request.path when the app asks for an off-site copy now (Settings > Data reset writes
# the name of the backup it took before deleting or restoring into BACKUP_DIR/offsite-request).
set -euo pipefail
REQ=/var/lib/docker/volumes/balseva_backups/_data/offsite-request
[ -f "$REQ" ] || exit 0
NAME=$(head -n 1 "$REQ" | tr -cd 'A-Za-z0-9._-')
rm -f "$REQ"
[ -n "$NAME" ] || exit 0
exec /bin/bash /opt/balseva/deploy/offsite.sh "$NAME"
