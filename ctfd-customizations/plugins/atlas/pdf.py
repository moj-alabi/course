"""
A small PDF writer for reports: A4 landscape, a title, headings, short paragraphs and tables that continue
across pages (the header row is repeated). Uses the PDF's built-in Helvetica, so nothing has to be installed.
Text outside Latin-1 (for example emoji) is replaced with "?".
"""
import zlib
from datetime import datetime, timezone

# Helvetica character widths (1/1000 em) for ASCII 32..126, from the standard AFM metrics.
_W = [278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556, 556, 556, 556,
      556, 556, 556, 556, 278, 278, 584, 584, 584, 556, 1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667,
      556, 833, 722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556, 333, 556,
      556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556, 556, 556, 333, 500, 278, 556, 500, 722,
      500, 500, 500, 334, 260, 334, 584]

PAGE_W, PAGE_H = 842, 595          # A4 landscape, points
MARGIN = 36
NAVY, ORANGE, GREY = (0, 0.07, 0.33), (0.93, 0.40, 0.17), (0.45, 0.45, 0.5)


def text_width(s, size, bold=False):
    w = 0
    for ch in s:
        o = ord(ch)
        w += _W[o - 32] if 32 <= o <= 126 else 556
    return w * size / 1000.0 * (1.05 if bold else 1.0)


def _clean(s):
    s = "" if s is None else str(s)
    s = s.replace("\r", " ").replace("\n", " ").replace("\t", " ")
    return s.encode("latin-1", "replace").decode("latin-1")


def _esc(s):
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def fit(s, width, size, bold=False):
    s = _clean(s)
    if text_width(s, size, bold) <= width:
        return s
    while s and text_width(s + "...", size, bold) > width:
        s = s[:-1]
    return s + "..."


class Report:
    def __init__(self, title, subtitle="", footer="Powered by ShefLabs CTF"):
        self.title, self.subtitle, self.footer = title, subtitle, footer
        self.pages = []
        self._ops = None
        self.y = 0
        self._new_page(first=True)

    # ---------------------------------------------------------------- drawing
    def _new_page(self, first=False):
        self._ops = []
        self.pages.append(self._ops)
        self.y = PAGE_H - MARGIN
        if first:
            self._text(MARGIN, self.y - 18, self.title, 20, True, NAVY)
            self.y -= 26
            if self.subtitle:
                self._text(MARGIN, self.y - 11, self.subtitle, 10, False, GREY)
                self.y -= 16
            self._rect(MARGIN, self.y - 4, PAGE_W - 2 * MARGIN, 2, ORANGE)
            self.y -= 16
        else:
            self._text(MARGIN, self.y - 9, self.title, 9, True, GREY)
            self.y -= 18

    def _text(self, x, y, s, size, bold=False, color=(0, 0, 0)):
        self._ops.append("BT %.3f %.3f %.3f rg /%s %.1f Tf %.2f %.2f Td (%s) Tj ET" % (
            color[0], color[1], color[2], "F2" if bold else "F1", size, x, y, _esc(_clean(s))))

    def _rect(self, x, y, w, h, color):
        self._ops.append("%.3f %.3f %.3f rg %.2f %.2f %.2f %.2f re f" % (color[0], color[1], color[2], x, y, w, h))

    def _need(self, h):
        if self.y - h < MARGIN + 14:
            self._new_page()
            return True
        return False

    # ---------------------------------------------------------------- content
    def heading(self, s):
        self._need(80)                        # never leave a heading alone at the foot of a page
        self.y -= 8
        self._text(MARGIN, self.y - 13, s, 13, True, NAVY)
        self.y -= 20

    def paragraph(self, s, size=9):
        words, line = _clean(s).split(" "), ""
        width = PAGE_W - 2 * MARGIN
        for w in words:
            trial = (line + " " + w).strip()
            if text_width(trial, size) > width and line:
                self._need(size + 4)
                self._text(MARGIN, self.y - size, line, size, False, GREY)
                self.y -= size + 3
                line = w
            else:
                line = trial
        if line:
            self._need(size + 4)
            self._text(MARGIN, self.y - size, line, size, False, GREY)
            self.y -= size + 3
        self.y -= 4

    def table(self, headers, rows, size=7.5, numeric=None):
        """rows: list of lists. Column widths follow the content, capped so wide text is cut with '...'."""
        numeric = set(numeric or [])
        if not rows:
            self.paragraph("No data.")
            return
        width = PAGE_W - 2 * MARGIN
        n = len(headers)
        sample = rows[:300]
        want = []
        for i in range(n):
            longest = max([text_width(_clean(headers[i]), size, True)] +
                          [text_width(_clean(r[i] if i < len(r) else ""), size) for r in sample])
            want.append(min(max(longest + 8, 28), 260))
        scale = width / sum(want) if sum(want) > width else 1.0
        widths = [w * scale for w in want]
        if scale == 1.0:                      # use some spare room, but keep narrow tables narrow
            widths = [min(w * 1.6, w + (width - sum(want)) / n) for w in widths]
        width = sum(widths)
        row_h = size + 5

        def header_row():
            self._rect(MARGIN, self.y - row_h, width, row_h, (1, 0.94, 0.9))
            x = MARGIN
            for i, h in enumerate(headers):
                s = fit(h, widths[i] - 6, size, True)
                tx = x + widths[i] - 3 - text_width(s, size, True) if i in numeric else x + 3
                self._text(tx, self.y - size - 1.5, s, size, True, NAVY)
                x += widths[i]
            self.y -= row_h

        self._need(row_h * 3)
        header_row()
        for k, r in enumerate(rows):
            if self._need(row_h):
                header_row()
            if k % 2:
                self._rect(MARGIN, self.y - row_h, width, row_h, (0.97, 0.97, 0.98))
            x = MARGIN
            for i in range(n):
                s = fit(r[i] if i < len(r) else "", widths[i] - 6, size)
                tx = x + widths[i] - 3 - text_width(s, size) if i in numeric else x + 3
                self._text(tx, self.y - size - 1.5, s, size)
                x += widths[i]
            self.y -= row_h
        self.y -= 8

    # ---------------------------------------------------------------- output
    def output(self):
        objs = []

        def add(body):
            objs.append(body)
            return len(objs)

        catalog = add(None)
        pages_id = add(None)
        f1 = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
        f2 = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")
        kids = []
        total = len(self.pages)
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        for n, ops in enumerate(self.pages, start=1):
            foot = ["BT 0.45 0.45 0.5 rg /F1 7.5 Tf %.2f %.2f Td (%s) Tj ET" % (MARGIN, 20, _esc(_clean(self.footer))),
                    "BT 0.45 0.45 0.5 rg /F1 7.5 Tf %.2f %.2f Td (%s) Tj ET" % (
                        PAGE_W - MARGIN - text_width("Page %d of %d  |  %s" % (n, total, stamp), 7.5), 20,
                        _esc("Page %d of %d  |  %s" % (n, total, stamp)))]
            data = zlib.compress("\n".join(ops + foot).encode("latin-1"))
            content = add(b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(data) + data + b"\nendstream")
            kids.append(add(("<< /Type /Page /Parent %d 0 R /MediaBox [0 0 %d %d] /Contents %d 0 R "
                             "/Resources << /Font << /F1 %d 0 R /F2 %d 0 R >> >> >>" % (
                                 pages_id, PAGE_W, PAGE_H, content, f1, f2)).encode()))
        objs[catalog - 1] = ("<< /Type /Catalog /Pages %d 0 R >>" % pages_id).encode()
        objs[pages_id - 1] = ("<< /Type /Pages /Kids [%s] /Count %d >>" % (
            " ".join("%d 0 R" % k for k in kids), len(kids))).encode()
        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = []
        for i, body in enumerate(objs, start=1):
            offsets.append(len(out))
            out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
        xref = len(out)
        out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
        for off in offsets:
            out += b"%010d 00000 n \n" % off
        info = "<< /Title (%s) /Producer (ShefLabs CTF) >>" % _esc(_clean(self.title))
        out += ("trailer\n<< /Size %d /Root %d 0 R /Info %s >>\nstartxref\n%d\n%%%%EOF\n" % (
            len(objs) + 1, catalog, info, xref)).encode("latin-1")
        return bytes(out)
