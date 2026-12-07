#!/bin/sh
# Translation workflow (Flask-Babel / gettext). Run from anywhere:
#   scripts/i18n.sh extract   # scan code + templates -> balseva/translations/messages.pot
#   scripts/i18n.sh update    # extract, then merge new strings into hi/bn messages.po (marks changed ones fuzzy)
#   scripts/i18n.sh compile   # .po -> .mo (the app reads the .mo files; they are committed)
#   scripts/i18n.sh csv       # regenerate docs/translations-review.csv from the .po files
#   scripts/i18n.sh all       # update + compile + csv
# Translations are edited in balseva/translations/{hi,bn}/LC_MESSAGES/messages.po; tests/test_i18n.py fails if a
# string is missing or fuzzy.
set -eu
cd "$(dirname "$0")/.."
PY="${PYTHON:-.venv/bin/python}"
[ -x "$PY" ] || PY=python3
POT=balseva/translations/messages.pot
extract() {
  "$PY" -m babel.messages.frontend extract -F babel.cfg -k _l -k N_ -k ngettext:1,2 --add-location=file --sort-output \
    --omit-header -o "$POT" . >/dev/null 2>&1
}
update() {
  extract
  for l in hi bn; do
    if [ -f "balseva/translations/$l/LC_MESSAGES/messages.po" ]; then
      "$PY" -m babel.messages.frontend update -i "$POT" -d balseva/translations -l "$l" --no-wrap >/dev/null
    else
      "$PY" -m babel.messages.frontend init -i "$POT" -d balseva/translations -l "$l" --no-wrap >/dev/null
    fi
  done
}
compile() { "$PY" -m babel.messages.frontend compile -d balseva/translations --statistics; }
csv() { "$PY" scripts/translations_csv.py; }
case "${1:-all}" in
  extract) extract ;;
  update) update ;;
  compile) compile ;;
  csv) csv ;;
  all) update; compile; csv ;;
  *) echo "usage: $0 extract|update|compile|csv|all" >&2; exit 2 ;;
esac
