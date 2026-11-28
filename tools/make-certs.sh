#!/bin/sh
# Creates a small private CA plus server / client certificates for Quaywatch.
#
#   sh tools/make-certs.sh --dir ./certs --server quaywatch.example.com,10.0.0.102
#   sh tools/make-certs.sh --dir ./certs --client agent-nas          (client certificate for an agent / Docker API / Windows .pfx)
#
# Files (in --dir):  ca.pem ca.key | server.pem server.key | <name>.pem <name>.key (and <name>.pfx for Windows)
# Keep ca.key private. ca.pem is what you give to agents (--ca / -CaFile) and browsers. Needs openssl 1.1.1 or newer.
set -eu
DIR=./certs; SERVER=""; CLIENT=""; DAYS=825; PFX_PASS=""
while [ $# -gt 0 ]; do
  case "$1" in
    --dir) DIR="$2"; shift 2 ;;
    --server) SERVER="$2"; shift 2 ;;
    --client) CLIENT="$2"; shift 2 ;;
    --days) DAYS="$2"; shift 2 ;;
    --pfx-password) PFX_PASS="$2"; shift 2 ;;
    -h|--help) sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown option $1" >&2; exit 1 ;;
  esac
done
command -v openssl >/dev/null 2>&1 || { echo "openssl is not installed" >&2; exit 1; }
[ -n "$SERVER$CLIENT" ] || { echo "give --server host[,host...] and/or --client name" >&2; exit 1; }
printf '%s' "$CLIENT" | grep -Eq '^[A-Za-z0-9._-]*$' || { echo "--client: letters, digits, . _ - only" >&2; exit 1; }
printf '%s' "$SERVER" | grep -Eq '^[A-Za-z0-9.,:_-]*$' || { echo "--server: host names / IPs separated by commas" >&2; exit 1; }
printf '%s' "$DAYS" | grep -Eq '^[0-9]{1,5}$' || { echo "--days must be a number" >&2; exit 1; }
mkdir -p "$DIR"; umask 077

if [ ! -f "$DIR/ca.pem" ]; then
  openssl ecparam -name prime256v1 -genkey -noout -out "$DIR/ca.key"
  openssl req -x509 -new -key "$DIR/ca.key" -sha256 -days 3650 -subj "/CN=Quaywatch private CA" \
    -addext "basicConstraints=critical,CA:TRUE" -addext "keyUsage=critical,keyCertSign,cRLSign" -out "$DIR/ca.pem"
  echo "created CA        $DIR/ca.pem"
fi

issue() {   # issue NAME SUBJECT EXT_FILE_CONTENT
  openssl ecparam -name prime256v1 -genkey -noout -out "$DIR/$1.key"
  openssl req -new -key "$DIR/$1.key" -subj "/CN=$2" -out "$DIR/$1.csr"
  printf '%s\n' "$3" > "$DIR/$1.ext"
  openssl x509 -req -in "$DIR/$1.csr" -CA "$DIR/ca.pem" -CAkey "$DIR/ca.key" -CAcreateserial -days "$DAYS" -sha256 -extfile "$DIR/$1.ext" -out "$DIR/$1.pem" >/dev/null 2>&1
  rm -f "$DIR/$1.csr" "$DIR/$1.ext"
}

if [ -n "$SERVER" ]; then
  first="${SERVER%%,*}"; san=""
  for h in $(printf '%s' "$SERVER" | tr ',' ' '); do
    if printf '%s' "$h" | grep -Eq '^[0-9.]+$|:'; then san="$san,IP:$h"; else san="$san,DNS:$h"; fi
  done
  issue server "$first" "basicConstraints=CA:FALSE
keyUsage=critical,digitalSignature
extendedKeyUsage=serverAuth
subjectAltName=${san#,}"
  cat "$DIR/ca.pem" >> "$DIR/server.pem"          # chain: server certificate first, then the CA
  echo "created server    $DIR/server.pem  $DIR/server.key   (names: $SERVER)"
fi
if [ -n "$CLIENT" ]; then
  issue "$CLIENT" "$CLIENT" "basicConstraints=CA:FALSE
keyUsage=critical,digitalSignature
extendedKeyUsage=clientAuth"
  [ -n "$PFX_PASS" ] || PFX_PASS="$(openssl rand -hex 8)"
  openssl pkcs12 -export -inkey "$DIR/$CLIENT.key" -in "$DIR/$CLIENT.pem" -certfile "$DIR/ca.pem" -passout "pass:$PFX_PASS" -out "$DIR/$CLIENT.pfx"
  echo "created client    $DIR/$CLIENT.pem  $DIR/$CLIENT.key  $DIR/$CLIENT.pfx   (password of the .pfx: $PFX_PASS)"
fi
