#!/bin/sh
# Ship the committed code (HEAD) to the server and restart the stack. Run from your Mac:
#   scripts/deploy.sh                 # default host root@129.121.190.42
#   scripts/deploy.sh root@other-host
# No GitHub credentials touch the server: the code goes over SSH as a `git archive` of HEAD.
# The server's /opt/balseva/.env and the Docker volumes (database, uploads, backups) are never touched.
set -eu
HOST="${1:-root@129.121.190.42}"
cd "$(dirname "$0")/.."
if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
  echo "Uncommitted changes: commit (and push) first so the server matches a commit." >&2
  exit 1
fi
REV="$(git rev-parse HEAD)"
echo "Deploying $(git log -1 --format='%h %s') to $HOST"
git archive --format=tar HEAD | ssh "$HOST" "set -e
  rm -rf /opt/balseva/.incoming && mkdir -p /opt/balseva/.incoming
  tar -x -C /opt/balseva/.incoming
  rsync -a --delete --exclude /.env --exclude /.incoming /opt/balseva/.incoming/ /opt/balseva/
  rm -rf /opt/balseva/.incoming
  echo $REV > /opt/balseva/REVISION
  install -m 0644 /opt/balseva/deploy/balseva-backup.service /opt/balseva/deploy/balseva-backup.timer \
    /opt/balseva/deploy/balseva-offsite.service /opt/balseva/deploy/balseva-offsite-request.service \
    /opt/balseva/deploy/balseva-offsite-request.path /etc/systemd/system/
  systemctl daemon-reload && systemctl enable --now balseva-backup.timer balseva-offsite-request.path >/dev/null
  cd /opt/balseva && docker compose up -d --build --remove-orphans
  docker image prune -f >/dev/null
  docker compose ps"
