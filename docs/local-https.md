# Local HTTPS on a phone

Start the local FastAPI service on port 8000 and install the existing web dependencies.
From the repository root, run:

```sh
./scripts/local_https.sh
```

Open https://10.0.0.169:8443 on the same Wi-Fi network, or use
https://localhost:8443 or https://127.0.0.1:8443 on this computer.
The launcher starts a dedicated Next.js dev instance on loopback port 3001.
Its public API base is `/`, so the browser sends API requests, session cookies,
and streaming requests to the HTTPS origin. The proxy adds Secure to API
cookies and preserves the host-only scope, HttpOnly flag, and SameSite policy.
Sign in again when switching between IP addresses and hostnames.

The launcher uses mkcert if available. Install it from your OS package manager
(for example, `sudo apt install mkcert` on Ubuntu), then run `mkcert -install`
to trust its CA on this computer. Without mkcert the launcher uses OpenSSL
and prints the path to the local root CA. Caddy is unnecessary.

Transfer only the printed public root certificate to your phone. On iOS,
install the downloaded profile in Settings, then enable full trust under
General → About → Certificate Trust Settings. On Android, install it as a CA
certificate under Security settings. The exact menu varies by device.
If the device requires a DER certificate, convert the public root with
`openssl x509 -in <rootCA.pem> -outform DER -out ai-client-local-ca.cer`.
Keep all private keys on the development machine.

To verify the proxy without changing desktop trust:

```sh
curl --cacert .local-https/rootCA.pem https://10.0.0.169:8443/api/v1/health
```

With mkcert, use the printed mkcert CA path in that command.
