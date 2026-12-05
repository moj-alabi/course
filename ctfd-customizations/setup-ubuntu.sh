#!/usr/bin/env bash
# =============================================================================
# One-time setup of CTFd + sambisa theme + ATLAS plugin (Automated Training Lab Allocation System)
# on a fresh Ubuntu 22.04 / 24.04 server or container.
#
#   curl -fsSL https://raw.githubusercontent.com/moj-alabi/course/main/ctfd-customizations/setup-ubuntu.sh -o setup-ubuntu.sh
#   sudo bash setup-ubuntu.sh
#
# Re-run the same command later to update CTFd, the theme and the plugin.
# Data (.data/) and secrets (.env) are kept.
#
# Optional settings (environment variables):
#   CLOUDFLARE_TUNNEL_TOKEN  run a Cloudflare tunnel from this server (you are asked if unset)
#   (secrets live in /etc/ctfd/secrets.env, root only; put the hypervisor CA in /etc/ctfd/ca/)
#   CTFD_BIND                address nginx listens on (default: 127.0.0.1 with a tunnel here,
#                            0.0.0.0 without one, so a tunnel/proxy elsewhere can reach it)
#   CTFD_PORT                port nginx listens on (default 80)
#   CTFD_DIR                 install folder (default /opt/ctfd)
#   CTFD_WORKERS             CTFd (gunicorn) worker processes. Default: one per CPU core, 2 to 4,
#                            fewer if RAM is short. A value you set is saved and reused on re-runs.
#   CTFD_REF                 core engine version (git tag, e.g. 3.8.9). Default: the one chosen last
#                            (saved in /etc/ctfd/core.env, also by Admin > ATLAS > Updates), or the tested
#                            version below if that is newer
#   CUSTOM_REPO              repo holding ctfd-customizations/ (default github.com/moj-alabi/course)
# =============================================================================
set -euo pipefail

CTFD_DIR="${CTFD_DIR:-/opt/ctfd}"
CTFD_REPO="https://github.com/CTFd/CTFd.git"
CTFD_TESTED="3.8.9"                                  # core engine version these customizations were tested on
CORE_ENV="/etc/ctfd/core.env"                        # the version chosen last (kept on re-runs)
UPDATE_STATE="/var/lib/ctfd-update"                  # Admin > ATLAS > Updates: requests in, status out
CUSTOM_REPO="${CUSTOM_REPO:-https://github.com/moj-alabi/course.git}"
CUSTOM_SUBDIR="ctfd-customizations"
CTFD_PORT="${CTFD_PORT:-80}"
CONF_DIR="/etc/ctfd"
SECRETS_FILE="$CONF_DIR/secrets.env"   # root only; never inside the CTFd folder
CA_DIR="$CONF_DIR/ca"                  # the only folder CTFd can see; put hypervisor-ca.pem here

say()  { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33m[!] %s\033[0m\n' "$*"; }
die()  { printf '\033[1;31m[x] %s\033[0m\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "Run as root: sudo bash $0"
. /etc/os-release
[ "${ID:-}" = "ubuntu" ] || die "This script is for Ubuntu (found: ${PRETTY_NAME:-unknown})."
case "${VERSION_ID:-}" in 22.04|24.04) ;; *) warn "Tested on Ubuntu 22.04 and 24.04; you have ${VERSION_ID:-unknown}. Continuing." ;; esac

# ---------------------------------------------------------------- core engine version
is_ver() { [[ "$1" =~ ^[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}$ ]]; }
if [ -n "${CTFD_REF:-}" ]; then
  CTFD_REF_WHY="set by you"
else
  SAVED_REF="$(sed -n 's/^CTFD_REF=//p' "$CORE_ENV" 2>/dev/null | head -n1)"
  if is_ver "${SAVED_REF:-}" && [ "$(printf '%s\n%s\n' "$CTFD_TESTED" "$SAVED_REF" | sort -V | tail -n1)" = "$SAVED_REF" ]; then
    CTFD_REF="$SAVED_REF"; CTFD_REF_WHY="chosen last (saved in $CORE_ENV)"
  else
    CTFD_REF="$CTFD_TESTED"; CTFD_REF_WHY="tested with these customizations"
  fi
fi
# ---------------------------------------------------------------- tunnel token
if [ -z "${CLOUDFLARE_TUNNEL_TOKEN+x}" ] && [ -r /dev/tty ] && ! systemctl is-active --quiet cloudflared 2>/dev/null; then
  printf 'Cloudflare tunnel token for this server (Enter to skip): ' > /dev/tty
  read -rs CLOUDFLARE_TUNNEL_TOKEN < /dev/tty || true
  echo > /dev/tty
fi
CLOUDFLARE_TUNNEL_TOKEN="${CLOUDFLARE_TUNNEL_TOKEN:-}"
if [ -z "${CTFD_BIND:-}" ]; then
  if [ -n "$CLOUDFLARE_TUNNEL_TOKEN" ] || systemctl is-active --quiet cloudflared 2>/dev/null; then CTFD_BIND=127.0.0.1; else CTFD_BIND=0.0.0.0; fi
fi

# ---------------------------------------------------------------- packages
say "Installing base packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq ca-certificates curl git gnupg openssl python3 >/dev/null

say "Installing Docker Engine (official Docker repository)"
if ! command -v docker >/dev/null 2>&1 || ! docker compose version >/dev/null 2>&1; then
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu ${VERSION_CODENAME} stable" \
    > /etc/apt/sources.list.d/docker.list
  apt-get update -qq
  apt-get install -y -qq docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin >/dev/null
fi
systemctl enable --now docker >/dev/null 2>&1 || true

say "Checking that Docker can run containers here"
if ! docker run --rm hello-world >/dev/null 2>&1; then
  if [ "$(systemd-detect-virt -c 2>/dev/null || true)" = "lxc" ]; then
    die "Docker cannot start containers inside this container.
    On the host that runs it, turn on the container features 'nesting' and 'keyctl',
    reboot the container and re-run this script (exact commands: your private setup notes)."
  fi
  die "Docker cannot start containers. Check: systemctl status docker"
fi
COMPOSE_VER="$(docker compose version --short 2>/dev/null || echo 0)"
if [ "$(printf '%s\n%s\n' 2.24.4 "$COMPOSE_VER" | sort -V | head -n1)" != "2.24.4" ]; then
  die "docker compose $COMPOSE_VER is too old (need 2.24.4+). Run: apt-get install --only-upgrade docker-compose-plugin"
fi

# ---------------------------------------------------------------- CTFd
say "Getting the core CTF engine ($CTFD_REF, $CTFD_REF_WHY) into $CTFD_DIR"
if [ -d "$CTFD_DIR/.git" ]; then
  git -C "$CTFD_DIR" fetch -q --tags origin
else
  git clone -q "$CTFD_REPO" "$CTFD_DIR"
fi
git -C "$CTFD_DIR" -c advice.detachedHead=false checkout -q "$CTFD_REF"

say "Installing the sambisa theme and the ATLAS plugin"
SRC="$(mktemp -d)"; trap 'rm -rf "$SRC"' EXIT
git clone -q --depth 1 "$CUSTOM_REPO" "$SRC/repo"
[ -x "$SRC/repo/$CUSTOM_SUBDIR/install.sh" ] || die "$CUSTOM_SUBDIR/install.sh not found in $CUSTOM_REPO (has it been pushed?)"
bash "$SRC/repo/$CUSTOM_SUBDIR/install.sh" "$CTFD_DIR"
# ---------------------------------------------------------------- updater (Admin > ATLAS > Updates)
# A root service that runs this script again when an admin asks for an update. The CTF container can only
# drop a request into $UPDATE_STATE/in (it runs as uid 1001) and only read $UPDATE_STATE/out.
say "Installing the updater (Admin > ATLAS > Updates)"
install -d -m 755 "$UPDATE_STATE"; install -d -m 700 "$UPDATE_STATE/work"; install -d -m 755 "$UPDATE_STATE/out"
install -d -m 770 -o 1001 -g 1001 "$UPDATE_STATE/in"
UPD_TMP="$(mktemp /usr/local/sbin/.ctfd-updater.XXXXXX)"
cp "$SRC/repo/$CUSTOM_SUBDIR/updater/ctfd-updater.sh" "$UPD_TMP"; chmod 755 "$UPD_TMP"
mv -f "$UPD_TMP" /usr/local/sbin/ctfd-updater        # a new file, so a running update keeps its own copy
install -d -m 755 "$CONF_DIR"
umask 077
printf 'CTFD_DIR=%q\nCTFD_PORT=%q\nCTFD_BIND=%q\nCUSTOM_REPO=%q\n' "$CTFD_DIR" "$CTFD_PORT" "$CTFD_BIND" "$CUSTOM_REPO" > "$CONF_DIR/updater.env"
umask 022
cat > /etc/systemd/system/ctfd-updater.path <<UNIT
[Unit]
Description=Watch for update requests from Admin > ATLAS > Updates

[Path]
PathExists=$UPDATE_STATE/in/request.json
Unit=ctfd-updater.service

[Install]
WantedBy=multi-user.target
UNIT
cat > /etc/systemd/system/ctfd-updater.service <<UNIT
[Unit]
Description=Update the core CTF engine, ATLAS and the theme (asked for in Admin > ATLAS > Updates)
After=docker.service network-online.target

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/ctfd-updater
TimeoutStartSec=3600
UNIT
systemctl daemon-reload
systemctl enable --now ctfd-updater.path >/dev/null 2>&1 || warn "Could not start ctfd-updater.path (updates from the admin panel will not run)."

# ---------------------------------------------------------------- secrets
# Not in $CTFD_DIR/.env: Flask loads any .env in the CTFd folder at startup.
say "Writing secrets (kept on re-runs)"
install -d -m 755 "$CONF_DIR"; install -d -m 755 "$CA_DIR"
touch "$SECRETS_FILE"; chmod 600 "$SECRETS_FILE"; chown root:root "$SECRETS_FILE"
OLD_ENV="$CTFD_DIR/.env"   # used by an earlier version of this script
if [ -f "$OLD_ENV" ]; then
  for k in CTFD_SECRET_KEY DB_PASSWORD DB_ROOT_PASSWORD; do
    v="$(grep -m1 "^$k=" "$OLD_ENV" | cut -d= -f2- || true)"
    if [ -n "$v" ] && ! grep -q "^$k=" "$SECRETS_FILE"; then echo "$k=$v" >> "$SECRETS_FILE"; fi
  done
  rm -f "$OLD_ENV"
  echo "Moved the existing secrets from $OLD_ENV to $SECRETS_FILE."
fi
add_secret() { grep -q "^$1=" "$SECRETS_FILE" || echo "$1=$(openssl rand -hex 32)" >> "$SECRETS_FILE"; }
add_secret CTFD_SECRET_KEY
add_secret DB_PASSWORD
add_secret DB_ROOT_PASSWORD
get_secret() { grep -m1 "^$1=" "$SECRETS_FILE" | cut -d= -f2-; }

# ---------------------------------------------------------------- workers
# Each gevent worker serves many users at once; more workers use more CPU cores.
# About 250 MB RAM per worker, plus about 1 GB for MariaDB, Redis and nginx.
MEM_MB="$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo)"
if [ -n "${CTFD_WORKERS:-}" ]; then
  [[ "$CTFD_WORKERS" =~ ^[0-9]+$ ]] && [ "$CTFD_WORKERS" -ge 1 ] && [ "$CTFD_WORKERS" -le 32 ] \
    || die "CTFD_WORKERS must be a number from 1 to 32 (got '$CTFD_WORKERS')."
  sed -i '/^CTFD_WORKERS=/d' "$SECRETS_FILE"; echo "CTFD_WORKERS=$CTFD_WORKERS" >> "$SECRETS_FILE"
  WORKERS_WHY="set by you (saved in $SECRETS_FILE)"
elif [ -n "$(get_secret CTFD_WORKERS)" ]; then
  CTFD_WORKERS="$(get_secret CTFD_WORKERS)"; WORKERS_WHY="saved in $SECRETS_FILE"
else
  CPUS="$(nproc 2>/dev/null || echo 1)"
  CTFD_WORKERS=$CPUS
  [ "$CTFD_WORKERS" -lt 2 ] && CTFD_WORKERS=2
  [ "$CTFD_WORKERS" -gt 4 ] && CTFD_WORKERS=4
  BY_MEM=$(( (${MEM_MB:-0} - 1000) / 250 ))
  [ "$BY_MEM" -lt "$CTFD_WORKERS" ] && CTFD_WORKERS=$BY_MEM
  [ "$CTFD_WORKERS" -lt 1 ] && CTFD_WORKERS=1
  WORKERS_WHY="automatic: ${CPUS} CPU cores, ${MEM_MB} MB RAM"
fi
echo "CTFd workers: ${CTFD_WORKERS} (${WORKERS_WHY}). Change with: sudo CTFD_WORKERS=<n> bash setup-ubuntu.sh"
CTFD_SECRET_KEY="$(get_secret CTFD_SECRET_KEY)"; DB_PASSWORD="$(get_secret DB_PASSWORD)"; DB_ROOT_PASSWORD="$(get_secret DB_ROOT_PASSWORD)"

# Production settings layered over CTFd's own docker-compose.yml (which stays untouched).
# Holds the passwords, so it is readable by root only; CTFd itself never reads it.
OVERRIDE="$CTFD_DIR/docker-compose.override.yml"
umask 077
cat > "$OVERRIDE" <<YAML
# Written by setup-ubuntu.sh from $SECRETS_FILE. Re-run the script instead of editing this file.
services:
  ctfd:
    ports: !reset []            # only nginx is published
    environment:
      - SECRET_KEY=${CTFD_SECRET_KEY}
      - DATABASE_URL=mysql+pymysql://ctfd:${DB_PASSWORD}@db/ctfd
      - REVERSE_PROXY=true      # real client IPs behind nginx / Cloudflare
      - WORKERS=${CTFD_WORKERS}   # needs SECRET_KEY + Redis, both set here
      - WORKER_CLASS=gevent     # required: pages hold a live connection open
    volumes:
      - ${CA_DIR}:${CA_DIR}:ro  # put the hypervisor CA (hypervisor-ca.pem) here
      - ${UPDATE_STATE}/in:/var/lib/atlas-update/in       # update requests from Admin > ATLAS > Updates
      - ${UPDATE_STATE}/out:/var/lib/atlas-update/out:ro  # what the updater did
  nginx:
    ports: !override
      - "${CTFD_BIND}:${CTFD_PORT}:80"
  db:
    environment:
      - MARIADB_ROOT_PASSWORD=${DB_ROOT_PASSWORD}
      - MARIADB_PASSWORD=${DB_PASSWORD}
YAML
umask 022
chmod 600 "$OVERRIDE"; chown root:root "$OVERRIDE"

# ---------------------------------------------------------------- pre-flight
[ "${MEM_MB:-0}" -lt 1500 ] && warn "Only ${MEM_MB} MB RAM. MariaDB + CTFd need about 1.5 GB; give the container more memory if it fails to start."
PORT_USER="$(ss -ltnpH "sport = :${CTFD_PORT}" 2>/dev/null | grep -v docker-proxy | head -n1 || true)"
if [ -n "$PORT_USER" ]; then
  die "Port ${CTFD_PORT} is already used by another program:
    ${PORT_USER}
    Stop it (for example: systemctl disable --now apache2 nginx) or re-run with CTFD_PORT=8080."
fi

# ---------------------------------------------------------------- start
say "Building and starting CTFd (first build takes a few minutes)"
cd "$CTFD_DIR"
docker compose config -q
docker compose up -d --build --remove-orphans

say "Waiting for CTFd to answer (first start sets up the database; allow up to 5 minutes)"
code=000; ok=0
for i in $(seq 1 60); do
  code="$(curl -s -o /dev/null --connect-timeout 3 --max-time 5 -w '%{http_code}' "http://127.0.0.1:${CTFD_PORT}/" || true)"
  case "$code" in 200|302) ok=1; break ;; esac
  state="$(docker compose ps -a --format '{{.Service}}={{.State}}' 2>/dev/null | grep -v '^permissions=' | sort | tr '\n' ' ')"
  restarts="$(docker inspect -f '{{.RestartCount}}' "$(docker compose ps -q ctfd 2>/dev/null)" 2>/dev/null || echo 0)"
  [ $((i % 2)) -eq 1 ] && printf '  %3ss  HTTP %s  %s\n' $((i * 5)) "$code" "$state"
  if [ "${restarts:-0}" -ge 3 ]; then warn "CTFd has crashed ${restarts} times; stopping the wait."; break; fi
  sleep 5
done
if [ "$ok" = 1 ]; then
  echo "CTFd is up (HTTP $code)."
  printf 'CTFD_REF=%s\n' "$CTFD_REF" > "$CORE_ENV"; chmod 644 "$CORE_ENV"
  /usr/local/sbin/ctfd-updater --hello 2>/dev/null || true
else
  warn "CTFd is not answering on http://127.0.0.1:${CTFD_PORT}/ (last HTTP code: $code)."
  echo "---- containers ----";                  docker compose ps -a || true
  echo "---- CTFd log (last 40 lines) ----";    docker compose logs --no-color --tail=40 ctfd 2>&1 || true
  echo "---- database log (last 15 lines) ----"; docker compose logs --no-color --tail=15 db 2>&1 || true
  echo "---- nginx log (last 10 lines) ----";    docker compose logs --no-color --tail=10 nginx 2>&1 || true
  die "Setup stopped. Fix the error shown above, then re-run: sudo bash setup-ubuntu.sh (data and secrets are kept)."
fi

# ---------------------------------------------------------------- tunnel
if [ -n "$CLOUDFLARE_TUNNEL_TOKEN" ]; then
  say "Installing the Cloudflare tunnel"
  if ! command -v cloudflared >/dev/null 2>&1; then
    mkdir -p --mode=0755 /usr/share/keyrings
    curl -fsSL https://pkg.cloudflare.com/cloudflare-main.gpg -o /usr/share/keyrings/cloudflare-main.gpg
    echo "deb [signed-by=/usr/share/keyrings/cloudflare-main.gpg] https://pkg.cloudflare.com/cloudflared any main" \
      > /etc/apt/sources.list.d/cloudflared.list
    apt-get update -qq && apt-get install -y -qq cloudflared >/dev/null
  fi
  if systemctl is-active --quiet cloudflared; then
    echo "cloudflared is already running; leaving it as it is."
  else
    cloudflared service install "$CLOUDFLARE_TUNNEL_TOKEN" >/dev/null
  fi
fi

# ---------------------------------------------------------------- done
IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
cat <<EOF

=============================================================================
 CTFd is installed in $CTFD_DIR
=============================================================================
 Open:  $( [ "$CTFD_BIND" = "127.0.0.1" ] && echo "your Cloudflare hostname (tunnel -> http://localhost:${CTFD_PORT})" || echo "http://${IP}:${CTFD_PORT}/  (or your Cloudflare hostname)")

 First time only:
   1. Finish the CTFd setup page. Leave the theme as "core" during setup.
   2. Admin > Config > Theme: choose "sambisa".
   3. Admin > Config > Accounts: turn on email verification / restrict
      registration to your users' email domain (the site is public).
   4. Admin > ATLAS: enter the hypervisor URL and API token, press
      "Test connection and load pools", pick the pool, Save.
      For TLS, copy the hypervisor's CA certificate to
      $CA_DIR/hypervisor-ca.pem here and enter that path as the CA bundle.
 Cloudflare: point the tunnel's public hostname at http://localhost:${CTFD_PORT}
             (on this server) or http://${IP}:${CTFD_PORT} (tunnel elsewhere).

 Useful commands (run in $CTFD_DIR):
   docker compose ps                    status
   docker compose logs -f ctfd          live logs
   docker compose restart ctfd          restart CTFd
   sudo bash setup-ubuntu.sh            update the theme + plugin (data kept); or use Admin > ATLAS > Updates
   journalctl -u ctfd-updater           what the last update from the admin panel did
 Secrets: $SECRETS_FILE (root only). Data: $CTFD_DIR/.data (back this up).
=============================================================================
EOF
