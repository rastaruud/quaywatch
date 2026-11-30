"""Where to read what changed in a newer image: the project's release page, taken from the image's own labels when it has them."""
import re

GITHUB = re.compile(r"^https?://github\.com/([\w.-]+)/([\w.-]+?)(?:\.git)?(?:/.*)?$", re.I)


def split_image(ref):
    """'lscr.io/linuxserver/radarr:latest' -> ('lscr.io', 'linuxserver/radarr'); docker hub names get registry ''."""
    ref = (ref or "").split("@")[0]
    if ":" in ref.rsplit("/", 1)[-1]:
        ref = ref.rsplit(":", 1)[0]
    parts = ref.split("/")
    if len(parts) > 1 and ("." in parts[0] or ":" in parts[0] or parts[0] == "localhost"):
        return parts[0].lower(), "/".join(parts[1:])
    return "", ref


def guess(image_ref, labels=None):
    """-> {"url", "source"}: the best page to read about a new version, or url '' when nothing sensible is known."""
    labels = labels or {}
    for key in ("org.opencontainers.image.source", "org.opencontainers.image.url", "org.opencontainers.image.documentation"):
        m = GITHUB.match(str(labels.get(key) or ""))
        if m:
            return {"url": f"https://github.com/{m.group(1)}/{m.group(2)}/releases", "source": "image label"}
    reg, path = split_image(image_ref)
    if reg == "ghcr.io" and path.count("/") >= 1:
        o, r = path.split("/")[:2]
        return {"url": f"https://github.com/{o}/{r}/releases", "source": "ghcr.io name"}
    if reg == "lscr.io" and path.startswith("linuxserver/"):
        return {"url": f"https://github.com/linuxserver/docker-{path.split('/', 1)[1]}/releases", "source": "linuxserver naming"}
    if reg in ("", "docker.io", "index.docker.io", "registry-1.docker.io"):
        name = path if "/" in path else f"_/{path}"
        return {"url": f"https://hub.docker.com/{'r/' + name if not name.startswith('_/') else name}", "source": "Docker Hub"}
    return {"url": "", "source": ""}
