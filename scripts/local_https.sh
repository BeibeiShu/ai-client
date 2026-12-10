#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

umask 077
cert_dir="$PWD/.local-https"
mkdir -p "$cert_dir"
chmod 700 "$cert_dir"
hosts=(localhost 127.0.0.1 10.0.0.169)

if command -v mkcert >/dev/null; then
    cert="$cert_dir/mkcert.pem"
    key="$cert_dir/mkcert-key.pem"
    if [[ ! -s "$cert" || ! -s "$key" ]]; then
        mkcert -cert-file "$cert" -key-file "$key" "${hosts[@]}"
    fi
    ca="$(mkcert -CAROOT)/rootCA.pem"
else
    ca="$cert_dir/rootCA.pem"
    cert="$cert_dir/localhost.pem"
    key="$cert_dir/localhost-key.pem"
    if [[ ! -s "$ca" || ! -s "$cert_dir/rootCA-key.pem" ]]; then
        openssl req -x509 -newkey rsa:3072 -noenc -sha256 -days 3650 \
            -subj '/CN=AI Client Local Development CA' \
            -addext 'basicConstraints=critical,CA:TRUE,pathlen:0' \
            -addext 'keyUsage=critical,keyCertSign,cRLSign' \
            -keyout "$cert_dir/rootCA-key.pem" -out "$ca"
    fi
    if [[ ! -s "$key" ]] || ! openssl verify -CAfile "$ca" "$cert" >/dev/null 2>&1; then
        openssl req -new -newkey rsa:2048 -noenc -subj '/CN=localhost' \
            -keyout "$key" -out "$cert_dir/localhost.csr"
        openssl x509 -req -in "$cert_dir/localhost.csr" -CA "$ca" \
            -CAkey "$cert_dir/rootCA-key.pem" -CAcreateserial -days 365 -sha256 \
            -extfile <(printf '%s\n' \
                'basicConstraints=critical,CA:FALSE' \
                'keyUsage=critical,digitalSignature,keyEncipherment' \
                'extendedKeyUsage=serverAuth' \
                'subjectAltName=DNS:localhost,IP:127.0.0.1,IP:10.0.0.169') \
            -out "$cert"
    fi
fi

curl -fsS -o /dev/null http://127.0.0.1:8000/api/v1/health
printf 'Trust this root certificate: %s\n' "$ca"

(
    cd apps/web
    export NEXT_PUBLIC_API_BASE_URL=/
    exec ./node_modules/.bin/next dev --webpack --hostname 127.0.0.1 --port 3001
) &
web_pid=$!
trap 'kill "$web_pid" "${proxy_pid:-$web_pid}" 2>/dev/null || true' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

node scripts/local-https.mjs "$cert" "$key" &
proxy_pid=$!
wait -n "$web_pid" "$proxy_pid"
