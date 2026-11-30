"""A very small PDF writer (text and tables, standard Helvetica, A4) - standard library only."""
import zlib

W, H, M = 595.28, 841.89, 40.0
W_DIGIT, W_DEFAULT = 0.556, 0.52
CW = {" ": .278, ".": .278, ",": .278, ":": .278, "-": .333, "%": .889, "(": .333, ")": .333, "/": .278, "i": .222, "l": .222, "j": .222, "t": .278, "f": .278,
      "r": .333, "m": .833, "w": .722, "W": .944, "M": .833, "I": .278, "–": .556}


def text_width(s, size):
    return sum(CW.get(c, W_DIGIT if c.isdigit() else W_DEFAULT) for c in s) * size


def fit(s, width, size):
    """Cut a text so that it fits the width, with an ellipsis."""
    s = str(s)
    if text_width(s, size) <= width:
        return s
    while s and text_width(s + "...", size) > width:
        s = s[:-1]
    return s + "..."


def _enc(s):
    b = str(s).replace("–", "-").replace("’", "'").replace("“", '"').replace("”", '"').encode("cp1252", "replace")
    return b.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def build(title, subtitle, headers, rows, widths, align=None, footer="", lines=()):
    """-> bytes of a PDF: a title, optional lines of text, then a table that continues on further pages (header repeated)."""
    align = align or ["l"] * len(headers)
    pages, cur = [], []
    y = [H - M]

    def new_page():
        nonlocal cur
        if cur:
            pages.append(cur)
        cur = []
        y[0] = H - M

    def text(x, yy, s, size=9, bold=False, right=False, gray=False):
        t = _enc(s)
        if right:
            x -= text_width(str(s), size)
        cur.append(b"%s BT /%s %g Tf %g %g Td (%s) Tj ET" % (b"0.4 g" if gray else b"0 g", b"F2" if bold else b"F1", size, x, yy, t))

    new_page()
    text(M, y[0] - 14, title, 16, bold=True)
    y[0] -= 34
    if subtitle:
        text(M, y[0], subtitle, 10, gray=True)
        y[0] -= 18
    for ln in lines:
        text(M, y[0], fit(ln, W - 2 * M, 10), 10)
        y[0] -= 15
    y[0] -= 8

    def head():
        x = M
        for h, w, a in zip(headers, widths, align):
            text(x + (w - 4 if a == "r" else 0), y[0], fit(h, w - 6, 9), 9, bold=True, right=a == "r")
            x += w
        cur.append(b"0.6 G %g %g m %g %g l S" % (M, y[0] - 4, M + sum(widths), y[0] - 4))
        y[0] -= 17

    head()
    for r in rows:
        if y[0] < M + 30:
            new_page()
            head()
        x = M
        for v, w, a in zip(r, widths, align):
            text(x + (w - 4 if a == "r" else 0), y[0], fit(v, w - 6, 9), 9, right=a == "r")
            x += w
        y[0] -= 14
    if cur:
        pages.append(cur)
    n = len(pages)
    for i, p in enumerate(pages, 1):
        p.append(b"0.4 g BT /F1 8 Tf %g 24 Td (%s) Tj ET" % (M, _enc(footer)))
        p.append(b"0.4 g BT /F1 8 Tf %g 24 Td (%s) Tj ET" % (W - M - text_width("Page %d of %d" % (i, n), 8), _enc("Page %d of %d" % (i, n))))

    objs = []                      # object number = index + 1
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    kids = " ".join("%d 0 R" % (5 + 2 * i) for i in range(n))
    objs.append(("<< /Type /Pages /Kids [%s] /Count %d >>" % (kids, n)).encode())
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")
    for i, p in enumerate(pages):
        data = zlib.compress(b"\n".join(p))
        objs.append(("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %g %g] /Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents %d 0 R >>"
                     % (W, H, 6 + 2 * i)).encode())
        objs.append(b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(data) + data + b"\nendstream")
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offs = []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    for o in offs:
        out += b"%010d 00000 n \n" % o
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return bytes(out)
