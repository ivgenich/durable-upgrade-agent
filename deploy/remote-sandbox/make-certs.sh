#!/bin/sh
# Make a private CA, a server certificate for the sandbox host's Docker engine and a client certificate for
# ddra-serve: mutual TLS, so only the holder of the client key can use that engine (docs/REMOTE-SANDBOX.md).
# Usage: make-certs.sh <out dir> <SAN>...   each SAN is DNS:<name> or IP:<address> of the sandbox host
#   deploy/remote-sandbox/make-certs.sh ./docker-tls DNS:sandbox.internal IP:10.0.1.20
# Writes <out>/ca (CA key: keep it offline), <out>/server (copy to the sandbox host) and <out>/client (copy to
# the service host). Keys are 0600. Valid for DAYS (default 90) days: make new ones before then
# (docs/RUNBOOK.md, "Rotate the sandbox TLS certificates"; ddra-alert warns 21 days ahead).
# The CA can sign only leaf certificates (CA:TRUE, pathlen:0, keyCertSign and cRLSign); the two leaves are
# CA:FALSE. Every extension is written out, so LibreSSL and OpenSSL 3 give the same certificates.
# Everything is made in a temporary folder inside <out> and moved into place at the end: a failed run leaves no
# key behind (at most an empty <out>), and the same command can run again.
set -eu
[ $# -ge 2 ] || { echo "usage: $0 <out dir> DNS:<name>|IP:<address> ..." >&2; exit 2; }
out=$1; shift
days=${DAYS:-90}
case "$days" in '' | *[!0-9]*) echo "DAYS must be a whole number of days" >&2; exit 2 ;; esac

# Check every SAN before any key is made.
for s in "$@"; do
  case "$s" in
    DNS:*) v=${s#DNS:}; case "$v" in '' | *[!A-Za-z0-9.-]* | .* | -*) bad=1 ;; *) bad=0 ;; esac ;;
    IP:*) v=${s#IP:}; case "$v" in '' | *[!0-9A-Fa-f.:]*) bad=1 ;; *) bad=0 ;; esac ;;
    *) bad=1 ;;
  esac
  [ "$bad" -eq 0 ] || { echo "not a SAN: $s (use DNS:<name> or IP:<address>)" >&2; exit 2; }
done
san=$(printf '%s,' "$@"); san=${san%,}
for d in ca server client; do
  [ ! -e "$out/$d" ] || { echo "$out/$d exists: not overwritten (move it away, or pick another folder)" >&2; exit 1; }
done

umask 077
mkdir -p "$out"
# The temporary folder sits inside <out>, so the final move stays on one file system (a rename, not a copy).
work=$(mktemp -d "$out/.make-certs.XXXXXX"); trap 'rm -rf "$work"' EXIT
mkdir "$work/ca" "$work/server" "$work/client"
key() { openssl ecparam -name prime256v1 -genkey -noout -out "$1"; }

cat > "$work/ca.cnf" <<EOF
[req]
distinguished_name = dn
prompt = no
[dn]
CN = ddra sandbox CA
[v3_ca]
basicConstraints = critical,CA:TRUE,pathlen:0
keyUsage = critical,keyCertSign,cRLSign
subjectKeyIdentifier = hash
EOF
key "$work/ca/ca-key.pem"
openssl req -new -x509 -sha256 -days "$days" -config "$work/ca.cnf" -extensions v3_ca \
  -key "$work/ca/ca-key.pem" -out "$work/ca/ca.pem"

leaf() {  # <folder> <key file> <cert file> <CN> <extended key usage> [SAN]
  key "$work/$1/$2"
  openssl req -new -sha256 -key "$work/$1/$2" -subj "/CN=$4" -out "$work/$1.csr"
  {
    echo "basicConstraints = critical,CA:FALSE"
    echo "keyUsage = critical,digitalSignature"
    echo "extendedKeyUsage = $5"
    echo "subjectKeyIdentifier = hash"
    echo "authorityKeyIdentifier = keyid:always"
    [ -z "${6:-}" ] || echo "subjectAltName = $6"
  } > "$work/$1.ext"
  openssl x509 -req -sha256 -days "$days" -in "$work/$1.csr" -CA "$work/ca/ca.pem" -CAkey "$work/ca/ca-key.pem" \
    -CAserial "$work/ca.srl" -CAcreateserial -extfile "$work/$1.ext" -out "$work/$1/$3"
}
leaf server server-key.pem server-cert.pem "ddra sandbox engine" serverAuth "$san"
leaf client key.pem cert.pem "ddra-serve" clientAuth

openssl verify -CAfile "$work/ca/ca.pem" "$work/server/server-cert.pem" "$work/client/cert.pem" >/dev/null
cp "$work/ca/ca.pem" "$work/server/ca.pem"
cp "$work/ca/ca.pem" "$work/client/ca.pem"
chmod 0644 "$work"/*/ca.pem "$work/server/server-cert.pem" "$work/client/cert.pem"
mv "$work/ca" "$work/server" "$work/client" "$out/"
echo "server files: $out/server (ca.pem, server-cert.pem, server-key.pem)"
echo "client files: $out/client (ca.pem, cert.pem, key.pem)"
