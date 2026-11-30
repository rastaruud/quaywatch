"""A tiny DNS client (UDP): ask one chosen server for A, AAAA or CNAME records. Used by the DNS sensor."""
import ipaddress
import random
import socket
import struct
import time

QTYPES = {"A": 1, "CNAME": 5, "AAAA": 28}
RCODES = {1: "format error", 2: "server failure (SERVFAIL)", 3: "name does not exist (NXDOMAIN)", 4: "not implemented", 5: "refused"}


def encode_name(name):
    name = name.strip().rstrip(".")
    if not name or len(name) > 253:
        raise ValueError("invalid name")
    out = b""
    for label in name.encode("idna").split(b"."):
        if not label or len(label) > 63:
            raise ValueError("invalid name")
        out += bytes([len(label)]) + label
    return out + b"\x00"


def build_query(name, qtype="A", txid=None):
    if qtype not in QTYPES:
        raise ValueError("record type must be A, AAAA or CNAME")
    txid = random.randrange(65536) if txid is None else txid
    return struct.pack(">HHHHHH", txid, 0x0100, 1, 0, 0, 0) + encode_name(name) + struct.pack(">HH", QTYPES[qtype], 1)


def read_name(data, off):
    """Domain name at off (with compression pointers) -> (name, offset after it)."""
    labels, end, jumps = [], None, 0
    while True:
        if off >= len(data):
            raise ValueError("truncated answer")
        n = data[off]
        if n == 0:
            off += 1
            break
        if n & 0xC0 == 0xC0:
            if off + 1 >= len(data):
                raise ValueError("truncated answer")
            if end is None:
                end = off + 2
            off = ((n & 0x3F) << 8) | data[off + 1]
            jumps += 1
            if jumps > 20:
                raise ValueError("compression loop")
            continue
        if off + 1 + n > len(data):
            raise ValueError("truncated answer")
        labels.append(data[off + 1:off + 1 + n].decode("ascii", "replace"))
        off += 1 + n
    return ".".join(labels), (end if end is not None else off)


def parse_response(data, txid=None):
    """-> (rcode, [answer strings]). Raises ValueError for packets that are not a valid answer."""
    if len(data) < 12:
        raise ValueError("answer too short")
    rid, flags, qd, an = struct.unpack(">HHHH", data[:8])
    if txid is not None and rid != txid:
        raise ValueError("answer does not match the question")
    if not flags & 0x8000:
        raise ValueError("not an answer")
    off = 12
    for _ in range(qd):
        _, off = read_name(data, off)
        off += 4
    answers = []
    for _ in range(an):
        _, off = read_name(data, off)
        if off + 10 > len(data):
            raise ValueError("truncated answer")
        typ, _cls, _ttl, rdlen = struct.unpack(">HHIH", data[off:off + 10])
        off += 10
        rdata = data[off:off + rdlen]
        if len(rdata) < rdlen:
            raise ValueError("truncated answer")
        if typ == 1 and rdlen == 4:
            answers.append(str(ipaddress.IPv4Address(rdata)))
        elif typ == 28 and rdlen == 16:
            answers.append(str(ipaddress.IPv6Address(rdata)))
        elif typ == 5:
            answers.append(read_name(data, off)[0])
        off += rdlen
    return flags & 0x000F, answers


def query(server, name, qtype="A", timeout=3.0, port=53):
    """Ask `server` (an IP address) -> (rcode, answers, milliseconds). Blocking: run it in a thread."""
    addr = ipaddress.ip_address(server)
    fam = socket.AF_INET6 if addr.version == 6 else socket.AF_INET
    txid = random.randrange(65536)
    pkt = build_query(name, qtype, txid)
    with socket.socket(fam, socket.SOCK_DGRAM) as s:
        s.settimeout(timeout)
        t0 = time.perf_counter()
        s.sendto(pkt, (str(addr), port))
        while True:
            data, src = s.recvfrom(4096)
            if src[0] != str(addr):
                continue
            try:
                rcode, answers = parse_response(data, txid)
            except ValueError:
                if time.perf_counter() - t0 > timeout:
                    raise
                continue                     # stray packet: keep waiting until the timeout
            return rcode, answers, (time.perf_counter() - t0) * 1000
