# HTTPS, TLS 1.3 and SSH-in-TLS

Everything here is optional. Quaywatch works on plain HTTP in a trusted LAN; use this when the web interface, the agents
or SSH have to cross an untrusted network.

There are three separate things people mean by "SSH via TLS 1.3". Quaywatch supports all three:

| | What | Where to configure |
|---|---|---|
| **A** | The web interface and the agents talk **HTTPS with TLS 1.3** | reverse proxy (`deploy/nginx`, `deploy/npm`, `deploy/traefik`) or `python -m app.serve` |
| **B** | **SSH travels inside a TLS 1.3 tunnel** (looks like HTTPS, passes firewalls that only allow 443) | `deploy/nginx/ssh-over-tls.conf`, `deploy/npm/stream-ssh-over-tls.conf`, `deploy/traefik/dynamic-tls13.yml` |
| **C** | **Quaywatch reaches remote Docker hosts over SSH** (optionally through the tunnel of B) | *Hosts* page, type "SSH" |

## A. HTTPS with TLS 1.3

### Behind Nginx Proxy Manager
`deploy/npm/advanced-quaywatch.conf` – forward to `10.0.0.102:8088`, enable *Force SSL*, paste `ssl_protocols TLSv1.3;`
into the *Advanced* tab. Traefik users: `deploy/traefik/dynamic-tls13.yml` (TLS option `minVersion: VersionTLS13`).

### Behind plain nginx
`deploy/nginx/quaywatch-https.conf`.

### Without a proxy
```yaml
services:
  quaywatch:
    command: python -m app.serve          # instead of uvicorn ...
    environment:
      PORT: "8443"
      TLS_CERT: /certs/server.pem   # chain: server certificate first
      TLS_KEY:  /certs/server.key
      # TLS_MIN: "1.2"             # default is 1.3
      # TLS_CLIENT_CA: /certs/ca.pem   # EVERY client (browser too) then needs a client certificate
    volumes:
      - ./certs:/certs:ro
    ports: ["8443:8443"]
```
`sh tools/make-certs.sh --dir certs --server quaywatch.example.com,10.0.0.102` creates a private CA and a server
certificate. Give `certs/ca.pem` to the agents (`--ca` / `-CaFile`) and import it into your browser if you use it.

### Agents
* Download the installer from **Agents → Download** – the address you enter there (for example `https://quaywatch.example.com`)
  is built into the script. For a private CA paste `ca.pem` under *Installer settings*; it is built in as well.
* Plain HTTP stays possible (the installer warns about it).
* **Mutual TLS:** give every agent a client certificate (`sh tools/make-certs.sh --dir certs --client agent-nas`), let the
  proxy verify it (`ssl_verify_client on`, see the commented blocks in `quaywatch-https.conf`, `advanced-quaywatch.conf`,
  `dynamic-tls13.yml`) and start Quaywatch with `AGENT_MTLS=1`. The report endpoint then only accepts requests
  that carry `X-SSL-Client-Verify: SUCCESS` from a trusted proxy. Linux installer: `--client-cert FILE --client-key FILE`,
  Windows: `-ClientCert agent.pfx -ClientCertPassword ...`.

## B. SSH inside TLS 1.3

Server side: nginx `stream` with `ssl_preread` (shares port 443 with the web server by SNI), a dedicated TLS port, an
NPM stream, or a Traefik TCP router – see the files in `deploy/`.

Client side – any of:

```sh
# ~/.ssh/config
Host nas
    HostName 10.0.0.103                 # ignored by the proxy command, but gives ssh a name
    User admin
    ProxyCommand openssl s_client -quiet -tls1_3 -connect ssh.example.com:443 -servername ssh.example.com -verify_return_error -verify_hostname ssh.example.com
```
```ini
# stunnel client (works on Windows too), then:  ssh -p 2222 admin@127.0.0.1
[ssh]
client = yes
accept = 127.0.0.1:2222
connect = ssh.example.com:443
sslVersionMin = TLSv1.3
verifyChain = yes
CAfile = /etc/ssl/certs/ca-certificates.crt
checkHost = ssh.example.com
```
`-quiet` makes `openssl s_client` behave as a transparent pipe. For a private CA add `-CAfile ca.pem`.
Keep sshd itself hardened (keys only); the tunnel adds transport security and firewall-friendliness, not authentication.

## C. Quaywatch → remote Docker hosts

*Hosts → Add host*:

* **TCP + TLS** – `dockerd` with `--tlsverify` listening on 2376. Upload `ca.pem`, `cert.pem`, `key.pem` of a client
  certificate on the host's page (they are stored in the data volume, mode 600, the key is never shown again).
* **SSH** – Quaywatch creates its own key (*Hosts → SSH key*); append the public key to `~/.ssh/authorized_keys` of an account
  that may use Docker on the remote host. The first connection pins the host key (`StrictHostKeyChecking accept-new`,
  `known_hosts` in the data volume). To go through a TLS 1.3 front fill in *TLS proxy* (`ssh.example.com:443`) – Quaywatch then
  uses exactly the `ProxyCommand` shown above. Put a CA for the proxy certificate at `<data>/ssh/proxy-ca.pem` if it is private.
* The container needs the `openssh-client` and `openssl` packages – the supplied Dockerfile installs them.
* Containers of remote hosts are discovered like local ones and are shown with the host name.

## Passkeys need this
Browsers only offer passkeys on `https://` addresses (or `localhost`). Terminate TLS in Traefik/nginx as described above, make sure the proxy passes `X-Forwarded-Proto` / `X-Forwarded-Host` (and the proxy's address is in `TRUSTED_PROXIES`), then open Quaywatch through that address. The passkey is bound to that host name.
