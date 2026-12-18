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
    "default": dict(desc="오늘 보드의 색(synthwave 계열) 그대로. 이름만 정리했다.", term=TERM_DARK,
                    name=INK["white"], dim=INK["dim"], busy=INK["green"], wait=INK["yellow"], stop=INK["red"],
                    idle=INK["dim"], accent=INK["accent"], said=INK["accent"], ok=INK["green"],
                    section=INK["dim"], border=INK["dim"], chip_fg="#15141b", chip_on="#c9b8ff", chip_off="#3a3354",
                    chip_off_fg="#c9c3e0", go=INK["accent"], mascot=True, inverse=False),
    "claude": dict(desc="Claude Code와 같은 주황 한 가지 강조색. 나머지는 터미널 기본색에 가깝게 차분히.", term=TERM_DARK,
                   name="#ffffff", dim="#8a8a8a", busy="#4eba65", wait="#e5c07b", stop="#e06c75", idle="#8a8a8a",
                   accent="#d97757", said="#d97757", ok="#4eba65", section="#d97757", border="#5a5a5a",
                   chip_fg="#1a1a1a", chip_on="#d97757", chip_off="#3a3a3a", chip_off_fg="#bbbbbb", go="#d97757",
                   mascot=True, inverse=False),
    "mascot": dict(desc="band_mascot의 색을 강조색으로 쓴다. rocket이면 빨강, slime이면 초록. 아래는 slime.",
                   term=TERM_DARK, name="#ffffff", dim="#8a8a8a", busy="#7fd36b", wait="#e5c07b", stop="#e06c75",
                   idle="#8a8a8a", accent="#7fd36b", said="#7fd36b", ok="#7fd36b", section="#7fd36b",
                   border="#3f6b38", chip_fg="#10200c", chip_on="#7fd36b", chip_off="#2e3a2b", chip_off_fg="#b8c9b3",
                   go="#7fd36b", mascot="slime", inverse=False),
    "plain": dict(desc="색 없이 굵게, 흐리게, 반전만. 어떤 터미널, 어떤 색 설정에서도 똑같이 보인다(NO_COLOR일 때 기본).",
                  term=TERM_DARK, name="#cccccc", dim="#767676", busy="#cccccc", wait="#cccccc", stop="#cccccc",
                  idle="#767676", accent="#cccccc", said="#cccccc", ok="#cccccc", section="#cccccc", border="#767676",
                  chip_fg="#0c0c0c", chip_on="#cccccc", chip_off=None, chip_off_fg="#767676", go="#cccccc",
                  mascot=False, inverse=True),
    "light": dict(desc="밝은 바탕 터미널용. 같은 구조에 진한 색.", term=TERM_LIGHT, name="#1f1f1f", dim="#6e6e6e",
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
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>OKe 보드 다듬기: 지금과 제안</title>
<meta name="claude:search" content="OKe 보드(/oke:board)를 다듬는 제안. 실제 터미널(80칸, Windows Terminal 기본 색, 버튼은 [ label ], 테두리는 선 문자)로 지금 보드와 제안 보드를 비교하고, theme 설정 하나로 보드 색을 바꾸는 시안(default, claude, mascot, plain, light)을 보여 준다.">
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
<h1>OKe 보드 다듬기: 지금과 제안</h1>
<p class="lede">보드의 그림은 모두 실제 터미널이 그리는 그대로다. 80칸, Windows Terminal 기본 색(Campbell), Cascadia Mono 글꼴. 버튼은 Claude Code가 터미널에 그리는 모양(<code>[ label ]</code>), 테두리는 선 문자, 마스코트는 밴드처럼 반 블록이다. 이모지는 쓰지 않았다: 터미널 글꼴에 없으면 줄이 밀린다.</p>
<div class="tldr"><b>요약.</b> 보드를 "지금 나를 기다리는 게 뭐지?"에 바로 답하는 목록으로 바꾸고, 색은 <code>theme</code> 설정 하나로 고르게 한다.
<ol><li>한 세션 = 두 줄(상태 줄 + 최근 주고받음). 메시지 전문은 펼칠 때만.</li>
<li>나를 기다리는 세션이 맨 위. 이름순 대신 할 일 순서.</li>
<li><code>held:</code>와 <code>orchestrator:</code>를 "질문 → 답" 한 줄로. 권한 질문엔 명령까지.</li>
<li>세션마다 버튼 넷 대신 색 칸 하나(answer / ship / yours)와 버튼 하나.</li>
<li><code>~/.oke/config.json</code>의 <code>"theme"</code>: default, claude, mascot, plain, light.</li></ol></div>

<h2>1. 한눈에: 같은 세션 셋, 지금과 제안</h2>
<p>세션 셋: <b>bump-deps</b>(끝나고 내 답을 기다림, 스위치 꺼짐), <b>csv-export</b>(권한 요청이 orchestrator에게 붙잡힘), <b>login-fix</b>(일하는 중).</p>
<p class="lab now">지금 (hooks/board.tsx 그대로)</p>%(now)s
<p class="why">25줄. 세션마다 메시지 전문, fold 버튼, 스위치 버튼 둘, go 버튼. 이름순이라 내 답을 기다리는 bump-deps가 우연히 맨 위일 뿐이다. csv-export의 <code>held: Bash wants permission</code>은 무슨 명령인지 말하지 않고, 바로 아래 <code>orchestrator:</code>는 그 권한과 상관없는 예전 답이다.</p>
<p class="lab new">제안 (theme: default)</p>%(new)s
<p class="why">17줄, 세션 하나가 두 줄. 묶음 제목만 읽어도 할 일이 보인다. 펼친 모습(login-fix를 누름):</p>
%(newx)s

<h2>2. 하나씩</h2>
<h3>P1. 세션 하나 = 두 줄, 전문은 펼칠 때</h3>
<p class="lab now">지금</p>%(now_row)s
<p class="why">지금의 fold를 뒤집는다: 기본은 접힘(데이터는 이미 <code>row.line</code>, <code>row.message</code> 둘 다 온다). <code>[ &gt; ]</code>를 누르면 위 펼친 모습처럼 전문과 스위치 버튼이 나온다. 한 번에 하나만 펼친다.</p>

<h3>P2. 나를 기다리는 세션이 맨 위</h3>
<table><tr><th>묶음</th><th>들어가는 세션</th><th>점</th></tr>
<tr><td>NEEDS YOU</td><td>waiting인데 붙잡힌 물음이 없는 것(스위치가 꺼졌거나 "늘 내 몫"인 물음), 스위치가 꺼진 채 idle로 물음을 남긴 것</td><td>노랑 ●</td></tr>
<tr><td>FOR THE ORCHESTRATOR</td><td>스위치가 켜져 있고 orchestrator가 지켜보는 중에, 팝업이 붙잡혔거나 턴을 끝내고 다음 말을 기다리는 것. 5분 안에 답이 없으면 팝업이 풀려 NEEDS YOU로 간다</td><td>강조색 ●</td></tr>
<tr><td>WORKING</td><td>busy</td><td>초록 ●</td></tr>
<tr><td>DONE</td><td>stopped: 세션이 끝났거나 닫힘</td><td>흐린 ○</td></tr></table>
<p class="why">빈 묶음은 그리지 않는다. 판단은 <code>board.py</code>에 필드 하나(<code>group</code>)로 두고, 보드는 그 순서대로 그린다.</p>

<h3>P3. "질문 → 답" 한 줄, 권한엔 명령까지</h3>
<p class="lab now">지금</p>%(now_held)s<p class="lab new">제안</p>%(new_held)s
<p class="why">붙잡힌 물음이 있으면 물음과 진행을 한 줄로. 권한이면 <code>Bash wants permission</code> 대신 도구와 명령(<code>tool_input</code>의 첫 줄)을 보인다. 붙잡힌 것이 없으면 orchestrator의 마지막 말을 시간과 함께.</p>

<h3>P4. 스위치는 색 칸, 버튼은 펼친 줄에만</h3>
<p class="lab now">지금: 세션마다</p>%(now_btns)s<p class="lab new">제안: 상태 줄의 색 칸</p>%(new_chips)s
<p class="why">켜진 스위치만 바탕색 있는 칸으로, 둘 다 꺼졌으면 <code>yours</code>. Text의 <code>backgroundColor</code>로 그린다. 바꾸는 버튼은 펼친 줄에.</p>

<h3>P5. 헤더: 상태와 개수, 기본값은 버튼 하나 뒤로</h3>
<p class="lab now">지금</p>%(now_head)s<p class="lab new">제안</p>%(new_head)s
<p class="why">맨 윗줄은 마스코트(밴드와 같은 반 블록), orchestrator 상태 칸, 묶음별 개수. 새 세션 기본값은 <code>[ new: off/off ]</code>를 누르면 한 줄 펼쳐진다.</p>

<h3>P6. 빈 보드는 다음 할 일을</h3>
<p class="lab now">지금</p>%(now_empty)s<p class="lab new">제안</p>%(new_empty)s

<h2>3. theme 설정: 보드 색을 고르게</h2>
<p><code>~/.oke/config.json</code>에 키 하나를 더한다. 구조(묶음, 두 줄, 버튼)는 같고 색만 바뀐다. 밴드의 줄 글자색도 같은 theme을 따른다.</p>
<pre style="background:#0c0c0c;color:#ccc;padding:10px 14px;border-radius:4px;font:14px/1.4 Consolas,monospace">{
  "theme": "default"     <span style="color:#767676">// default | claude | mascot | plain | light</span>
}</pre>
<p class="why">터미널이 색을 못 쓰면(<code>NO_COLOR</code>, <code>--no-color</code>: Claude Code가 mod에 알려 준다) theme과 상관없이 plain으로 그린다. 모르는 이름은 default.</p>
%(themes)s

<h2>4. 만들 수 있나</h2>
<table><tr><th>필요한 것</th><th>Claude Code mod에 있나</th></tr>
<tr><td>테두리 있는 Box</td><td>있다: <code>borderStyle</code>(round), <code>borderColor</code></td></tr>
<tr><td>색 칸</td><td>있다: Text의 <code>color</code>, <code>backgroundColor</code>, 굵게, dim</td></tr>
<tr><td>버튼</td><td>있다: 터미널에선 <code>[ label ]</code>. 한 글자 <code>hotkey</code>도 줄 수 있다</td></tr>
<tr><td>마스코트</td><td>있다: 밴드가 쓰는 Raster</td></tr>
<tr><td>색 없는 터미널 알기</td><td>있다: 색을 못 쓰는 터미널이면 mod가 안다</td></tr></table>
<p>고칠 곳: <code>hooks/board.tsx</code>의 그리기, <code>bin/board.py</code>에 <code>group</code>과 권한 명령 한 줄, <code>config.json</code>의 <code>theme</code>(밴드처럼 읽음). 스위치, CLI, 저장 형식은 그대로. <code>board.test.tsx</code>의 화면 테스트를 새 모양에 맞춘다.</p>
<table><tr><th>단계</th><th>내용</th></tr>
<tr><td>1</td><td>P1 두 줄 + 펼치기, P3 질문→답, P4 색 칸</td></tr>
<tr><td>2</td><td>P2 묶음 정렬, P5 헤더, P6 빈 화면</td></tr>
<tr><td>3</td><td>theme 설정(default, plain 먼저; claude, mascot, light는 그다음)</td></tr></table>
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
