"""Run Quaywatch with TLS 1.3 directly (no reverse proxy):  python -m app.serve

  TLS_CERT / TLS_KEY   certificate chain and key (PEM) - required
  TLS_MIN        1.3 (default) or 1.2
  TLS_CLIENT_CA  PEM with the CA that signs client certificates: then EVERY client (browsers too) must present one
  DOCKMON_PORT (8080)    DOCKMON_HOST (0.0.0.0)   (PORT and HOST are too common as plain names, so they keep this prefix)
Without TLS_CERT it starts plain HTTP, like the default command.
"""
import os
import ssl
import sys

import uvicorn
import uvicorn.config as ucfg


def tls_options(env=os.environ):
    cert, key = env.get("DOCKMON_TLS_CERT", ""), env.get("DOCKMON_TLS_KEY", "")
    if not cert:
        return {}
    for label, path in (("TLS_CERT", cert), ("TLS_KEY", key)):
        if not path or not os.path.isfile(path):
            raise SystemExit(f"{label}: file not found ({path or 'not set'})")
    minv = env.get("DOCKMON_TLS_MIN", "1.3")
    if minv not in ("1.2", "1.3"):
        raise SystemExit("TLS_MIN must be 1.2 or 1.3")
    ca = env.get("DOCKMON_TLS_CLIENT_CA", "")
    if ca and not os.path.isfile(ca):
        raise SystemExit(f"TLS_CLIENT_CA: file not found ({ca})")
    return {"ssl_certfile": cert, "ssl_keyfile": key, "min": minv,
            "ssl_ca_certs": ca or None, "ssl_cert_reqs": int(ssl.CERT_REQUIRED if ca else ssl.CERT_NONE)}


def install_min_version(minv):
    """uvicorn has no option for the minimum TLS version: wrap its context factory."""
    orig = ucfg.create_ssl_context

    def create(*a, **k):
        ctx = orig(*a, **k)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_3 if minv == "1.3" else ssl.TLSVersion.TLSv1_2
        return ctx
    ucfg.create_ssl_context = create


def main():
    opts = tls_options()
    kw = {"host": os.environ.get("DOCKMON_HOST", "0.0.0.0"), "port": int(os.environ.get("DOCKMON_PORT", "8080"))}
    if opts:
        install_min_version(opts.pop("min"))
        kw.update(opts)
        print(f"serving HTTPS on {kw['host']}:{kw['port']} (TLS {os.environ.get('DOCKMON_TLS_MIN', '1.3')}+"
              f"{', client certificates required' if kw.get('ssl_ca_certs') else ''})", flush=True)
    uvicorn.run("app.main:app", **kw)


if __name__ == "__main__":
    sys.exit(main())
