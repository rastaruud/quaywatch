"""Tiny QR code generator: byte mode, error correction level M, versions 1-10 (up to 213 bytes) -> SVG.
Standard library only, so the MFA setup page can show a QR code without any extra package."""

# version: (ec codewords per block, [(blocks, data codewords per block), ...])   -- level M
_BLOCKS = {
    1: (10, [(1, 16)]), 2: (16, [(1, 28)]), 3: (26, [(1, 44)]), 4: (18, [(2, 32)]), 5: (24, [(2, 43)]),
    6: (16, [(4, 27)]), 7: (18, [(4, 31)]), 8: (22, [(2, 38), (2, 39)]), 9: (22, [(3, 36), (2, 37)]),
    10: (26, [(4, 43), (1, 44)]),
}
_ALIGN = {1: [], 2: [6, 18], 3: [6, 22], 4: [6, 26], 5: [6, 30], 6: [6, 34], 7: [6, 22, 38], 8: [6, 24, 42],
          9: [6, 26, 46], 10: [6, 28, 50]}
MAX_BYTES = 213

# ---- Reed-Solomon over GF(256), polynomial 0x11D ----
_EXP, _LOG = [0] * 512, [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i], _LOG[_x] = _x, _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]


def _mul(a, b):
    return 0 if a == 0 or b == 0 else _EXP[_LOG[a] + _LOG[b]]


def _rs_generator(n):
    g = [1]
    for i in range(n):
        nxt = [0] * (len(g) + 1)
        for j, c in enumerate(g):
            nxt[j] ^= c
            nxt[j + 1] ^= _mul(c, _EXP[i])
        g = nxt
    return g                                  # highest degree first


def _rs_remainder(data, n):
    gen = _rs_generator(n)
    rem = [0] * n
    for b in data:
        f = b ^ rem[0]
        rem = rem[1:] + [0]
        if f:
            for i in range(n):
                rem[i] ^= _mul(gen[i + 1], f)
    return rem


def _codewords(data, version):
    ec, groups = _BLOCKS[version]
    total_data = sum(n * d for n, d in groups)
    bits = "0100" + format(len(data), "016b" if version >= 10 else "08b") + "".join(format(b, "08b") for b in data)
    bits += "0" * min(4, total_data * 8 - len(bits))
    bits += "0" * (-len(bits) % 8)
    words = [int(bits[i:i + 8], 2) for i in range(0, len(bits), 8)]
    pad = 0xEC
    while len(words) < total_data:
        words.append(pad)
        pad ^= 0xEC ^ 0x11
    blocks, pos = [], 0
    for n, d in groups:
        for _ in range(n):
            blocks.append(words[pos:pos + d])
            pos += d
    ecs = [_rs_remainder(b, ec) for b in blocks]
    out = []
    for i in range(max(len(b) for b in blocks)):
        out += [b[i] for b in blocks if i < len(b)]
    for i in range(ec):
        out += [e[i] for e in ecs]
    return out


def _bch(value, poly, total_bits, data_bits):
    rem = value << (total_bits - data_bits)
    for i in range(total_bits - 1, total_bits - data_bits - 1, -1):
        if rem >> i & 1:
            rem ^= poly << (i - (total_bits - data_bits))
    return rem


class _Matrix:
    def __init__(self, version):
        self.v, self.n = version, 17 + 4 * version
        self.m = [[False] * self.n for _ in range(self.n)]
        self.fn = [[False] * self.n for _ in range(self.n)]     # function-pattern modules (never masked)
        self._patterns()

    def put(self, x, y, dark):
        self.m[y][x] = bool(dark)
        self.fn[y][x] = True

    def _patterns(self):
        n = self.n
        for i in range(n):                                       # timing
            self.put(6, i, i % 2 == 0)
            self.put(i, 6, i % 2 == 0)
        for cx, cy in ((3, 3), (n - 4, 3), (3, n - 4)):          # finders + separators
            for dy in range(-4, 5):
                for dx in range(-4, 5):
                    x, y = cx + dx, cy + dy
                    if 0 <= x < n and 0 <= y < n:
                        d = max(abs(dx), abs(dy))
                        self.put(x, y, d not in (2, 4))
        pos = _ALIGN[self.v]
        for i, ax in enumerate(pos):                             # alignment patterns
            for j, ay in enumerate(pos):
                if (i == 0 and j == 0) or (i == 0 and j == len(pos) - 1) or (i == len(pos) - 1 and j == 0):
                    continue
                for dy in range(-2, 3):
                    for dx in range(-2, 3):
                        self.put(ax + dx, ay + dy, max(abs(dx), abs(dy)) != 1)
        self._format(0)                                          # reserve the format areas
        if self.v >= 7:
            bits = self.v << 12 | _bch(self.v, 0x1F25, 18, 6)
            for i in range(18):
                a, b = n - 11 + i % 3, i // 3
                self.put(a, b, bits >> i & 1)
                self.put(b, a, bits >> i & 1)

    def _format(self, mask):
        n = self.n
        data = (0 << 3) | mask                                   # level M = 00
        bits = (data << 10 | _bch(data, 0x537, 15, 5)) ^ 0x5412
        g = lambda i: bits >> i & 1
        for i in range(0, 6):
            self.put(8, i, g(i))
        self.put(8, 7, g(6)); self.put(8, 8, g(7)); self.put(7, 8, g(8))
        for i in range(9, 15):
            self.put(14 - i, 8, g(i))
        for i in range(0, 8):
            self.put(n - 1 - i, 8, g(i))
        for i in range(8, 15):
            self.put(8, n - 15 + i, g(i))
        self.put(8, n - 8, True)                                 # always-dark module

    def place(self, words):
        bits = [b >> (7 - i) & 1 for b in words for i in range(8)]
        n, k, right = self.n, 0, self.n - 1
        while right >= 1:                                        # two-module wide strips, right to left
            if right == 6:
                right = 5                                        # skip the vertical timing column
            upward = ((right + 1) & 2) == 0
            for vert in range(n):
                for j in range(2):
                    x, y = right - j, (n - 1 - vert if upward else vert)
                    if not self.fn[y][x] and k < len(bits):
                        self.m[y][x] = bool(bits[k])
                        k += 1
            right -= 2

    def masked(self, mask):
        f = (lambda x, y: (x + y) % 2 == 0, lambda x, y: y % 2 == 0, lambda x, y: x % 3 == 0, lambda x, y: (x + y) % 3 == 0,
             lambda x, y: (x // 3 + y // 2) % 2 == 0, lambda x, y: x * y % 2 + x * y % 3 == 0,
             lambda x, y: (x * y % 2 + x * y % 3) % 2 == 0, lambda x, y: ((x + y) % 2 + x * y % 3) % 2 == 0)[mask]
        out = _Matrix.__new__(_Matrix)
        out.v, out.n, out.fn = self.v, self.n, [r[:] for r in self.fn]
        out.m = [[self.m[y][x] ^ (not self.fn[y][x] and f(x, y)) for x in range(self.n)] for y in range(self.n)]
        out._format(mask)
        return out

    def penalty(self):
        n, m, score = self.n, self.m, 0
        for rows in (m, [list(c) for c in zip(*m)]):
            for row in rows:
                run, prev = 0, None
                for c in row:
                    if c == prev:
                        run += 1
                    else:
                        if run >= 5:
                            score += 3 + run - 5
                        run, prev = 1, c
                if run >= 5:
                    score += 3 + run - 5
                s = "".join("1" if c else "0" for c in row)
                score += 40 * (s.count("10111010000") + s.count("00001011101"))
        for y in range(n - 1):
            for x in range(n - 1):
                if m[y][x] == m[y][x + 1] == m[y + 1][x] == m[y + 1][x + 1]:
                    score += 3
        dark = sum(c for r in m for c in r)
        total = n * n
        score += ((abs(dark * 20 - total * 10) + total - 1) // total - 1) * 10
        return score


def encode(text):
    """Return the module matrix (list of rows of bool) for the text."""
    data = text.encode("utf-8")
    if len(data) > MAX_BYTES:
        raise ValueError("text too long for this QR generator")
    for version in range(1, 11):
        ec, groups = _BLOCKS[version]
        cap_bits = sum(n * d for n, d in groups) * 8
        if 4 + (16 if version >= 10 else 8) + 8 * len(data) <= cap_bits:
            break
    mx = _Matrix(version)
    mx.place(_codewords(data, version))
    best = min((mx.masked(k) for k in range(8)), key=lambda c: c.penalty())
    return best.m


def svg(text, border=4, dark="#000", light="#fff"):
    m = encode(text)
    n = len(m)
    path = "".join(f"M{x + border},{y + border}h1v1h-1z" for y, row in enumerate(m) for x, c in enumerate(row) if c)
    s = n + 2 * border
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {s} {s}" shape-rendering="crispEdges" role="img" aria-label="QR code">'
            f'<rect width="{s}" height="{s}" fill="{light}"/><path d="{path}" fill="{dark}"/></svg>')
