"""Writes 2026-12-19-board-redesign.html: the board as a real terminal draws it, cell by cell.

Every mock is an 80-column grid of cells (a glyph, a foreground, a background), as Claude Code's terminal draws a
mod's Pane: Text is colored cells, a Button is `[ label ]`, a Box border is box-drawing glyphs, a Raster is half
blocks. No emoji (a terminal font may lack them). The terminal is Windows Terminal's default (Campbell) scheme.
Run: python docs/reports/make_board_report.py
"""
import html
import os

W = 80
HERE = os.path.dirname(os.path.abspath(__file__))

# the terminal: Windows Terminal "Campbell", and a light one for the light theme
TERM_DARK = {"bg": "#0c0c0c", "fg": "#cccccc"}
TERM_LIGHT = {"bg": "#ffffff", "fg": "#1f1f1f"}

# board.tsx today
INK = {"white": "#f4f1ff", "dim": "#8c88a3", "accent": "#ff7edb", "yellow": "#fede5d", "red": "#fe4450",
       "green": "#72f1b8"}

# the cat's small frame (hooks/band.ts) and colors
CAT = ['c...c', 'ccccc', 'ckckc', 'ccmcc']
CAT_PAL = {'c': '#f4a259', 'k': '#241838', 'm': '#ff7aa8'}

THEMES = {
    "default": dict(desc="Today's board colors (synthwave family) as they are. Only the names are tidied up.", term=TERM_DARK,
                    name=INK["white"], dim=INK["dim"], busy=INK["green"], wait=INK["yellow"], stop=INK["red"],
                    idle=INK["dim"], accent=INK["accent"], said=INK["accent"], ok=INK["green"],
                    section=INK["dim"], border=INK["dim"], chip_fg="#15141b", chip_on="#c9b8ff", chip_off="#3a3354",
                    chip_off_fg="#c9c3e0", go=INK["accent"], mascot=True, inverse=False),
    "claude": dict(desc="A single orange accent color, the same as Claude Code. The rest is calm, close to the terminal defaults.", term=TERM_DARK,
                   name="#ffffff", dim="#8a8a8a", busy="#4eba65", wait="#e5c07b", stop="#e06c75", idle="#8a8a8a",
                   accent="#d97757", said="#d97757", ok="#4eba65", section="#d97757", border="#5a5a5a",
                   chip_fg="#1a1a1a", chip_on="#d97757", chip_off="#3a3a3a", chip_off_fg="#bbbbbb", go="#d97757",
                   mascot=True, inverse=False),
    "mascot": dict(desc="Uses the band_mascot color as the accent: red for rocket, green for slime. Shown below is slime.",
                   term=TERM_DARK, name="#ffffff", dim="#8a8a8a", busy="#7fd36b", wait="#e5c07b", stop="#e06c75",
                   idle="#8a8a8a", accent="#7fd36b", said="#7fd36b", ok="#7fd36b", section="#7fd36b",
                   border="#3f6b38", chip_fg="#10200c", chip_on="#7fd36b", chip_off="#2e3a2b", chip_off_fg="#b8c9b3",
                   go="#7fd36b", mascot="slime", inverse=False),
    "plain": dict(desc="No color, only bold, dim and inverse. Looks the same in any terminal with any color settings (the default under NO_COLOR).",
                  term=TERM_DARK, name="#cccccc", dim="#767676", busy="#cccccc", wait="#cccccc", stop="#cccccc",
                  idle="#767676", accent="#cccccc", said="#cccccc", ok="#cccccc", section="#cccccc", border="#767676",
                  chip_fg="#0c0c0c", chip_on="#cccccc", chip_off=None, chip_off_fg="#767676", go="#cccccc",
                  mascot=False, inverse=True),
    "light": dict(desc="For terminals with a light background. The same structure in darker colors.", term=TERM_LIGHT, name="#1f1f1f", dim="#6e6e6e",
                  busy="#1a7f37", wait="#9a6700", stop="#cf222e", idle="#6e6e6e", accent="#8250df", said="#8250df",
                  ok="#1a7f37", section="#8250df", border="#b0b0b0", chip_fg="#ffffff", chip_on="#8250df",
                  chip_off="#e6e6e6", chip_off_fg="#555555", go="#8250df", mascot=True, inverse=False),
}
SLIME = ['.ccc.', 'ckckc', 'ccccc', 'ccccc']


class Grid:
    """Rows of cells: (glyph, fg, bg, bold) or ('▀', top, bottom, 'raster')."""

    def __init__(self, term):
        self.term = term
        self.rows = []

    def line(self, *segs):
        row = []
        for s in segs:
            if isinstance(s, list):  # raster cells
                row.extend(s)
                continue
            text, fg, bg, bold = (s + (None, None, False))[:4] if isinstance(s, tuple) else (s, None, None, False)
            row.extend((ch, fg, bg, bold) for ch in text)
        self.rows.append(row[:W])
        return self

    def html(self):
        out = []
        for row in self.rows:
            row = row + [(" ", None, None, False)] * (W - len(row))
            spans = []
            for ch, fg, bg, bold in row:
                if bold == "raster":
                    spans.append('<i style="background:linear-gradient(%s 50%%,%s 50%%)"></i>'
                                 % (fg or self.term["bg"], bg or self.term["bg"]))
                    continue
                st = "color:%s;" % (fg or self.term["fg"])
                if bg:
                    st += "background:%s;" % bg
                if bold:
                    st += "font-weight:700;"
                spans.append('<span style="%s">%s</span>' % (st, html.escape(ch)))
            out.append('<div class="r">%s</div>' % "".join(spans))
        return ('<div class="term" style="background:%s;color:%s">%s</div>'
                % (self.term["bg"], self.term["fg"], "".join(out)))


def wrap(text, width):
    lines, cur = [], ""
    for word in text.split():
        if cur and len(cur) + 1 + len(word) > width:
            lines.append(cur)
            cur = word
        else:
            cur = (cur + " " + word).strip()
    return lines + ([cur] if cur else [])


def raster(frame, pal, body=None):
    """Half-block cells of a frame: two pixel rows a cell."""
    cells = []
    rows = len(frame) // 2
    out = []
    for r in range(rows):
        line = []
        for c in range(len(frame[0])):
            def col(ch):
                return None if ch == '.' else (body if ch == 'c' and body else pal.get(ch))
            line.append(("▀", col(frame[2 * r][c]), col(frame[2 * r + 1][c]), "raster"))
        out.append(line)
    return out


B = lambda label: ("[ %s ]" % label, None, None, False)  # a Button as the terminal draws it

SESSIONS = {
    "bump-deps": dict(state="idle", msg="Bumped 14 packages. pytest and the type check both pass. Two majors "
                      "(pydantic 2, httpx 0.28) needed code changes, listed in CHANGES.md. Merge locally, push "
                      "and open a PR, or leave it as it is?", line="push and open a PR, or leave it as it is?",
                      answer=False, ship=False),
    "csv-export": dict(state="waiting", waiting="permission prompt",
                       msg="I need the csv library to stream rows. Installing csv-stringify; it has no dependencies.",
                       held="Bash wants permission", said="Stream it, the reports can be large.",
                       answer=True, ship=False),
    "login-fix": dict(state="busy", msg="Wrote the failing test for the 30s timeout. Now fixing the refresh race "
                      "in auth/session.py.", said="Approved. Go ahead with the plan.", answer=True, ship=False),
}


# ------------------------------------------------------------------ today
def board_now(names=("bump-deps", "csv-export", "login-fix")):
    g = Grid(TERM_DARK)
    g.line(" ", ("orchestrator watching", INK["green"]), ("  new: ", INK["dim"]), B("auto-answer off"),
           B("auto-ship off"))
    states = {"busy": INK["green"], "waiting": INK["yellow"], "stopped": INK["red"], "idle": INK["dim"]}
    for n in names:
        s = SESSIONS[n]
        g.line("")
        g.line(" ", (n, INK["white"], None, True),
               ("  %s%s" % (s["state"], " (%s)" % s["waiting"] if s.get("waiting") else ""), states[s["state"]]))
        for i, l in enumerate(wrap(s["msg"], 68)):
            g.line(" ", (l.ljust(70), INK["dim"]), *([B("fold")] if i == 0 else []))
        if s.get("held"):
            g.line(" ", ("held: " + s["held"], INK["yellow"]))
        if s.get("said"):
            g.line(" ", ("orchestrator: " + s["said"], INK["accent"]))
        g.line(" ", B("auto-answer %s" % ("on" if s["answer"] else "off")),
               B("auto-ship %s" % ("on" if s["ship"] else "off")), B("go to session"))
    return g


# --------------------------------------------------------------- proposed
def boxed(g, T, rows, title):
    """A round-bordered Box around `rows` (each a list of segments)."""
    bc = T["border"]
    g.line(("╭─ ", bc), (title, T["name"], None, True), (" " + "─" * (W - 5 - len(title)) + "╮", bc))
    for segs in rows:
        n = sum(len(s) if isinstance(s, list) else len(s[0] if isinstance(s, tuple) else s) for s in segs)
        g.line(("│ ", bc), *segs, (" " * max(0, W - 4 - n), None), (" │", bc))
    g.line(("╰" + "─" * (W - 2) + "╯", bc))
    return g


def chip(T, label, on):
    if T["inverse"]:
        return (" %s " % label, T["term"]["bg"], T["chip_on"], True) if on else ("(%s)" % label, T["chip_off_fg"])
    return (" %s " % label, T["chip_fg"] if on else T["chip_off_fg"], T["chip_on"] if on else T["chip_off"], on)


def switch_chips(T, s, width=15):
    if not s["answer"] and not s["ship"]:
        segs = [chip(T, "yours", False)]
    else:
        segs = [chip(T, w, True) for w in ("answer", "ship") if s[w]]
    used = sum(len(x[0]) for x in segs) + len(segs) - 1
    out = []
    for i, x in enumerate(segs):
        out += [x] + ([(" ", None)] if i < len(segs) - 1 else [])
    return out + [(" " * max(1, width - used), None)]


def dot(T, kind):
    if T["inverse"]:
        return {"you": ("!", T["name"], None, True), "orch": ("~", T["name"]), "busy": ("*", T["name"]),
                "done": ("-", T["dim"])}[kind]
    return {"you": ("●", T["wait"]), "orch": ("●", T["accent"]), "busy": ("●", T["busy"]), "done": ("○", T["dim"])}[kind]


INNER = W - 4  # inside the border and its one-cell padding
LEFT = 28  # dot, name, switch cells


def fit(text, width):
    return text if len(text) <= width else text[:width - 1] + "…"


def srow(T, kind, name, s, text, color, button):
    """A session's first line on fixed columns: dot, name, switch cells, text, one button at the right edge."""
    left = [dot(T, kind), (" ", None), (name.ljust(11), T["name"], None, True)] + switch_chips(T, s)
    tw = INNER - LEFT - len(button) - 5
    return left + [(fit(text, tw).ljust(tw), color), (" ", None), B(button)]


def sub(segs):
    return [(" " * LEFT, None)] + segs


def board_new(T, expanded=None):
    g = Grid(T["term"])
    rows = []
    if T["mascot"]:
        m = raster(SLIME if T["mascot"] == "slime" else CAT, CAT_PAL, "#7fd36b" if T["mascot"] == "slime" else None)
    else:
        m = [[(" " * 5, None)], [(" " * 5, None)]]
    watch = (" watching ", T["term"]["bg"], T["name"], True) if T["inverse"] else (" watching ", T["chip_fg"], T["busy"], True)
    rows.append(m[0] + [(" ", None), watch, ("  1 needs you · 1 for orchestrator · 1 working", T["dim"])])
    rows.append(m[1] + [(" " * (INNER - 5 - 16), None), B("new: off/off")])
    rows.append([])
    rows.append([("NEEDS YOU", T["section"], None, True)])
    rows.append(srow(T, "you", "bump-deps", SESSIONS["bump-deps"], "Merge locally, open a PR, or leave it?", T["name"], "go"))
    rows.append([])
    rows.append([("FOR THE ORCHESTRATOR", T["section"], None, True)])
    rows.append(srow(T, "orch", "csv-export", SESSIONS["csv-export"], "? Bash: npm install csv-stringify", T["wait"], ">"))
    rows.append(sub([("-> orchestrator is answering", T["dim"])]))
    rows.append([])
    rows.append([("WORKING", T["section"], None, True)])
    open_ = expanded == "login-fix"
    rows.append(srow(T, "busy", "login-fix", SESSIONS["login-fix"], "fixing the refresh race in auth/session.py",
                     T["dim"], "v" if open_ else ">"))
    if open_:
        for l in wrap(SESSIONS["login-fix"]["msg"], INNER - 6):
            rows.append([("  │ ", T["border"]), (l, T["name"])])
        rows.append([("  │ ", T["border"]), ("ok ", T["ok"], None, True), ('"Approved. Go ahead with the plan."', T["said"]),
                     (" · 4m ago", T["dim"])])
        rows.append([("  └ ", T["border"]), B("auto-answer on"), (" ", None), B("auto-ship off"), (" ", None),
                     B("go to session")])
    else:
        rows.append(sub([("ok ", T["ok"], None, True), ('"Approved. Go ahead with the plan." · 4m ago', T["dim"])]))
    return boxed(g, T, rows, "OKe")


# ------------------------------------------------------------ small pairs
def pair_now(lines):
    g = Grid(TERM_DARK)
    for segs in lines:
        g.line(*segs)
    return g


T0 = THEMES["default"]

now_row = pair_now([
    [" ", ("login-fix", INK["white"], None, True), ("  busy", INK["green"])],
    [" ", ("Wrote the failing test for the 30s timeout. Now fixing the".ljust(70), INK["dim"]), B("fold")],
    [" ", ("refresh race in auth/session.py.", INK["dim"])],
    [" ", ("orchestrator: Approved. Go ahead with the plan.", INK["accent"])],
    [" ", B("auto-answer on"), B("auto-ship off"), B("go to session")],
])
now_held = pair_now([
    [" ", ("held: Bash wants permission", INK["yellow"])],
    [" ", ("orchestrator: Stream it, the reports can be large.", INK["accent"])],
])
now_head = pair_now([[" ", ("orchestrator watching", INK["green"]), ("  new: ", INK["dim"]), B("auto-answer off"),
                      B("auto-ship off")]])
now_empty = pair_now([[" ", ("orchestrator watching", INK["green"]), ("  new: ", INK["dim"]), B("auto-answer off"),
                       B("auto-ship off")], [" ", ("No work sessions.", INK["dim"])]])


def new_lines(T, lines):
    g = Grid(T["term"])
    for segs in lines:
        g.line(*segs)
    return g


new_held = new_lines(T0, [
    [" ", ("? ", T0["wait"], None, True), ("Bash: npm install csv-stringify", T0["wait"]), ("  -> orchestrator is answering", T0["dim"])],
    [" ", ("? ", T0["wait"], None, True), ("Bash: npm install csv-stringify", T0["wait"]), ("  -> ", T0["dim"]), ("ok allowed", T0["ok"])],
    [" ", ("ok ", T0["ok"], None, True), ('"Stream it, the reports can be large."', T0["said"]), (" · 3m ago", T0["dim"])],
])
new_chips = new_lines(T0, [
    [" "] + switch_chips(T0, dict(answer=True, ship=False)) + [("orchestrator answers; you ship", T0["dim"])],
    [" "] + switch_chips(T0, dict(answer=True, ship=True)) + [("orchestrator does it all", T0["dim"])],
    [" "] + switch_chips(T0, dict(answer=False, ship=False)) + [("you answer it yourself", T0["dim"])],
])
new_head = new_lines(T0, [
    raster(CAT, CAT_PAL)[0] + [(" ", None), (" watching ", T0["chip_fg"], T0["busy"], True),
                               ("  1 needs you · 1 for orchestrator · 1 working", T0["dim"])],
    raster(CAT, CAT_PAL)[1] + [(" " * 52, None), B("new: off/off")],
    [("", None)],
    [(" new sessions start with:  ", T0["dim"]), B("auto-answer: off"), (" ", None), B("auto-ship: off")],
])
new_empty = new_lines(T0, [
    [(" No work sessions yet.", T0["dim"])],
    [(" Tell the orchestrator a job, or type ", T0["dim"]), ("/oke:adopt <name>", T0["accent"]), (" in a session.", T0["dim"])],
])


def H(g):
    return g.html()


themes_html = "".join(
    '<h3><code>"theme": "%s"</code></h3><p class="why">%s</p>%s' % (k, T["desc"], H(board_new(T)))
    for k, T in THEMES.items())

page = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>OKe board polish: today and proposed</title>
<meta name="claude:search" content="A proposal for polishing the OKe board (/oke:board). It compares the current board with the proposed one in a real terminal (80 columns, Windows Terminal default colors, buttons as [ label ], borders as line characters) and shows mockups (default, claude, mascot, plain, light) of changing the board colors with a single theme setting.">
<style>
:root{color-scheme:light dark;--bg:light-dark(#eceaf2,#121019);--card:light-dark(#fff,#1b1824);--ink:light-dark(#15121d,#ece9f5);--mute:light-dark(#5d5872,#a39dba);--rule:light-dark(#d4d0e0,#322c44);--soft:light-dark(#f3eefe,#241d36)}
*{box-sizing:border-box;min-width:0}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.7 -apple-system,BlinkMacSystemFont,"Segoe UI","Malgun Gothic","Noto Sans KR",sans-serif;word-break:keep-all}
main{max-width:1000px;margin:0 auto;padding:44px 24px 80px}
h1{font-size:32px;line-height:1.25;margin:0 0 8px}h2{font-size:23px;margin:52px 0 10px;padding-top:8px;border-top:1px solid var(--rule)}
h3{font-size:17px;margin:26px 0 6px}.lede{color:var(--mute);font-size:17px}
.tldr{background:var(--soft);border-left:4px solid #8a76d8;border-radius:10px;padding:16px 20px}
.tldr ol{margin:6px 0 0;padding-left:22px}
.lab{font-size:13px;font-weight:700;letter-spacing:.06em;margin:16px 0 4px}.now{color:#e5484d}.new{color:#2fb171}
.why{color:var(--mute);font-size:15px;margin:6px 0 0}
table{border-collapse:collapse;width:100%%;margin:12px 0;font-size:15px}
th,td{border-bottom:1px solid var(--rule);padding:8px 10px;text-align:left;vertical-align:top}
th{font-size:13px;color:var(--mute)}
code{font-family:"Cascadia Mono",Consolas,ui-monospace,monospace;font-size:.9em;background:var(--soft);padding:.1em .35em;border-radius:5px}
.term{display:inline-block;max-width:100%%;overflow-x:auto;padding:8px 10px;border-radius:4px;border:1px solid #333;
  font:14px/1.25 "Cascadia Mono","Cascadia Code",Consolas,"D2Coding",monospace}
.term .r{white-space:pre;height:1.25em}.term .r>*{display:inline-block;width:1ch;height:1.25em;vertical-align:top;font-style:normal}
</style></head><body><main>
<h1>OKe board polish: today and proposed</h1>
<p class="lede">Every picture of the board is exactly what a real terminal draws: 80 columns, Windows Terminal default colors (Campbell), the Cascadia Mono font. Buttons look the way Claude Code draws them in a terminal (<code>[ label ]</code>), borders are line characters, and the mascot is half blocks, as in the band. No emoji: if the terminal font lacks one, the line shifts.</p>
<div class="tldr"><b>Summary.</b> Turn the board into a list that answers "what is waiting for me right now?" at a glance, and let a single <code>theme</code> setting choose the colors.
<ol><li>One session = two lines (status line + latest exchange). The full message only when expanded.</li>
<li>Sessions waiting for me go on top. Ordered by what there is to do, not by name.</li>
<li><code>held:</code> and <code>orchestrator:</code> become one "question → answer" line. For permission questions, the command too.</li>
<li>Instead of four buttons per session, one colored cell (answer / ship / yours) and one button.</li>
<li><code>~/.oke/config.json</code>’s <code>"theme"</code>: default, claude, mascot, plain, light.</li></ol></div>

<h2>1. At a glance: the same three sessions, today and proposed</h2>
<p>The three sessions: <b>bump-deps</b> (finished and waiting for my answer, switches off), <b>csv-export</b> (a permission request held for the orchestrator), <b>login-fix</b> (working).</p>
<p class="lab now">Today (hooks/board.tsx as is)</p>%(now)s
<p class="why">25 lines. Each session has the full message, a fold button, two switch buttons and a go button. The order is by name, so bump-deps, which is waiting for my answer, is on top only by chance. csv-export’s <code>held: Bash wants permission</code> does not say which command, and the <code>orchestrator:</code> right below it is an old answer that has nothing to do with that permission.</p>
<p class="lab new">Proposed (theme: default)</p>%(new)s
<p class="why">17 lines, two per session. Reading just the group headings shows what there is to do. Expanded view (login-fix pressed):</p>
%(newx)s

<h2>2. One by one</h2>
<h3>P1. One session = two lines, full text when expanded</h3>
<p class="lab now">Today</p>%(now_row)s
<p class="why">This flips today’s fold: folded by default (the data already comes with both <code>row.line</code>, <code>row.message</code>). Pressing <code>[ &gt; ]</code> shows the full text and the switch buttons, as in the expanded view above. Only one is expanded at a time.</p>

<h3>P2. Sessions waiting for me go on top</h3>
<table><tr><th>Group</th><th>Sessions in it</th><th>Dot</th></tr>
<tr><td>NEEDS YOU</td><td>waiting with no held question (the switches are off, or the question is "always mine"); idle with the switches off and a question left behind</td><td>yellow ●</td></tr>
<tr><td>FOR THE ORCHESTRATOR</td><td>With a switch on and the orchestrator watching: a popup is held, or the session finished its turn and is waiting for what comes next. With no answer within 5 minutes, the popup is released and it moves to NEEDS YOU</td><td>accent ●</td></tr>
<tr><td>WORKING</td><td>busy</td><td>green ●</td></tr>
<tr><td>DONE</td><td>stopped: the session ended or was closed</td><td>dim ○</td></tr></table>
<p class="why">Empty groups are not drawn. The decision is kept in one field (<code>board.py</code>) in <code>group</code>, and the board draws in that order.</p>

<h3>P3. One "question → answer" line, with the command for permissions</h3>
<p class="lab now">Today</p>%(now_held)s<p class="lab new">Proposed</p>%(new_held)s
<p class="why">If there is a held question, the question and its progress go on one line. For a permission, instead of <code>Bash wants permission</code> it shows the tool and the command (the first line of <code>tool_input</code>). If nothing is held, the orchestrator’s last words with the time.</p>

<h3>P4. Switches are colored cells, buttons only on the expanded row</h3>
<p class="lab now">Today: per session</p>%(now_btns)s<p class="lab new">Proposed: colored cells on the status line</p>%(new_chips)s
<p class="why">Only switches that are on appear as cells with a background color; if both are off, <code>yours</code>. Drawn with Text’s <code>backgroundColor</code>. The buttons that change them are on the expanded row.</p>

<h3>P5. Header: status and counts, defaults moved behind one button</h3>
<p class="lab now">Today</p>%(now_head)s<p class="lab new">Proposed</p>%(new_head)s
<p class="why">The top line has the mascot (half blocks, like the band), the orchestrator status cell and the count per group. The defaults for new sessions expand into one line when you press <code>[ new: off/off ]</code>.</p>

<h3>P6. An empty board says what to do next</h3>
<p class="lab now">Today</p>%(now_empty)s<p class="lab new">Proposed</p>%(new_empty)s

<h2>3. The theme setting: choose the board colors</h2>
<p><code>~/.oke/config.json</code> gets one more key. The structure (groups, two lines, buttons) stays the same and only the colors change. The text color of the band’s line follows the same theme.</p>
<pre style="background:#0c0c0c;color:#ccc;padding:10px 14px;border-radius:4px;font:14px/1.4 Consolas,monospace">{
  "theme": "default"     <span style="color:#767676">// default | claude | mascot | plain | light</span>
}</pre>
<p class="why">If the terminal cannot use color (<code>NO_COLOR</code>, <code>--no-color</code>: Claude Code tells the mod), it draws with plain regardless of the theme. An unknown name means default.</p>
%(themes)s

<h2>4. Can it be built?</h2>
<table><tr><th>What is needed</th><th>Is it in Claude Code mods?</th></tr>
<tr><td>A Box with a border</td><td>Yes: <code>borderStyle</code>(round), <code>borderColor</code></td></tr>
<tr><td>Colored cells</td><td>Yes: Text’s <code>color</code>, <code>backgroundColor</code>, bold, dim</td></tr>
<tr><td>Buttons</td><td>Yes: in a terminal, <code>[ label ]</code>. A one-letter <code>hotkey</code> can be given too</td></tr>
<tr><td>Mascot</td><td>Yes: the Raster the band uses</td></tr>
<tr><td>Detecting a terminal without color</td><td>Yes: the mod knows when the terminal cannot use color</td></tr></table>
<p>What to change: the drawing in <code>hooks/board.tsx</code>, <code>bin/board.py</code> gets <code>group</code> and one line for the permission command, and <code>config.json</code> gets <code>theme</code> (read the way the band reads it). The switches, the CLI and the storage format stay as they are. The screen tests in <code>board.test.tsx</code> are updated to the new look.</p>
<table><tr><th>Step</th><th>Content</th></tr>
<tr><td>1</td><td>P1 two lines + expand, P3 question→answer, P4 colored cells</td></tr>
<tr><td>2</td><td>P2 group ordering, P5 header, P6 empty screen</td></tr>
<tr><td>3</td><td>theme setting (default and plain first; claude, mascot and light after)</td></tr></table>
</main></body></html>
"""

now_btns = pair_now([[" ", B("fold")], [" ", B("auto-answer on"), B("auto-ship off"), B("go to session")]])
out = page % dict(now=H(board_now()), new=H(board_new(T0)), newx=H(board_new(T0, expanded="login-fix")),
                  now_row=H(now_row), now_held=H(now_held), new_held=H(new_held), now_btns=H(now_btns),
                  new_chips=H(new_chips), now_head=H(now_head), new_head=H(new_head), now_empty=H(now_empty),
                  new_empty=H(new_empty), themes=themes_html)
with open(os.path.join(HERE, "2026-12-19-board-redesign.html"), "w", encoding="utf-8", newline="\n") as f:
    f.write(out)
print("ok")
