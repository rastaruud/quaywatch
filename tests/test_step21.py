import asyncio
import socket
import struct
import sys
import types

import pytest

sys.modules.setdefault("httpx", types.ModuleType("httpx"))
from app import dnsq, logsearch, netq  # noqa: E402
from app import sensors  # noqa: E402


def reply(txid, name, answers, rcode=0, compress=True):
    """A DNS answer as a server would send it: answers = [(type, rdata bytes)]."""
    q = dnsq.encode_name(name) + struct.pack(">HH", 1, 1)
    out = struct.pack(">HHHHHH", txid, 0x8180 | rcode, 1, len(answers), 0, 0) + q
    for typ, rdata in answers:
        out += (b"\xc0\x0c" if compress else dnsq.encode_name(name)) + struct.pack(">HHIH", typ, 1, 60, len(rdata)) + rdata
    return out


def test_query_packet_and_a_aaaa_cname_answers():
    pkt = dnsq.build_query("example.com.", "AAAA", txid=7)
    assert pkt[:2] == b"\x00\x07" and pkt.endswith(struct.pack(">HH", 28, 1)) and b"\x07example\x03com\x00" in pkt
    cname = dnsq.encode_name("web.example.com")
    data = reply(7, "example.com", [(5, cname), (1, bytes([10, 0, 0, 5])), (28, bytes(15) + b"\x01")])
    assert dnsq.parse_response(data, 7) == (0, ["web.example.com", "10.0.0.5", "::1"])
    assert dnsq.parse_response(reply(7, "x.test", [], rcode=3), 7) == (3, [])


def test_bad_packets_are_rejected_not_crashing():
    for bad in (b"", b"\x00" * 5, reply(7, "a.b", [(1, b"\x01\x02\x03\x04")])[:-2]):
        with pytest.raises(ValueError):
            dnsq.parse_response(bad, 7)
    with pytest.raises(ValueError):
        dnsq.parse_response(reply(8, "a.b", []), 7)               # other transaction id
    loop = struct.pack(">HHHHHH", 1, 0x8180, 0, 1, 0, 0) + b"\xc0\x0c" + bytes(10)     # pointer to itself
    with pytest.raises(ValueError):
        dnsq.parse_response(loop, 1)
    for n in ("", "a" * 64 + ".com", ".." ):
        with pytest.raises(ValueError):
            dnsq.encode_name(n)
    with pytest.raises(ValueError):
        dnsq.build_query("a.com", "MX")


def test_summarize_quality():
    s = netq.summarize([10, 20, None, 10, 30])
    assert (s["sent"], s["lost"], s["loss"], s["avg"], s["best"], s["worst"]) == (5, 1, 20.0, 17.5, 10, 30)
    assert s["jitter"] == round((10 + 10 + 20) / 3, 1)                     # only successful neighbours count
    allbad = netq.summarize([None, None])
    assert allbad["avg"] is None and allbad["loss"] == 100.0
    assert netq.summarize([5.0])["jitter"] == 0.0


def test_count_matches_levels_and_regex():
    raw = "\n".join(["2026-11-29T10:00:00Z ERROR db timeout", "2026-11-29T10:00:01Z info ok", "2026-11-29T10:00:02Z WARN db slow", "2026-11-29T10:00:03Z error disk"])
    assert logsearch.count_matches(raw, logsearch.make_matcher("db", False)) == (2, "WARN db slow")
    assert logsearch.count_matches(raw, logsearch.make_matcher("db|disk", True), "error") == (2, "error disk")
    assert logsearch.count_matches(raw, logsearch.make_matcher("nothing", False)) == (0, "")


def run(coro):
    return asyncio.run(coro)


def test_dns_check_results(monkeypatch):
    def fake(answers, rcode=0, exc=None):
        def q(server, name, qtype="A", timeout=3.0):
            if exc:
                raise exc
            return rcode, answers, 12.0
        return q
    cfg = {"name": "nas.home", "server": "10.0.0.53"}
    monkeypatch.setattr(sensors.dnsq, "query", fake(["10.0.0.7"]))
    r = run(sensors.check_dns({}, cfg, {}))
    assert (r.status, r.value) == ("up", 12.0) and "10.0.0.7" in r.message
    r = run(sensors.check_dns({}, {**cfg, "expect": "10.0.0.9, 10.0.0.8"}, {}))
    assert r.status == "down" and "expected" in r.message and not r.error
    assert run(sensors.check_dns({}, {**cfg, "expect": "10.0.0.7"}, {})).status == "up"
    monkeypatch.setattr(sensors.dnsq, "query", fake([], rcode=3))
    r = run(sensors.check_dns({}, cfg, {}))
    assert r.status == "down" and "NXDOMAIN" in r.message and not r.error
    monkeypatch.setattr(sensors.dnsq, "query", fake([], rcode=2))
    assert run(sensors.check_dns({}, cfg, {})).error                         # SERVFAIL may be temporary: retry logic
    monkeypatch.setattr(sensors.dnsq, "query", fake([], exc=socket.timeout()))
    r = run(sensors.check_dns({}, cfg, {}))
    assert r.status == "down" and r.error and "no answer" in r.message
    assert run(sensors.check_dns({}, {"name": ""}, {})).status == "down"


def test_dns_system_resolver_localhost():
    r = run(sensors.check_dns({}, {"name": "localhost"}, {}))
    assert r.status == "up" and "127.0.0.1" in r.message


def test_internet_quality_with_a_local_server_and_a_closed_port():
    async def go():
        srv = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0)
        port = srv.sockets[0].getsockname()[1]
        good = await sensors.check_inet_quality({}, {"host": "127.0.0.1", "port": port, "count": 4}, {})
        srv.close()
        await srv.wait_closed()
        bad = await sensors.check_inet_quality({}, {"host": "127.0.0.1", "port": port, "count": 3}, {})
        return good, bad
    good, bad = run(go())
    assert good.status == "up" and good.value is not None and "loss 0 %" in good.message
    assert bad.status == "down" and bad.error and "lost" in bad.message


def test_docker_log_counts_and_states(monkeypatch):
    dk = types.ModuleType("docker")

    class NotFound(Exception):
        pass
    dk.errors = types.SimpleNamespace(NotFound=NotFound)
    monkeypatch.setitem(sys.modules, "docker", dk)

    class C:
        def __init__(self, status, text):
            self.status, self.text = status, text

        def logs(self, **kw):
            assert kw["tail"] == 3000 and "since" in kw
            return self.text.encode()
    text = "2026-11-29T10:00:00Z ERROR db timeout\n2026-11-29T10:00:05Z ok\n2026-11-29T10:00:09Z ERROR db timeout again"
    monkeypatch.setattr(sensors, "get_container", lambda n: C("running", text))
    r = run(sensors.check_docker_log({}, {"container": "x", "pattern": "timeout"}, {}))
    assert (r.status, r.value) == ("up", 2.0) and "timeout again" in r.message and "2 matching lines" in r.message
    assert run(sensors.check_docker_log({}, {"container": "x", "pattern": "nope"}, {})).value == 0.0
    assert run(sensors.check_docker_log({}, {"container": "x", "pattern": "(", "regex": True}, {})).error
    monkeypatch.setattr(sensors, "get_container", lambda n: C("exited", ""))
    assert run(sensors.check_docker_log({}, {"container": "x", "pattern": "a"}, {})).status == "unknown"

    def gone(n):
        raise NotFound()
    monkeypatch.setattr(sensors, "get_container", gone)
    assert run(sensors.check_docker_log({}, {"container": "x", "pattern": "a"}, {})).message == "Container not found"


def test_validation_of_the_new_sensor_types():
    pytest.importorskip("fastapi")
    from fastapi import HTTPException
    from app import main
    dev = {"host": "nas"}
    ok = [("dns", {"name": "example.com"}), ("dns", {"name": "example.com", "server": "10.0.0.53", "rtype": "CNAME"}),
          ("inet_quality", {}), ("inet_quality", {"host": "9.9.9.9", "port": 53, "count": 5, "loss_warn": 0}),
          ("docker_log", {"container": "x", "pattern": "error|fatal", "regex": True, "minutes": 30})]
    for t, c in ok:
        main.validate_sensor(t, c, dev)
    bad = [("dns", {}), ("dns", {"name": "example.com", "server": "pihole.lan"}), ("dns", {"name": "example.com", "rtype": "CNAME"}),
           ("dns", {"name": "example.com", "rtype": "MX"}), ("inet_quality", {"count": 99}), ("inet_quality", {"host": "a b"}),
           ("docker_log", {"container": "x"}), ("docker_log", {"container": "x", "pattern": "(", "regex": True}),
           ("docker_log", {"pattern": "a"}), ("docker_log", {"container": "x", "pattern": "a", "minutes": 5000})]
    for t, c in bad:
        with pytest.raises(HTTPException):
            main.validate_sensor(t, c, dev)
