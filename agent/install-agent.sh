#!/bin/sh
# Quaywatch agent installer for Linux and Synology DSM.
#
# Must run as root.
#   sudo sh install-agent.sh                       (the copy you download from Quaywatch already contains URL and token)
#   sudo sh install-agent.sh --url http://quaywatch:8088 --token <token>
#   sudo sh install-agent.sh --status | --uninstall
#
# Options
#   --url URL            address of Quaywatch (http://host:8088 or https://quaywatch.example.com)
#   --token TOKEN        agent token (Agents page)
#   --interval SECONDS   report interval (default 30)
#   --ca FILE            PEM file of the CA that signed Quaywatch's certificate (private CA)
#   --insecure           accept any HTTPS certificate (not recommended)
#   --client-cert FILE --client-key FILE      client certificate when Quaywatch demands mutual TLS
#   --disks /volume1,/volume2                 only report these mount points
#   --no-extras          skip RAID / SMART / temperature / UPS / failed-service checks
#   --dir DIR            install directory (default /opt/quaywatch-agent, Synology: /volumeN/quaywatch-agent)
#   --force              install even if the test report is rejected
#   --uninstall          stop and remove everything
#   --status             show whether the agent is running
# The same settings can be given as environment variables QW_URL, QW_TOKEN, QW_INTERVAL, ...
set -eu

# ---- values Quaywatch fills in when you download this script from the Agents page (ignored when still "@@...") ----
BAKED_URL="@@DM_URL@@"
BAKED_TOKEN="@@DM_TOKEN@@"
BAKED_SHA256="@@DM_SHA256@@"
BAKED_INSECURE="@@DM_INSECURE@@"
BAKED_CA="@@DM_CA@@"
# ---------------------------------------------------------------------------------------------------------------

say() { printf '%s\n' "$*"; }
warn() { printf 'WARNING: %s\n' "$*" >&2; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
unbaked() { case "$1" in @@*) printf '' ;; *) printf '%s' "$1" ;; esac; }

URL="${QW_URL:-${DOCKMON_URL:-$(unbaked "$BAKED_URL")}}"
TOKEN="${QW_TOKEN:-${DOCKMON_TOKEN:-$(unbaked "$BAKED_TOKEN")}}"
EXPECT_SHA="$(unbaked "$BAKED_SHA256")"
INSECURE="${QW_INSECURE:-${DOCKMON_INSECURE:-$(unbaked "$BAKED_INSECURE")}}"; [ -n "$INSECURE" ] || INSECURE=0
CA="${QW_CA:-${DOCKMON_CA:-}}"
BAKED_CA_B64="$(unbaked "$BAKED_CA")"
CCERT="${QW_CLIENT_CERT:-${DOCKMON_CLIENT_CERT:-}}"; CKEY="${QW_CLIENT_KEY:-${DOCKMON_CLIENT_KEY:-}}"
INTERVAL="${QW_INTERVAL:-${DOCKMON_INTERVAL:-30}}"
DISKS="${QW_DISKS:-${DOCKMON_DISKS:-}}"
EXTRAS="${QW_EXTRAS:-${DOCKMON_EXTRAS:-1}}"
DIR="${QW_DIR:-${DOCKMON_DIR:-}}"
ACTION=install
FORCE=0
SERVICE=quaywatch-agent
CONF_DIR=/etc/quaywatch-agent
CA_BAKED_PEM=""

while [ $# -gt 0 ]; do
  case "$1" in
    --url) URL="${2:-}"; shift 2 ;;
    --token) TOKEN="${2:-}"; shift 2 ;;
    --interval) INTERVAL="${2:-}"; shift 2 ;;
    --ca) CA="${2:-}"; shift 2 ;;
    --insecure) INSECURE=1; shift ;;
    --client-cert) CCERT="${2:-}"; shift 2 ;;
    --client-key) CKEY="${2:-}"; shift 2 ;;
    --disks) DISKS="${2:-}"; shift 2 ;;
    --no-extras) EXTRAS=0; shift ;;
    --dir) DIR="${2:-}"; shift 2 ;;
    --force) FORCE=1; shift ;;
    --uninstall) ACTION=uninstall; shift ;;
    --status) ACTION=status; shift ;;
    -h|--help) sed -n '2,24p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) die "unknown option: $1 (try --help)" ;;
  esac
done

# ---------------------------------------------------------------- root ----
[ "$(id -u)" -eq 0 ] || die "this installer has to run as root. Try:  sudo sh $0 $*"

# ------------------------------------------------------------- location ----
SYNOLOGY=0; [ -d /usr/syno ] && SYNOLOGY=1
if [ -z "$DIR" ]; then
  if [ "$SYNOLOGY" = 1 ]; then
    VOL="$(ls -d /volume[0-9]* 2>/dev/null | head -n1 || true)"
    DIR="${VOL:-/usr/local}/quaywatch-agent"
  else
    DIR=/opt/quaywatch-agent
  fi
fi
case "$DIR" in /*) ;; *) die "--dir must be an absolute path" ;; esac
[ "$DIR" != "/" ] || die "--dir must not be /"
HAVE_SYSTEMD=0
if command -v systemctl >/dev/null 2>&1 && [ -d /run/systemd/system ]; then HAVE_SYSTEMD=1; fi

# ---------------------------------------------------- old DockMon agent ----
# Agents installed before the rename (service "dockmon-agent", files in .../dockmon-agent). Removed so only one agent runs.
remove_old_dockmon_agent() {
  OLD_FOUND=0
  if [ "$HAVE_SYSTEMD" = 1 ] && [ -f /etc/systemd/system/dockmon-agent.service ]; then
    OLD_FOUND=1
    systemctl disable --now dockmon-agent >/dev/null 2>&1 || true
    rm -f /etc/systemd/system/dockmon-agent.service
    systemctl daemon-reload >/dev/null 2>&1 || true
  fi
  for OLD in /opt/dockmon-agent /usr/local/dockmon-agent /volume[0-9]*/dockmon-agent; do
    if [ -f "$OLD/dockmon-agent.py" ]; then
      OLD_FOUND=1
      pkill -f "$OLD/dockmon-agent.py" >/dev/null 2>&1 || true
      rm -rf "$OLD"
    fi
  done
  if command -v crontab >/dev/null 2>&1 && crontab -l 2>/dev/null | grep -q '# dockmon-agent'; then
    OLD_FOUND=1
    (crontab -l 2>/dev/null | grep -v '# dockmon-agent' || true) | crontab - 2>/dev/null || true
  fi
  if [ -d /etc/dockmon-agent ]; then OLD_FOUND=1; rm -rf /etc/dockmon-agent; fi
  [ "$OLD_FOUND" = 1 ] && say "Removed the old DockMon agent installation (replaced by the Quaywatch agent)."
  return 0
}

# ------------------------------------------------------------ uninstall ----
if [ "$ACTION" = uninstall ]; then
  say "Removing the Quaywatch agent ..."
  remove_old_dockmon_agent
  if [ "$HAVE_SYSTEMD" = 1 ]; then
    systemctl disable --now "$SERVICE" >/dev/null 2>&1 || true
    rm -f "/etc/systemd/system/$SERVICE.service"
    systemctl daemon-reload >/dev/null 2>&1 || true
  fi
  pkill -f "$DIR/quaywatch-agent.py" >/dev/null 2>&1 || true
  if command -v crontab >/dev/null 2>&1; then
    (crontab -l 2>/dev/null | grep -v '# quaywatch-agent' || true) | crontab - 2>/dev/null || true
  fi
  if [ -f "$DIR/quaywatch-agent.py" ]; then rm -rf "$DIR"; fi          # only ever delete a directory that is ours
  rm -rf "$CONF_DIR"
  say "Done. (On Synology also delete the 'Quaywatch agent' boot task in Task Scheduler if you created one.)"
  exit 0
fi

# --------------------------------------------------------------- status ----
if [ "$ACTION" = status ]; then
  if [ "$HAVE_SYSTEMD" = 1 ] && [ -f "/etc/systemd/system/$SERVICE.service" ]; then
    systemctl --no-pager --lines=8 status "$SERVICE" || true
  elif pgrep -f "$DIR/quaywatch-agent.py" >/dev/null 2>&1; then say "running (started by $DIR/run.sh)"; tail -n 8 "$DIR/agent.log" 2>/dev/null || true
  else say "not running"; exit 1; fi
  [ -f "$CONF_DIR/agent.env" ] && sed -e "s/^\(QW_TOKEN=\).*/\1'********'/" "$CONF_DIR/agent.env"
  exit 0
fi

# ------------------------------------------------------------ validation ----
printf '%s' "$URL" | grep -Eq '^https?://[A-Za-z0-9._~:/?#@!&=+,%-]+$' || die "URL missing or not valid (use --url http://host:8088)"
printf '%s' "$TOKEN" | grep -Eq '^[A-Za-z0-9_-]{20,100}$' || die "token missing or not valid (use --token <token from the Agents page>)"
printf '%s' "$INTERVAL" | grep -Eq '^[0-9]{1,4}$' && [ "$INTERVAL" -ge 5 ] && [ "$INTERVAL" -le 3600 ] || die "--interval must be 5 to 3600 seconds"
if [ -n "$DISKS" ]; then printf '%s' "$DISKS" | grep -Eq '^[A-Za-z0-9_/@.,: -]+$' || die "--disks: unusual characters"; fi
URL="${URL%/}"
for f in "$CA" "$CCERT" "$CKEY"; do
  [ -z "$f" ] || [ -r "$f" ] || die "cannot read file: $f"
done
case "$INSECURE" in 1|true|yes) INSECURE=1 ;; *) INSECURE=0 ;; esac
case "$URL" in http://*) warn "$URL is plain HTTP: the token and the metrics travel unencrypted. Use HTTPS (see docs/tls) outside a trusted LAN." ;; esac

# --------------------------------------------------------------- python ----
PY=""
for c in python3 /usr/bin/python3 /usr/local/bin/python3 /bin/python3 /volume1/@appstore/Python3*/usr/bin/python3 /volume2/@appstore/Python3*/usr/bin/python3; do
  p="$(command -v "$c" 2>/dev/null || true)"; [ -z "$p" ] && [ -x "$c" ] && p="$c"
  [ -n "$p" ] || continue
  if "$p" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 6) else 1)' >/dev/null 2>&1; then PY="$p"; break; fi
done
[ -n "$PY" ] || die "Python 3.6 or newer is needed. On Synology install 'Python 3' from the Package Center, on Debian/Ubuntu: apt install python3"

# ------------------------------------------------------------- download ----
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT INT TERM
if [ -z "$CA" ] && [ -n "$BAKED_CA_B64" ]; then     # CA certificate built into this download (private CA)
  "$PY" -c 'import base64,sys; open(sys.argv[1],"wb").write(base64.b64decode(sys.argv[2]))' "$TMP/baked-ca.pem" "$BAKED_CA_B64" || die "the built-in CA certificate is damaged"
  CA="$TMP/baked-ca.pem"
fi
fetch() {   # fetch URL DEST
  if command -v curl >/dev/null 2>&1; then
    CURL_OPTS="--fail --silent --show-error --location --max-time 60"
    [ "$INSECURE" = 1 ] && CURL_OPTS="$CURL_OPTS --insecure"
    # shellcheck disable=SC2086
    curl $CURL_OPTS ${CA:+--cacert "$CA"} ${CCERT:+--cert "$CCERT"} ${CKEY:+--key "$CKEY"} -o "$2" "$1" 2>/dev/null && return 0
  fi
  DM_INSECURE="$INSECURE" DM_CA="$CA" DM_CERT="$CCERT" DM_KEY="$CKEY" "$PY" - "$1" "$2" <<'PYEOF'
import os, ssl, sys, urllib.request
ctx = None
if sys.argv[1].lower().startswith("https://"):
    ctx = ssl.create_default_context(cafile=os.environ.get("DM_CA") or None)
    if os.environ.get("DM_INSECURE") == "1":
        ctx.check_hostname = False; ctx.verify_mode = ssl.CERT_NONE
    if os.environ.get("DM_CERT"):
        ctx.load_cert_chain(os.environ["DM_CERT"], os.environ.get("DM_KEY") or None)
data = urllib.request.urlopen(urllib.request.Request(sys.argv[1], headers={"User-Agent": "quaywatch-installer"}), timeout=60, context=ctx).read()
open(sys.argv[2], "wb").write(data)
PYEOF
}

say "Downloading the agent from $URL ..."
fetch "$URL/agent/quaywatch-agent.py" "$TMP/quaywatch-agent.py" || die "cannot download $URL/agent/quaywatch-agent.py - check the address, the firewall and (for HTTPS) the certificate (--ca FILE)"
GOT="$("$PY" -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$TMP/quaywatch-agent.py")"
if [ -z "$EXPECT_SHA" ]; then
  if fetch "$URL/agent/SHA256SUMS" "$TMP/SHA256SUMS" 2>/dev/null; then
    EXPECT_SHA="$(awk '$2 == "quaywatch-agent.py" || $2 == "*quaywatch-agent.py" { print $1 }' "$TMP/SHA256SUMS" | head -n1)"
  fi
fi
if [ -n "$EXPECT_SHA" ]; then
  [ "$GOT" = "$EXPECT_SHA" ] || die "the downloaded agent does not match its checksum (expected $EXPECT_SHA, got $GOT) - not installing"
  say "Checksum ok ($GOT)"
else
  warn "no checksum available, the agent file could not be verified"
fi
"$PY" -m py_compile "$TMP/quaywatch-agent.py" || die "the downloaded agent is not valid Python"

# ---------------------------------------------------------- connection test ----
say "Testing the connection and the token ..."
if ! env QW_URL="$URL" QW_TOKEN="$TOKEN" QW_INTERVAL="$INTERVAL" QW_INSECURE="$INSECURE" \
     ${CA:+QW_CA="$CA"} ${CCERT:+QW_CLIENT_CERT="$CCERT"} ${CKEY:+QW_CLIENT_KEY="$CKEY"} QW_EXTRAS=0 \
     "$PY" "$TMP/quaywatch-agent.py" --once; then
  if [ "$FORCE" = 1 ]; then warn "the test report failed; installing anyway because of --force"
  else die "Quaywatch did not accept a test report (see the message above). Check the URL, the token and any firewall, or use --force."; fi
fi

# --------------------------------------------------------------- install ----
OLD_SERVICE=0; [ -f "/etc/systemd/system/$SERVICE.service" ] && OLD_SERVICE=1
if [ "$HAVE_SYSTEMD" = 1 ] && [ "$OLD_SERVICE" = 1 ]; then systemctl stop "$SERVICE" >/dev/null 2>&1 || true; fi
remove_old_dockmon_agent
pkill -f "$DIR/quaywatch-agent.py" >/dev/null 2>&1 || true
mkdir -p "$DIR" "$CONF_DIR"
chmod 755 "$DIR"; chmod 700 "$CONF_DIR"
cp "$TMP/quaywatch-agent.py" "$DIR/quaywatch-agent.py.new"
chmod 755 "$DIR/quaywatch-agent.py.new"; mv -f "$DIR/quaywatch-agent.py.new" "$DIR/quaywatch-agent.py"

# keep the CA / client files where the service can always read them (root only)
copy_secret() {   # copy_secret SRC NAME  -> prints the new path
  [ -n "$1" ] || return 0
  cp "$1" "$CONF_DIR/$2"; chmod 600 "$CONF_DIR/$2"; printf '%s' "$CONF_DIR/$2"
}
CA_P="$(copy_secret "$CA" ca.pem)"; CC_P="$(copy_secret "$CCERT" client.crt)"; CK_P="$(copy_secret "$CKEY" client.key)"

ENVFILE="$CONF_DIR/agent.env"
( umask 077
  {
    echo "QW_URL='$URL'"
    echo "QW_TOKEN='$TOKEN'"
    echo "QW_INTERVAL='$INTERVAL'"
    echo "QW_INSECURE='$INSECURE'"
    echo "QW_EXTRAS='$EXTRAS'"
    [ -n "$DISKS" ] && echo "QW_DISKS='$DISKS'"
    [ -n "$CA_P" ] && echo "QW_CA='$CA_P'"
    [ -n "$CC_P" ] && echo "QW_CLIENT_CERT='$CC_P'"
    [ -n "$CK_P" ] && echo "QW_CLIENT_KEY='$CK_P'"
    true
  } > "$ENVFILE.new"
  mv -f "$ENVFILE.new" "$ENVFILE" )
chmod 600 "$ENVFILE"

cat > "$DIR/run.sh" <<EOF
#!/bin/sh
# Starts the agent without systemd (DSM Task Scheduler boot task, cron @reboot).
set -a; . "$ENVFILE"; set +a
exec "$PY" "$DIR/quaywatch-agent.py"
EOF
chmod 755 "$DIR/run.sh"

if [ "$HAVE_SYSTEMD" = 1 ]; then
  cat > "/etc/systemd/system/$SERVICE.service" <<EOF
[Unit]
Description=Quaywatch agent
Wants=network-online.target
After=network-online.target

[Service]
Type=simple
EnvironmentFile=$ENVFILE
ExecStart=$PY $DIR/quaywatch-agent.py
Restart=always
RestartSec=10
NoNewPrivileges=true
ProtectHome=true
PrivateTmp=true
ProtectSystem=full

[Install]
WantedBy=multi-user.target
EOF
  chmod 644 "/etc/systemd/system/$SERVICE.service"
  systemctl daemon-reload
  systemctl enable "$SERVICE" >/dev/null 2>&1
  systemctl restart "$SERVICE"
  sleep 4
  if systemctl is-active --quiet "$SERVICE"; then
    say ""
    say "Installed and running as the systemd service '$SERVICE'."
    say "  status:   systemctl status $SERVICE        logs: journalctl -u $SERVICE -f"
    say "  remove:   sudo sh $0 --uninstall"
    [ "$SYNOLOGY" = 1 ] && say "  Synology: if a DSM update ever removes the service, re-run this script, or add a boot task in Task Scheduler that runs $DIR/run.sh"
    exit 0
  fi
  systemctl --no-pager --lines=15 status "$SERVICE" || true
  die "the service did not stay up (see the log above)"
fi

# no systemd: start it now and make it start after a reboot
nohup "$DIR/run.sh" >"$DIR/agent.log" 2>&1 &
sleep 3
pgrep -f "$DIR/quaywatch-agent.py" >/dev/null 2>&1 || { cat "$DIR/agent.log" 2>/dev/null || true; die "the agent did not start (log: $DIR/agent.log)"; }
if command -v crontab >/dev/null 2>&1; then
  ( (crontab -l 2>/dev/null | grep -v '# quaywatch-agent' || true); echo "@reboot $DIR/run.sh >$DIR/agent.log 2>&1 # quaywatch-agent" ) | crontab - 2>/dev/null \
    && say "Added a cron @reboot entry so it starts again after a restart."
fi
say ""
say "Agent started (log: $DIR/agent.log)."
if [ "$SYNOLOGY" = 1 ]; then
  say "To be sure it survives reboots, in DSM: Control Panel > Task Scheduler > Create > Triggered Task > User-defined script,"
  say "  User: root   Event: Boot-up   Run command:  $DIR/run.sh"
fi
say "Remove it with:  sudo sh $0 --uninstall"
