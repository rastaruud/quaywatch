from app import containercfg

OLD_ID = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"


def test_container_network_mode_drops_the_host_name():          # qbittorrent behind a VPN container
    body = {"Hostname": "0123456789ab", "Domainname": "x", "Image": "a", "HostConfig": {"NetworkMode": "container:gluetun"}}
    out = containercfg.adapt(body, OLD_ID)
    assert "Hostname" not in out and "Domainname" not in out and out["Image"] == "a"


def test_host_network_mode_drops_the_host_name():
    body = {"Hostname": "mybox", "HostConfig": {"NetworkMode": "host"}}
    assert "Hostname" not in containercfg.adapt(body, OLD_ID)


def test_default_host_name_is_dropped_so_the_new_container_gets_its_own():
    body = {"Hostname": OLD_ID[:12], "HostConfig": {"NetworkMode": "bridge"}}
    assert "Hostname" not in containercfg.adapt(body, OLD_ID)


def test_a_host_name_you_set_yourself_is_kept():
    body = {"Hostname": "qbit", "HostConfig": {"NetworkMode": "proxy"}}
    assert containercfg.adapt(body, OLD_ID)["Hostname"] == "qbit"


def test_missing_host_config_does_not_crash():
    assert containercfg.adapt({"Image": "a"}, OLD_ID) == {"Image": "a"}
    assert containercfg.shares_network(None) is False
