#!/bin/bash
# Off-site copy (balseva-offsite.service, started after each successful nightly backup): encrypt the newest
# nightly archive with age and upload it to Google Drive (folder BalSeva-Backups), then thin out old copies:
# keep the last 30 nightly copies plus the newest copy of each of the last 12 months (`flask offsite-expired`).
# Every run is reported to the app (`flask offsite-record`, shown on Settings > Backups) and logged to the journal:
#   journalctl -u balseva-offsite -n 50
# Secrets live only in /root/.config/balseva-backup (mode 700): age-key.txt (the private key, used to check the
# encrypted file opens), age-recipient.txt (public key) and rclone.conf (the Google Drive token).
set -euo pipefail
cd /opt/balseva
CONF=/root/.config/balseva-backup
REMOTE="gdrive:BalSeva-Backups"
WORK=/var/lib/balseva-offsite
# Gentle on a 1 vCPU / 2 GB server: one transfer at 2 MB/s, small chunks, patient retries.
RCLONE=(rclone --config "$CONF/rclone.conf" --bwlimit 2M --transfers 1 --checkers 2 --drive-chunk-size 8M
        --retries 5 --retries-sleep 30s --low-level-retries 10 --timeout 5m --contimeout 30s
        --drive-use-trash=false --log-level NOTICE)
FILE=""

record() { docker compose exec -T app flask offsite-record "$@" >/dev/null || echo "warning: could not record the result in the app"; }
fail() {
  echo "FAILED: $1"
  record --failed --detail "$1" ${FILE:+--file "$FILE"}
  exit 1
}
trap 'fail "unexpected error on line $LINENO"' ERR

[ -s "$CONF/rclone.conf" ] && [ -s "$CONF/age-recipient.txt" ] || fail "off-site copy is not configured (missing $CONF)"
install -d -m 700 "$WORK"
rm -f "$WORK"/*.part "$WORK"/*.age

SRC=$(docker compose exec -T app sh -c 'ls -1t /app/backups/balseva-backup-????????-??????.tar.gz 2>/dev/null | head -1' | tr -d '\r')
[ -n "$SRC" ] || fail "no nightly backup archive found"
NAME=$(basename "$SRC")
FILE="$NAME.age"
echo "Encrypting $NAME"
docker compose exec -T app cat "$SRC" | age -R "$CONF/age-recipient.txt" -o "$WORK/$FILE.part"
# Check the encrypted file opens with the key and matches the archive byte for byte before it leaves the server.
want=$(docker compose exec -T app sha256sum "$SRC" | cut -d' ' -f1)
got=$(age -d -i "$CONF/age-key.txt" "$WORK/$FILE.part" | sha256sum | cut -d' ' -f1)
[ "$want" = "$got" ] || fail "encrypted copy did not match the archive"
mv "$WORK/$FILE.part" "$WORK/$FILE"

echo "Uploading $FILE ($(stat -c %s "$WORK/$FILE") bytes) to $REMOTE"
"${RCLONE[@]}" copyto "$WORK/$FILE" "$REMOTE/$FILE" || fail "upload to Google Drive failed"
rm -f "$WORK/$FILE"

# Retention: ask the app which copies to delete (never touches files that are not ours).
LIST=$("${RCLONE[@]}" lsf --files-only "$REMOTE") || fail "could not list the Google Drive folder"
grep -qxF "$FILE" <<<"$LIST" || fail "uploaded file is missing from the Google Drive folder"
EXPIRED=$(docker compose exec -T app flask offsite-expired <<<"$LIST" | tr -d '\r')
n=0
while IFS= read -r old; do
  [ -n "$old" ] || continue
  "${RCLONE[@]}" deletefile "$REMOTE/$old" && n=$((n + 1)) || echo "warning: could not delete old copy $old"
done <<<"$EXPIRED"
total=$(grep -c . <<<"$LIST" || true)
echo "OK: uploaded $FILE; deleted $n old copies; $((total - n)) copies on Google Drive"
trap - ERR
record --ok --file "$FILE"
