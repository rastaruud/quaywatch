"""Settings that must not be copied 1:1 when a container is recreated (no web framework in here, so it is easy to test)."""


def shares_network(host_cfg):
    """True when the container uses another container's network (VPN setups: network_mode: container:gluetun) or the host's."""
    mode = str((host_cfg or {}).get("NetworkMode") or "")
    return mode == "host" or mode.startswith("container:")


def adapt(body, old_id):
    """Change the copied container config 'body' (Docker's Config plus HostConfig) so Docker accepts it again.

    * With network_mode host or container:<name> Docker refuses a host name ("conflicting options: hostname and the
      network mode"), so host name and domain name are dropped.
    * A host name that is just the old container's id (the default) would give the new container the OLD id as its
      name, so it is dropped as well and the new container gets its own.
    """
    host_cfg = body.get("HostConfig") or {}
    if shares_network(host_cfg):
        body.pop("Hostname", None)
        body.pop("Domainname", None)
        body.pop("MacAddress", None)
        body.pop("ExposedPorts", None)
    elif body.get("Hostname") and str(old_id).startswith(body["Hostname"]):
        body.pop("Hostname", None)
    return body
