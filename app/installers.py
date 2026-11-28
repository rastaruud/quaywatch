"""Agent installer downloads with URL, port and token already built in."""
import base64
import hashlib
import os
import re
import secrets
import time

from fastapi import HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel

from . import common, db
from .common import audit, kv_get, kv_set, hash_token

AGENT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "agent")
# characters that cannot break out of a quoted string in sh or PowerShell
URL_RE = re.compile(r"^https?://[A-Za-z0-9._~:/?#@!&=+,%\-\[\]]{1,300}$")
KINDS = {
    "linux": {"script": "install-agent.sh", "agent": "quaywatch-agent.py", "download": "install-agent.sh", "mime": "text/x-shellscript"},
    "windows": {"script": "install-agent.ps1", "agent": "quaywatch-agent.ps1", "download": "install-agent.ps1", "mime": "text/plain"},
}
PUBLISHED = ("quaywatch-agent.py", "quaywatch-agent.ps1", "install-agent.sh", "install-agent.ps1")


def _read(name):
    with open(os.path.join(AGENT_DIR, name), "rb") as f:
        return f.read()


def sha256_of(name):
    return hashlib.sha256(_read(name)).hexdigest()


def sha256sums():
    lines = []
    for n in PUBLISHED:
        try:
            lines.append(f"{sha256_of(n)}  {n}")
        except OSError:
            pass
    return "\n".join(lines) + "\n"


def saved_config():
    return {"url": kv_get("installer_url"), "ca_pem": kv_get("installer_ca"), "insecure": kv_get("installer_insecure") == "1"}


def check_url(url):
    url = (url or "").strip().rstrip("/")
    if not URL_RE.match(url):
        raise HTTPException(400, "the address is not valid (example: http://10.0.0.102:8088 or https://quaywatch.example.com)")
    return url


def check_ca(pem):
    pem = (pem or "").strip()
    if not pem:
        return ""
    if not (pem.startswith("-----BEGIN CERTIFICATE-----") and pem.rstrip().endswith("-----END CERTIFICATE-----")) or len(pem) > 20000:
        raise HTTPException(400, "the CA certificate must be PEM text (-----BEGIN CERTIFICATE----- ...)")
    if not re.match(r"^[A-Za-z0-9+/=\s\-]+$", pem):
        raise HTTPException(400, "the CA certificate contains unexpected characters")
    return pem + "\n"


def agent_token(agent_id, rotate=False):
    """The agent's token. Old agents (created before the installers existed) have none stored: renewing issues a new one."""
    a = db.one("SELECT id, name, token_enc FROM agents WHERE id=?", (agent_id,))
    if not a:
        raise HTTPException(404, "agent not found")
    tok = common.unseal(a["token_enc"]) if a["token_enc"] else None
    if tok and not rotate:
        return a, tok, False
    if not rotate:
        raise HTTPException(409, "the token of this agent is not stored (it was created by an older version). "
                                 "Renew it to get an installer; the agent that uses the old token must then be reinstalled.")
    tok = secrets.token_urlsafe(32)
    db.x("UPDATE agents SET token_hash=?, token_enc=? WHERE id=?", (hash_token(tok), common.seal(tok), agent_id))
    audit("agent token renewed", a["name"], "for installer")
    return a, tok, True


def bake(kind, url, token, insecure=False, ca_pem=""):
    spec = KINDS[kind]
    text = _read(spec["script"]).decode("utf-8")
    subst = {
        "@@DM_URL@@": url, "@@DM_TOKEN@@": token, "@@DM_SHA256@@": sha256_of(spec["agent"]),
        "@@DM_INSECURE@@": "1" if insecure else "0",
        "@@DM_CA@@": base64.b64encode(ca_pem.encode()).decode() if ca_pem else "",
    }
    for k, v in subst.items():
        if not re.match(r"^[A-Za-z0-9._~:/?#@!&=+,%\-\[\]]*$", v) and k != "@@DM_CA@@":
            raise HTTPException(400, "unexpected characters in " + k)
        text = text.replace(k, v)
    # an empty baked value must look "not set" to the script: it does (empty string), but keep the placeholder form for CA
    text = text.replace("\r\n", "\n")
    if kind == "windows":
        text = text.replace("\n", "\r\n")
    return text


def commands(url, token, insecure=False):
    flags = " --insecure" if insecure else ""
    return {
        "linux": f"curl -fsSL {url}/agent/install-agent.sh -o install-agent.sh && sudo sh install-agent.sh --url {url} --token {token}{flags}",
        "windows": ("# in an elevated (Administrator) PowerShell:\r\n"
                    f"Invoke-WebRequest {url}/agent/install-agent.ps1 -OutFile install-agent.ps1 -UseBasicParsing; "
                    f".\\install-agent.ps1 -Url {url} -Token {token}" + (" -Insecure" if insecure else "")),
    }


class InstallerIn(BaseModel):
    agent_id: int
    rotate: bool = False
    url: str = ""


class InstallerCfg(BaseModel):
    url: str = ""
    ca_pem: str = ""            # empty = keep the stored one (unless clear_ca)
    clear_ca: bool = False
    insecure: bool = False


def register(app):
    async def info(request: Request):
        cfg = saved_config()
        from .auth_routes import public_base
        return {"url": cfg["url"], "detected_url": public_base(request), "has_ca": bool(cfg["ca_pem"]), "insecure": cfg["insecure"],
                "files": [{"name": n, "sha256": sha256_of(n)} for n in PUBLISHED if os.path.exists(os.path.join(AGENT_DIR, n))],
                "agents": [{"id": r["id"], "name": r["name"], "has_token": bool(r["token_enc"]), "last_seen": r["last_seen"]}
                           for r in db.q("SELECT id, name, token_enc, last_seen FROM agents ORDER BY name")]}

    async def save_cfg(body: InstallerCfg):
        url = check_url(body.url) if body.url.strip() else ""
        ca = check_ca(body.ca_pem) if body.ca_pem.strip() else ("" if body.clear_ca else saved_config()["ca_pem"])
        kv_set("installer_url", url)
        kv_set("installer_ca", ca)
        kv_set("installer_insecure", "1" if body.insecure else "0")
        audit("installer settings changed", url or "automatic")
        return {"ok": True}

    def _target(request, body):
        from .auth_routes import public_base
        cfg = saved_config()
        return check_url(body.url or cfg["url"] or public_base(request)), cfg

    async def download(kind: str, body: InstallerIn, request: Request):
        if kind not in KINDS:
            raise HTTPException(404, "unknown system (linux or windows)")
        url, cfg = _target(request, body)
        a, token, renewed = agent_token(body.agent_id, body.rotate)
        text = bake(kind, url, token, cfg["insecure"], cfg["ca_pem"])
        audit("installer downloaded", a["name"], kind)
        return Response(text, media_type=KINDS[kind]["mime"] + "; charset=utf-8", headers={
            "Content-Disposition": f'attachment; filename="{KINDS[kind]["download"]}"',
            "Cache-Control": "no-store", "X-Token-Renewed": "1" if renewed else "0"})

    async def command(body: InstallerIn, request: Request):
        url, cfg = _target(request, body)
        a, token, renewed = agent_token(body.agent_id, body.rotate)
        audit("install command shown", a["name"])
        return {"url": url, "renewed": renewed, "commands": commands(url, token, cfg["insecure"])}

    async def sums():
        return Response(sha256sums(), media_type="text/plain; charset=utf-8", headers={"Cache-Control": "no-cache"})

    app.get("/api/installers")(info)
    app.put("/api/installers")(save_cfg)
    app.post("/api/installers/command")(command)
    app.post("/api/installers/{kind}")(download)
    app.get("/agent/SHA256SUMS")(sums)
    return {"info": info, "save_cfg": save_cfg, "download": download, "command": command, "sums": sums}
