#!/usr/bin/env bash
# =============================================================================
# ATLAS updater: updates the core CTF engine, the ATLAS plugin and the sambisa theme when an admin asks for it
# in Admin > ATLAS > Updates. Installed by setup-ubuntu.sh as /usr/local/sbin/ctfd-updater and started by
# systemd (ctfd-updater.path) when the admin panel drops a request file.
#
# The CTF container can only write requests into $STATE/in and only read $STATE/out. Everything it writes is
# treated as untrusted: one small JSON file, checked field by field; the version must be a real release tag of
# the core engine and not older than the one installed.
#
# Each run: back up (database, uploads, plugin and theme), run setup-ubuntu.sh with the new version, check the
# site answers. If anything fails: put the previous version, plugin, theme and database back.
#
#   ctfd-updater           handle a waiting request (what systemd runs)
#   ctfd-updater --hello   write the "updater installed" note the admin panel reads
# =============================================================================
set -uo pipefail
UPDATER_VERSION=1
STATE=/var/lib/ctfd-update
IN="$STATE/in"; OUT="$STATE/out"; WORK="$STATE/work"
BACKUPS=/var/backups/ctfd
KEEP_BACKUPS=5
CONF=/etc/ctfd/updater.env          # written by setup-ubuntu.sh: CTFD_DIR, CTFD_PORT, CTFD_BIND, CUSTOM_REPO
CORE_ENV=/etc/ctfd/core.env         # CTFD_REF chosen last (setup-ubuntu.sh reads it)
CORE_REPO="https://github.com/CTFd/CTFd.git"

[ "$(id -u)" -eq 0 ] || { echo "run as root" >&2; exit 1; }
[ -r "$CONF" ] || { echo "$CONF is missing; re-run setup-ubuntu.sh" >&2; exit 1; }
# shellcheck disable=SC1090
. "$CONF"
: "${CTFD_DIR:?}" "${CTFD_PORT:?}" "${CUSTOM_REPO:?}"
install -d -m 700 "$WORK"; install -d -m 755 "$OUT"; install -d -m 700 "$BACKUPS"

core_version() { sed -n 's/^__version__ = "\([0-9.]*\)".*/\1/p' "$CTFD_DIR/CTFd/__init__.py" 2>/dev/null | head -n1; }
atlas_version() { sed -n 's/^__version__ = "\([0-9.]*\)".*/\1/p' "$CTFD_DIR/CTFd/plugins/atlas/__init__.py" 2>/dev/null | head -n1; }

# status.json for the admin panel; written to a temp file and renamed so it is never half written
status() {   # status <state> <message> [extra json fields]
  local tmp; tmp="$(mktemp "$OUT/.status.XXXXXX")"
  STATE_="$1" MSG_="$2" EXTRA_="${3:-}" REQ_="${REQ_ID:-}" BY_="${REQ_BY:-}" TARGET_="${TARGET_LABEL:-}" \
  CORE_="$(core_version)" ATLAS_="$(atlas_version)" python3 - "$tmp" <<'PY'
import json, os, sys, datetime
d = {"state": os.environ["STATE_"], "message": os.environ["MSG_"], "request": os.environ["REQ_"],
     "requested_by": os.environ["BY_"], "target": os.environ["TARGET_"],
     "core": os.environ["CORE_"], "atlas": os.environ["ATLAS_"],
     "updated_at": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")}
if os.environ.get("EXTRA_"):
    d.update(json.loads(os.environ["EXTRA_"]))
json.dump(d, open(sys.argv[1], "w"))
PY
  chmod 644 "$tmp"; mv -f "$tmp" "$OUT/status.json"
}
hello() {
  local tmp; tmp="$(mktemp "$OUT/.agent.XXXXXX")"
  V_="$UPDATER_VERSION" REPO_="$CUSTOM_REPO" CORE_="$(core_version)" ATLAS_="$(atlas_version)" python3 - "$tmp" <<'PY'
import json, os, sys, datetime
json.dump({"updater": int(os.environ["V_"]), "custom_repo": os.environ["REPO_"], "core": os.environ["CORE_"],
           "atlas": os.environ["ATLAS_"], "seen_at": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")},
          open(sys.argv[1], "w"))
PY
  chmod 644 "$tmp"; mv -f "$tmp" "$OUT/agent.json"
}
log() { printf '[%s] %s\n' "$(date -u '+%Y-%m-%d %H:%M:%S UTC')" "$*" | tee -a "$OUT/log.txt"; }
healthy() {
  local code i
  for i in $(seq 1 60); do
    code="$(curl -s -o /dev/null --connect-timeout 3 --max-time 5 -w '%{http_code}' "http://127.0.0.1:${CTFD_PORT}/" || true)"
    case "$code" in 200|302) return 0 ;; esac
    sleep 5
  done
  return 1
}
db_dump() {   # db_dump <file.sql.gz>
  (cd "$CTFD_DIR" && docker compose exec -T db sh -c \
    'D=$(command -v mariadb-dump || command -v mysqldump); exec "$D" -uroot -p"$MARIADB_ROOT_PASSWORD" --single-transaction --routines --databases ctfd --add-drop-database') \
    | gzip > "$1"
  [ "${PIPESTATUS[0]}" -eq 0 ] && [ -s "$1" ]
}
db_restore() {   # db_restore <file.sql.gz>
  gunzip -c "$1" | (cd "$CTFD_DIR" && docker compose exec -T db sh -c \
    'C=$(command -v mariadb || command -v mysql); exec "$C" -uroot -p"$MARIADB_ROOT_PASSWORD"')
}

if [ "${1:-}" = "--hello" ]; then hello; exit 0; fi

exec 9>"$WORK/lock"
flock -n 9 || exit 0                       # one run at a time

# ---------------------------------------------------------------- take the request (untrusted)
REQ="$WORK/request.json"
rm -f "$REQ"
mv -f "$IN/request.json" "$REQ" 2>/dev/null || exit 0
if [ -L "$REQ" ] || [ ! -f "$REQ" ] || [ "$(stat -c %s "$REQ")" -gt 4096 ]; then
  rm -f "$REQ"; status refused "The update request was not a small plain file."; exit 0
fi
PARSED="$(python3 - "$REQ" <<'PY'
import json, re, sys
try:
    d = json.load(open(sys.argv[1]))
    assert isinstance(d, dict)
    target = d.get("target")
    assert target in ("custom", "core")
    version = str(d.get("version") or "")
    if target == "core":
        assert re.fullmatch(r"[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}", version)
    else:
        version = ""
    rid = str(d.get("id") or "")
    assert re.fullmatch(r"[a-f0-9]{8,32}", rid)
    by = re.sub(r"[^A-Za-z0-9 _.@-]", "", str(d.get("by") or ""))[:64]
    print(target, version or "-", rid, by.replace(" ", "_") or "-")
except Exception:
    print("bad")
PY
)"
rm -f "$REQ"
if [ "$PARSED" = "bad" ] || [ -z "$PARSED" ]; then status refused "The update request was not valid."; exit 0; fi
read -r TARGET VERSION REQ_ID REQ_BY <<<"$PARSED"
[ "$VERSION" = "-" ] && VERSION=""
REQ_BY="${REQ_BY//_/ }"; [ "$REQ_BY" = "-" ] && REQ_BY=""
export REQ_ID REQ_BY

PREV_CORE="$(core_version)"; PREV_ATLAS="$(atlas_version)"
PREV_REF="$(git -C "$CTFD_DIR" rev-parse HEAD)"
if [ "$TARGET" = "core" ]; then
  TARGET_LABEL="core CTF engine $PREV_CORE -> $VERSION, ATLAS and theme"
else
  TARGET_LABEL="ATLAS and theme (core CTF engine stays $PREV_CORE)"
fi
export TARGET_LABEL
: > "$OUT/log.txt"
log "Update requested by ${REQ_BY:-an admin}: $TARGET_LABEL"
status running "Checking the request"

# ---------------------------------------------------------------- check the version
if [ "$TARGET" = "core" ]; then
  if ! git -C "$CTFD_DIR" fetch -q --tags origin 2>>"$OUT/log.txt"; then
    log "Could not reach the core engine's repository."; status failed "Could not download the core engine (no internet?). Nothing was changed."; exit 1
  fi
  if ! git -C "$CTFD_DIR" rev-parse -q --verify "refs/tags/${VERSION}^{commit}" >/dev/null; then
    log "Version $VERSION is not a release of the core engine."; status refused "Version $VERSION is not a release of the core engine. Nothing was changed."; exit 0
  fi
  if [ "$(printf '%s\n%s\n' "$PREV_CORE" "$VERSION" | sort -V | head -n1)" != "$PREV_CORE" ]; then
    log "Refusing to go back from $PREV_CORE to $VERSION (database changes cannot be undone that way)."
    status refused "Going back to an older core engine is not supported. Nothing was changed."; exit 0
  fi
  NEW_REF="$VERSION"
else
  NEW_REF="$PREV_CORE"                     # the same release, by its tag (setup-ubuntu.sh saves what it is given)
  if ! git -C "$CTFD_DIR" rev-parse -q --verify "refs/tags/${NEW_REF}^{commit}" >/dev/null; then NEW_REF="$PREV_REF"; fi
fi

# ---------------------------------------------------------------- back up
TS="$(date -u +%Y%m%d-%H%M%S)"; BK="$BACKUPS/$TS"; install -d -m 700 "$BK"
status running "Backing up the database, uploads, plugin and theme"
log "Backing up to $BK"
if ! db_dump "$BK/database.sql.gz" 2>>"$OUT/log.txt"; then
  log "The database backup failed."; rm -rf "$BK"; status failed "The database backup failed, so nothing was changed. See the log."; exit 1
fi
tar -C "$CTFD_DIR" -czf "$BK/uploads.tar.gz" .data/CTFd/uploads 2>>"$OUT/log.txt" || true
tar -C "$CTFD_DIR" -czf "$BK/custom.tar.gz" CTFd/plugins/atlas CTFd/themes/sambisa 2>>"$OUT/log.txt"
printf 'PREV_REF=%s\nPREV_CORE=%s\nPREV_ATLAS=%s\n' "$PREV_REF" "$PREV_CORE" "$PREV_ATLAS" > "$BK/versions.env"
log "Backup done: $(du -sh "$BK" | cut -f1)"
ls -1dt "$BACKUPS"/*/ 2>/dev/null | tail -n +$((KEEP_BACKUPS + 1)) | xargs -r rm -rf --   # keep the newest few

# ---------------------------------------------------------------- update
status running "Downloading the newest ATLAS and theme"
rm -rf "$WORK/repo"
if ! git clone -q --depth 1 "$CUSTOM_REPO" "$WORK/repo" 2>>"$OUT/log.txt"; then
  log "Could not download $CUSTOM_REPO."; status failed "Could not download ATLAS and the theme. Nothing was changed."; exit 1
fi
SETUP="$WORK/repo/ctfd-customizations/setup-ubuntu.sh"
[ -f "$SETUP" ] || { log "setup-ubuntu.sh not found in the download."; status failed "The download has no setup-ubuntu.sh. Nothing was changed."; exit 1; }
status running "Installing (the site restarts; this takes a few minutes)"
log "Running setup-ubuntu.sh with core version ${NEW_REF}"
ok=0
if CTFD_REF="$NEW_REF" CTFD_DIR="$CTFD_DIR" CTFD_PORT="$CTFD_PORT" CTFD_BIND="${CTFD_BIND:-}" CUSTOM_REPO="$CUSTOM_REPO" \
   CLOUDFLARE_TUNNEL_TOKEN="" ATLAS_UPDATER_RUN=1 bash "$SETUP" </dev/null >>"$OUT/log.txt" 2>&1; then
  healthy && ok=1
fi
if [ "$ok" = 1 ]; then
  log "Done: core CTF engine $(core_version), ATLAS $(atlas_version)."
  status done "Updated: core CTF engine $PREV_CORE -> $(core_version), ATLAS $PREV_ATLAS -> $(atlas_version)." \
    "{\"backup\": \"$TS\", \"from_core\": \"$PREV_CORE\", \"from_atlas\": \"$PREV_ATLAS\"}"
  hello; exit 0
fi

# ---------------------------------------------------------------- roll back
log "The update failed or the site did not come back. Rolling back to core $PREV_CORE and ATLAS $PREV_ATLAS."
status running "The update failed. Putting the previous version back"
git -C "$CTFD_DIR" -c advice.detachedHead=false checkout -q -f "$PREV_REF" 2>>"$OUT/log.txt"
rm -rf "$CTFD_DIR/CTFd/plugins/atlas" "$CTFD_DIR/CTFd/themes/sambisa"
tar -C "$CTFD_DIR" -xzf "$BK/custom.tar.gz" 2>>"$OUT/log.txt"
printf 'CTFD_REF=%s\n' "$PREV_CORE" > "$CORE_ENV"
(cd "$CTFD_DIR" && docker compose stop ctfd >>"$OUT/log.txt" 2>&1; docker compose up -d db >>"$OUT/log.txt" 2>&1 && sleep 10)
if db_restore "$BK/database.sql.gz" 2>>"$OUT/log.txt"; then log "Database restored from the backup."; else log "Restoring the database FAILED."; fi
(cd "$CTFD_DIR" && docker compose up -d --build --remove-orphans >>"$OUT/log.txt" 2>&1)
if healthy; then
  log "Rolled back. The site runs core $(core_version), ATLAS $(atlas_version) again."
  status rolled_back "The update failed, so the previous version was put back (core $PREV_CORE, ATLAS $PREV_ATLAS). See the log." \
    "{\"backup\": \"$TS\"}"
else
  log "The rollback did not bring the site back. Backup: $BK. Run: sudo bash setup-ubuntu.sh"
  status rollback_failed "The update and the rollback failed. On the server run: sudo bash setup-ubuntu.sh. Backup: $BK" \
    "{\"backup\": \"$TS\"}"
fi
hello
exit 1
