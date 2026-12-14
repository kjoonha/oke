#!/usr/bin/env python3
"""A terminal snapshot (text with ANSI colors, as `herdr pane read --format ansi` prints it) drawn as SVG, with
optional callouts on top. Used to make the README's figures from live sessions: no screen capture needed.

    python term_svg.py snapshot.ansi out.svg [--callouts callouts.json] [--title "..."] [--cols N] [--rows N]

callouts.json: [{"row": 3, "col": 10, "w": 20, "h": 1, "text": "...", "side": "right"|"left"|"top"|"bottom",
"color": "#hex"}]: a box around those cells, and a label beside them joined by a line.
"""
import argparse
import html
import io
import json
import re
import unicodedata

CW, CH = 8.4, 17.0  # one cell, in px
PAD = 18
FONT = "JetBrains Mono, Cascadia Mono, Consolas, Menlo, DejaVu Sans Mono, monospace"
FG, BG = "#d9d6e3", "#15141b"
BASE16 = ["#2a2733", "#ff6b81", "#7ee08f", "#f4d35e", "#7aa2f7", "#c792ea", "#5ccfe6", "#d9d6e3",
          "#5c5870", "#ff8fa3", "#a6f0b4", "#ffe58a", "#a3c0ff", "#dcb4f5", "#8ae4f2", "#ffffff"]


def xterm(n):
    if n < 16:
        return BASE16[n]
    if n < 232:
        n -= 16
        steps = [0, 95, 135, 175, 215, 255]
        return "#%02x%02x%02x" % (steps[n // 36], steps[(n // 6) % 6], steps[n % 6])
    v = 8 + (n - 232) * 10
    return "#%02x%02x%02x" % (v, v, v)


def width(ch):
    if unicodedata.combining(ch):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


SGR = re.compile(r"\x1b\[([0-9;]*)m")
OTHER = re.compile(r"\x1b\[[0-9;?]*[A-Za-ln-z]|\x1b\][^\x07]*\x07|\x1b[()][A-Z0-9]")


def parse(text):
    """[[(char, fg, bg, bold, dim)]] per line."""
    style = {"fg": None, "bg": None, "bold": False, "dim": False, "rev": False}
    rows = []
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        raw = OTHER.sub("", raw)
        row, pos = [], 0
        for m in list(SGR.finditer(raw)) + [None]:
            end = m.start() if m else len(raw)
            for ch in raw[pos:end]:
                if ch == "\t":
                    ch = " "
                fg, bg = style["fg"], style["bg"]
                if style["rev"]:
                    fg, bg = bg or BG, fg or FG
                row.append((ch, fg, bg, style["bold"], style["dim"]))
            if not m:
                break
            pos = m.end()
            codes = [int(c) if c else 0 for c in m.group(1).split(";")] if m.group(1) else [0]
            i = 0
            while i < len(codes):
                c = codes[i]
                if c == 0:
                    style = {"fg": None, "bg": None, "bold": False, "dim": False, "rev": False}
                elif c == 1:
                    style["bold"] = True
                elif c == 2:
                    style["dim"] = True
                elif c == 22:
                    style["bold"] = style["dim"] = False
                elif c == 7:
                    style["rev"] = True
                elif c == 27:
                    style["rev"] = False
                elif c in (38, 48) and i + 1 < len(codes):
                    key = "fg" if c == 38 else "bg"
                    if codes[i + 1] == 5 and i + 2 < len(codes):
                        style[key] = xterm(codes[i + 2])
                        i += 2
                    elif codes[i + 1] == 2 and i + 4 < len(codes):
                        style[key] = "#%02x%02x%02x" % tuple(codes[i + 2:i + 5])
                        i += 4
                elif c == 39:
                    style["fg"] = None
                elif c == 49:
                    style["bg"] = None
                elif 30 <= c <= 37:
                    style["fg"] = BASE16[c - 30]
                elif 90 <= c <= 97:
                    style["fg"] = BASE16[c - 90 + 8]
                elif 40 <= c <= 47:
                    style["bg"] = BASE16[c - 40]
                elif 100 <= c <= 107:
                    style["bg"] = BASE16[c - 100 + 8]
                i += 1
        rows.append(row)
    while rows and not "".join(c[0] for c in rows[-1]).strip():
        rows.pop()
    return rows


def render(rows, cols=None, nrows=None, callouts=(), title=None, margin_right=0, margin_left=0):
    cols = cols or max((sum(width(c[0]) for c in r) for r in rows), default=80)
    nrows = nrows or len(rows)
    top = PAD + (30 if title else 0)
    left = PAD + margin_left
    W = left + cols * CW + PAD + margin_right
    H = top + nrows * CH + PAD
    out = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d">' % (W, H, W, H),
           '<defs><filter id="sh" x="-5%%" y="-5%%" width="110%%" height="120%%"><feDropShadow dx="0" dy="6" '
           'stdDeviation="8" flood-color="#000" flood-opacity="0.35"/></filter></defs>',
           '<rect x="%g" y="%g" width="%g" height="%g" rx="10" fill="%s" filter="url(#sh)"/>'
           % (margin_left + 4, 4, cols * CW + 2 * PAD - 8, H - 8, BG)]
    if title:
        out.append('<g transform="translate(%g,%g)">' % (margin_left + 22, 20))
        for i, col in enumerate(("#ff5f57", "#febc2e", "#28c840")):
            out.append('<circle cx="%d" cy="0" r="5.5" fill="%s"/>' % (i * 18, col))
        out.append('</g><text x="%g" y="24" fill="#8f8aa3" font-family="%s" font-size="12.5" text-anchor="middle">%s</text>'
                   % (margin_left + (cols * CW + 2 * PAD) / 2, FONT, html.escape(title)))
    out.append('<g font-family="%s" font-size="13.6">' % FONT)
    for y, row in enumerate(rows[:nrows]):
        x = 0
        runs = []  # (col, cells, text, fg, bg, bold, dim)
        for ch, fg, bg, bold, dim in row:
            w = width(ch)
            if w == 0:
                if runs:
                    runs[-1][2] += ch
                continue
            if x >= cols:
                break
            key = (fg, bg, bold, dim)
            if runs and runs[-1][6] == key and w == 1 and runs[-1][7] == 1:
                runs[-1][1] += 1
                runs[-1][2] += ch
            else:
                runs.append([x, w, ch, fg, bg, bold, key, w])
            x += w
        ty = top + y * CH
        for col, cells, text, fg, bg, bold, key, w in runs:
            if bg and bg != BG:
                out.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s"/>'
                           % (left + col * CW, ty, cells * CW + 0.6, CH + 0.4, bg))
        for col, cells, text, fg, bg, bold, key, w in runs:
            if not text.strip():
                continue
            attrs = ' fill="%s"' % (fg or FG)
            if bold:
                attrs += ' font-weight="700"'
            if key[3]:
                attrs += ' opacity="0.6"'
            out.append('<text x="%.1f" y="%.1f"%s textLength="%.1f" lengthAdjust="spacingAndGlyphs" '
                       'xml:space="preserve">%s</text>' % (left + col * CW, ty + CH * 0.78, attrs, cells * CW,
                                                           html.escape(text)))
    out.append('</g>')
    for c in callouts:
        out.append(callout(c, left, top, cols, W))
    out.append('</svg>')
    return "\n".join(out)


def callout(c, left, top, cols, W):
    color = c.get("color", "#ffcf5c")
    x, y = left + c["col"] * CW - 3, top + c["row"] * CH - 2
    w, h = c.get("w", 10) * CW + 6, c.get("h", 1) * CH + 4
    side = c.get("side", "right")
    lines = c["text"].split("\n")
    lw = max(sum(12.6 if width(ch) == 2 else 7.2 for ch in l) for l in lines) + 26
    lh = len(lines) * 17 + 14
    if side == "right":
        lx, ly = c.get("lx", left + cols * CW + 40), y + h / 2 - lh / 2 + c.get("dy", 0)
        ax, ay, bx, by = x + w, y + h / 2, lx, ly + lh / 2
    elif side == "left":
        lx, ly = c.get("lx", 12), y + h / 2 - lh / 2 + c.get("dy", 0)
        ax, ay, bx, by = x, y + h / 2, lx + lw, ly + lh / 2
    elif side == "top":
        lx, ly = x + c.get("dx", 0), y - lh - 22
        ax, ay, bx, by = x + w / 2, y, lx + lw / 2, ly + lh
    else:
        lx, ly = x + c.get("dx", 0), y + h + 22
        ax, ay, bx, by = x + w / 2, y + h, lx + lw / 2, ly
    g = ['<g>',
         '<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="5" fill="none" stroke="%s" stroke-width="2.2"/>'
         % (x, y, w, h, color),
         '<path d="M%.1f %.1f L%.1f %.1f" stroke="%s" stroke-width="1.8" stroke-dasharray="4 3"/>' % (ax, ay, bx, by, color),
         '<circle cx="%.1f" cy="%.1f" r="3.5" fill="%s"/>' % (ax, ay, color),
         '<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="9" fill="%s"/>' % (lx, ly, lw, lh, color)]
    if c.get("badge"):
        g.append('<circle cx="%.1f" cy="%.1f" r="11" fill="#15141b"/>' % (lx, ly))
        g.append('<text x="%.1f" y="%.1f" fill="%s" font-family="Inter, Segoe UI, Helvetica, Arial, sans-serif" '
                 'font-size="13" font-weight="800" text-anchor="middle">%s</text>' % (lx, ly + 4.5, color, c["badge"]))
    for i, l in enumerate(lines):
        g.append('<text x="%.1f" y="%.1f" fill="#15141b" font-family="Inter, Segoe UI, Helvetica, Arial, sans-serif" '
                 'font-size="13" font-weight="%d">%s</text>' % (lx + 13, ly + 22 + i * 17, 700 if i == 0 else 500,
                                                                html.escape(l)))
    g.append('</g>')
    return "\n".join(g)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("snapshot")
    ap.add_argument("out")
    ap.add_argument("--callouts")
    ap.add_argument("--title")
    ap.add_argument("--cols", type=int)
    ap.add_argument("--rows", type=int)
    ap.add_argument("--first-row", type=int, default=0)
    ap.add_argument("--first-col", type=int, default=0)
    ap.add_argument("--margin-right", type=int, default=0)
    ap.add_argument("--margin-left", type=int, default=0)
    a = ap.parse_args(argv)
    rows = parse(io.open(a.snapshot, encoding="utf-8", errors="replace").read())[a.first_row:]
    if a.first_col:
        cut = []
        for r in rows:
            x, keep = 0, []
            for cell in r:
                if x >= a.first_col:
                    keep.append(cell)
                x += width(cell[0])
            cut.append(keep)
        rows = cut
    calls = json.load(io.open(a.callouts, encoding="utf-8")) if a.callouts else []
    svg = render(rows, a.cols, a.rows, calls, a.title, a.margin_right, a.margin_left)
    io.open(a.out, "w", encoding="utf-8", newline="\n").write(svg)
    print("wrote %s" % a.out)


if __name__ == "__main__":
    main()
