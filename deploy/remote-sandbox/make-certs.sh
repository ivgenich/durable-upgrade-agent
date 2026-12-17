#!/bin/sh
# Make a private CA, a server certificate for the sandbox host's Docker engine and a client certificate for
# ddra-serve: mutual TLS, so only the holder of the client key can use that engine (docs/REMOTE-SANDBOX.md).
# Usage: make-certs.sh <out dir> <SAN>...   each SAN is DNS:<name> or IP:<address> of the sandbox host
#   deploy/remote-sandbox/make-certs.sh ./docker-tls DNS:sandbox.internal IP:10.0.1.20
# Writes <out>/ca (CA key: keep it offline), <out>/server (copy to the sandbox host) and <out>/client (copy to
# the service host). Keys are 0600. Valid for DAYS (default 90) days: make new ones before then
# (docs/RUNBOOK.md, "Rotate the sandbox TLS certificates"; ddra-alert warns 21 days ahead).
set -eu
[ $# -ge 2 ] || { echo "usage: $0 <out dir> DNS:<name>|IP:<address> ..." >&2; exit 2; }
out=$1; shift
days=${DAYS:-90}
san=$(printf '%s,' "$@"); san=${san%,}
case ",$san," in *,DNS:*|*,IP:*) ;; *) echo "each SAN must start with DNS: or IP:" >&2; exit 2 ;; esac
[ ! -e "$out/ca/ca-key.pem" ] || { echo "$out/ca/ca-key.pem exists: not overwritten" >&2; exit 1; }
umask 077
mkdir -p "$out/ca" "$out/server" "$out/client"
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
key() { openssl ecparam -name prime256v1 -genkey -noout -out "$1"; }

key "$out/ca/ca-key.pem"
openssl req -new -x509 -sha256 -days "$days" -key "$out/ca/ca-key.pem" -subj "/CN=ddra sandbox CA" \
  -out "$out/ca/ca.pem"

key "$out/server/server-key.pem"
openssl req -new -sha256 -key "$out/server/server-key.pem" -subj "/CN=ddra sandbox engine" -out "$work/server.csr"
printf 'subjectAltName=%s\nextendedKeyUsage=serverAuth\nkeyUsage=digitalSignature,keyAgreement\n' "$san" \
  > "$work/server.ext"
openssl x509 -req -sha256 -days "$days" -in "$work/server.csr" -CA "$out/ca/ca.pem" -CAkey "$out/ca/ca-key.pem" \
  -CAcreateserial -CAserial "$work/ca.srl" -extfile "$work/server.ext" -out "$out/server/server-cert.pem"

key "$out/client/key.pem"
openssl req -new -sha256 -key "$out/client/key.pem" -subj "/CN=ddra-serve" -out "$work/client.csr"
printf 'extendedKeyUsage=clientAuth\nkeyUsage=digitalSignature,keyAgreement\n' > "$work/client.ext"
openssl x509 -req -sha256 -days "$days" -in "$work/client.csr" -CA "$out/ca/ca.pem" -CAkey "$out/ca/ca-key.pem" \
  -CAserial "$work/ca.srl" -extfile "$work/client.ext" -out "$out/client/cert.pem"

cp "$out/ca/ca.pem" "$out/server/ca.pem"
cp "$out/ca/ca.pem" "$out/client/ca.pem"
chmod 0644 "$out/ca/ca.pem" "$out/server/ca.pem" "$out/client/ca.pem" "$out/server/server-cert.pem" "$out/client/cert.pem"
echo "server files: $out/server (ca.pem, server-cert.pem, server-key.pem)"
echo "client files: $out/client (ca.pem, cert.pem, key.pem)"
