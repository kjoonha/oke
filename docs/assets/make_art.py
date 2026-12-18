"""README art: docs/assets/hero.svg and mascots.svg here, and claudentity's hero when it is checked out beside this
repository. Mascot pixels and colors are read from oke/hooks/band.ts. Run: python docs/assets/make_art.py"""
import os, re, sys
from html import escape

OKE = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
CLD = os.path.join(os.path.dirname(OKE), "claudentity")

src = open(f"{OKE}/oke/hooks/band.ts", encoding="utf-8").read()
block = src[src.index("export const MASCOTS"):src.index("const BG =")]
MASCOTS = {}
for m in re.finditer(r"^  (\w+): \{.*?\n  \},", block, re.S | re.M):
    name, body = m.group(1), m.group(0)
    med = re.search(r"medium: \[(.*?)\]\],", body, re.S).group(1)
    frames = re.findall(r"\[([^\[\]]*)\]", med + "]")
    MASCOTS[name] = [re.findall(r"'([^']*)'", f) for f in frames[:2]]
BODY = {k: v for k, v in re.findall(r"(\w+): 0x([0-9a-f]{6})", src[src.index("const BODY"):src.index("export function framesOf")])}
PAL = {'k': '241838', 'w': 'ffffff', 'm': 'ff7aa8', 'o': 'ffa13d', 'y': 'ffe066', 'g': '6fd08c',
       't': 'd39a5c', 'b': '7a4a2b', 's': 'f6e7c8', 'v': '2de2e6'}
assert len(MASCOTS) == 23, len(MASCOTS)

FONT = "ui-monospace,SFMono-Regular,Menlo,Consolas,'Liberation Mono',monospace"
SANS = "-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif"


def sprite(name, x, y, px, delay=0.0, period=1.0):
    """Both frames of a mascot, swapped by CSS so the motion plays (blink, flicker...)."""
    out = []
    for i, frame in enumerate(MASCOTS[name]):
        rects = []
        for r, row in enumerate(frame):
            for c, ch in enumerate(row):
                if ch == '.':
                    continue
                col = BODY[name] if ch == 'c' else PAL[ch]
                rects.append(f'<rect x="{x + c * px}" y="{y + r * px}" width="{px}" height="{px}" fill="#{col}"/>')
        cls = "fa" if i == 0 else "fb"
        out.append(f'<g class="{cls}" style="animation-duration:{period}s;animation-delay:{delay}s">{"".join(rects)}</g>')
    return "".join(out)


FRAME_CSS = """
.fa{animation:fa 1s steps(1) infinite}.fb{animation:fb 1s steps(1) infinite}
@keyframes fa{0%{opacity:1}50%{opacity:0}100%{opacity:1}}
@keyframes fb{0%{opacity:0}50%{opacity:1}100%{opacity:0}}
"""


def t(x, y, s, size=13, fill="#e6e1f5", weight="normal", cls="", family=FONT, anchor="start"):
    c = f' class="{cls}"' if cls else ""
    return (f'<text x="{x}" y="{y}" font-family="{family}" font-size="{size}" fill="{fill}" '
            f'font-weight="{weight}" text-anchor="{anchor}" xml:space="preserve"{c}>{escape(s)}</text>')


# ---------------------------------------------------------------- OKe hero
def oke_hero():
    W, H = 960, 440
    p = []
    p.append(f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">')
    p.append("<style>" + FRAME_CSS + """
.ask{animation:ask 9s infinite}.ans{animation:ans 9s infinite}
.st-wait{animation:ask 9s infinite}.st-busy2{animation:ans 9s infinite}
.l1{animation:l1 9s infinite}.l2{animation:l2 9s infinite}.l3{animation:l3 9s infinite}
@keyframes ask{0%,8%{opacity:0}12%,52%{opacity:1}56%,100%{opacity:0}}
@keyframes ans{0%,52%{opacity:0}56%,96%{opacity:1}100%{opacity:0}}
@keyframes l1{0%,2%{opacity:0}5%,96%{opacity:1}100%{opacity:0}}
@keyframes l2{0%,14%{opacity:0}18%,96%{opacity:1}100%{opacity:0}}
@keyframes l3{0%,52%{opacity:0}56%,96%{opacity:1}100%{opacity:0}}
.ask,.ans,.st-wait,.st-busy2,.l1,.l2,.l3{animation-delay:-7s}
.pulse{animation:pulse 1.6s ease-in-out infinite}
@media (prefers-reduced-motion:reduce){*{animation:none!important}.ask,.st-wait,.fb{opacity:0}}
@keyframes pulse{0%,100%{opacity:1}50%{opacity:.35}}
</style>""")
    p.append('<defs><linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">'
             '<stop offset="0" stop-color="#2a1d47"/><stop offset="1" stop-color="#120c22"/></linearGradient></defs>')
    p.append(f'<rect width="{W}" height="{H}" rx="16" fill="url(#bg)"/>')
    # title bar
    for i, col in enumerate(["#ff5f57", "#febc2e", "#28c840"]):
        p.append(f'<circle cx="{24 + i * 18}" cy="22" r="6" fill="{col}"/>')
    p.append(t(W / 2, 27, "your terminal", 12, "#8d84a8", anchor="middle"))

    # left pane: orchestrator
    LX, LY, LW, LH = 18, 44, 412, 378
    p.append(f'<rect x="{LX}" y="{LY}" width="{LW}" height="{LH}" rx="10" fill="#1a1230" stroke="#3a2d5c"/>')
    p.append(f'<rect x="{LX + 1}" y="{LY + 1}" width="{LW - 2}" height="44" rx="9" fill="#1e1433"/>')
    p.append(sprite("cat", LX + 14, LY + 8, 5, 0, 1.2))
    p.append(t(LX + 52, LY + 28, "oke-orchestrator ♫ watching 2 sessions", 11, "#f4ecff"))
    y = LY + 80
    p.append(t(LX + 16, y, "you", 11, "#8d84a8"))
    p.append(t(LX + 16, y + 20, "> Three jobs, one session each: fix", 13, "#ffffff"))
    p.append(t(LX + 16, y + 38, "  the login timeout, add CSV export,", 13, "#ffffff"))
    p.append(t(LX + 16, y + 56, "  bump the deps. Deps is mine.", 13, "#ffffff"))
    y += 96
    p.append(f'<g class="l1">{t(LX + 16, y, "● Started 3 sessions, each in its own", 13, "#c9b8ff")}'
             f'{t(LX + 16, y + 18, "  worktree. bump-deps is left to you.", 13, "#c9b8ff")}</g>')
    y += 50
    p.append(f'<g class="l2">{t(LX + 16, y, "● csv-export asks: stream or buffer?", 13, "#ffd166")}</g>')
    y += 32
    p.append(f'<g class="l3">{t(LX + 16, y, "● Answered as you would: stream it,", 13, "#7ee0a1")}'
             f'{t(LX + 16, y + 18, "  the reports can be large.", 13, "#7ee0a1")}</g>')
    p.append(t(LX + 16, LY + LH - 18, "you only step in when it matters", 11, "#6f6690"))

    # right: session cards
    RX, RW = 446, 496
    cards = [
        ("login-fix", "busy", "#7ee0a1", "♫ orchestrator answers · you ship",
         "Writing a failing test for the 30s timeout…", None),
        ("csv-export", "wait", "#ffd166", "♫ orchestrator answers · you ship",
         None, ("held: Stream rows, or buffer the whole file?", "orchestrator: Stream it, the reports can be large.")),
        ("bump-deps", "idle", "#8d84a8", "☾ yours: you answer and ship",
         "Done. Merge locally, open a PR, or leave it?", None),
    ]
    cy = LY
    ch = 118
    for i, (name, state, scol, band, msg, held) in enumerate(cards):
        p.append(f'<rect x="{RX}" y="{cy}" width="{RW}" height="{ch}" rx="10" fill="#1a1230" stroke="#3a2d5c"/>')
        p.append(f'<rect x="{RX + 1}" y="{cy + 1}" width="{RW - 2}" height="40" rx="9" fill="#1e1433"/>')
        p.append(sprite("cat", RX + 12, cy + 6, 5, 0.3 * (i + 1), 1.2))
        p.append(t(RX + 52, cy + 26, f"{name} {band}", 12, "#f4ecff"))
        p.append(t(RX + 16, cy + 64, name, 13, "#ffffff", "bold"))
        nx = RX + 16 + len(name) * 8 + 14
        if state == "wait":
            p.append(f'<g class="st-wait"><circle cx="{nx}" cy="{cy + 60}" r="4" fill="#ffd166" class="pulse"/>'
                     f'{t(nx + 10, cy + 64, "waiting (popup)", 12, "#ffd166")}</g>')
            p.append(f'<g class="st-busy2"><circle cx="{nx}" cy="{cy + 60}" r="4" fill="#7ee0a1" class="pulse"/>'
                     f'{t(nx + 10, cy + 64, "busy", 12, "#7ee0a1")}</g>')
            p.append(f'<g class="ask">{t(RX + 16, cy + 88, held[0], 12, "#ffd166")}</g>')
            p.append(f'<g class="ans">{t(RX + 16, cy + 88, held[1], 12, "#c9b8ff")}</g>')
        else:
            pulse = ' class="pulse"' if state == "busy" else ""
            p.append(f'<circle cx="{nx}" cy="{cy + 60}" r="4" fill="{scol}"{pulse}/>')
            p.append(t(nx + 10, cy + 64, state, 12, scol))
            p.append(t(RX + 16, cy + 88, msg, 12, "#b8afd3"))
        # switches
        on = state != "idle"
        bx = RX + 16
        for label, val in (("auto-answer", on), ("auto-ship", False)):
            txt = f"{label} {'on' if val else 'off'}"
            wdt = len(txt) * 7.2 + 16
            p.append(f'<rect x="{bx}" y="{cy + 97}" width="{wdt}" height="16" rx="8" '
                     f'fill="{"#4b3a85" if val else "#2a2142"}"/>')
            p.append(t(bx + wdt / 2, cy + 109, txt, 11, "#f4ecff" if val else "#8d84a8", anchor="middle"))
            bx += wdt + 8
        gw = 110
        p.append(f'<rect x="{RX + RW - gw - 14}" y="{cy + 97}" width="{gw}" height="16" rx="8" fill="#d97757"/>')
        p.append(t(RX + RW - gw / 2 - 14, cy + 109, "go to session", 11, "#ffffff", anchor="middle"))
        cy += ch + 12
    p.append("</svg>")
    return "".join(p)


def parade():
    names = list(MASCOTS)
    cols, cw, chh, px = 12, 76, 78, 6
    rows = (len(names) + cols - 1) // cols
    W, H = cols * cw + 24, rows * chh + 20
    p = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
         "<style>" + FRAME_CSS + "@media (prefers-reduced-motion:reduce){*{animation:none!important}.fb{opacity:0}}</style>",
         f'<rect width="{W}" height="{H}" rx="14" fill="#1e1433"/>']
    for i, n in enumerate(names):
        r, c = divmod(i, cols)
        if r == rows - 1:  # center the last row
            c += (cols * rows - len(names)) / 2
        wpx = len(MASCOTS[n][0][0]) * px
        x = 12 + c * cw + (cw - wpx) / 2
        y = 12 + r * chh
        p.append(sprite(n, x, y + 4, px, round((i * 0.37) % 1.3, 2), 1.0 + (i % 4) * 0.2))
        p.append(t(12 + c * cw + cw / 2, y + 62, n, 11, "#b8afd3", anchor="middle"))
    p.append("</svg>")
    return "".join(p)


# ---------------------------------------------------------- claudentity hero
def cld_hero():
    """Without vs with: the same new session, the same prompt. One forgets, one remembers."""
    W, H = 960, 400
    steps = 5
    css = "".join(f".k{i}{{animation:k{i} 10s infinite;animation-delay:-9s}}"
                  f"@keyframes k{i}{{0%,{8 + i * 12}%{{opacity:0}}{12 + i * 12}%,95%{{opacity:1}}100%{{opacity:0}}}}"
                  for i in range(steps))
    p = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
         "<style>" + css + "@media (prefers-reduced-motion:reduce){*{animation:none!important}}</style>",
         '<defs><linearGradient id="bg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#14203a"/>'
         '<stop offset="1" stop-color="#0b1020"/></linearGradient></defs>',
         f'<rect width="{W}" height="{H}" rx="16" fill="url(#bg)"/>']

    def panel(x, title, sub, col, badge):
        p.append(f'<rect x="{x}" y="20" width="450" height="360" rx="14" fill="#111829" stroke="{col}" stroke-opacity=".55" stroke-width="1.5"/>')
        p.append(f'<rect x="{x}" y="20" width="450" height="64" rx="14" fill="{col}" fill-opacity=".14"/>')
        p.append(t(x + 24, 52, title, 21, col, "bold", family=SANS))
        p.append(t(x + 24, 72, sub, 12, "#8fa0c4", family=SANS))
        p.append(t(x + 426, 60, badge, 30, col, "bold", anchor="end", family=SANS))

    L, R = 20, 490
    panel(L, "Without memory", "a new session, Thursday", "#ff6b6b", "✗")
    panel(R, "With claudentity", "a new session, Thursday", "#7ee0a1", "✓")
    for x in (L, R):
        p.append(t(x + 24, 118, "> run the tests", 15, "#ffffff", "bold"))
    # left: forgets
    p.append(f'<g class="k0">{t(L + 24, 154, "● Running pytest…", 13, "#c3d1f0")}</g>')
    p.append(f'<g class="k1">{t(L + 24, 184, "✗ ConnectionError: could not", 13, "#ff8f8f")}'
             f'{t(L + 24, 202, "  connect to the database", 13, "#ff8f8f")}</g>')
    p.append(f'<g class="k2">{t(L + 24, 244, "> ugh. I told you on Monday:", 15, "#ffd27a", "bold")}'
             f'{t(L + 24, 266, "  `docker compose up db` first.", 15, "#ffd27a", "bold")}</g>')
    p.append(f'<g class="k3">{t(L + 225, 340, "the same explanation, again", 13, "#ff8f8f", anchor="middle", family=SANS)}</g>')
    # right: remembers
    p.append(f'<g class="k0">{t(R + 24, 154, "✦ backend · remembers:", 13, "#b69cff")}'
             f'{t(R + 24, 172, "  tests need `docker compose up db`", 13, "#b69cff")}</g>')
    p.append(f'<g class="k1">{t(R + 24, 206, "● Starting the database first…", 13, "#c3d1f0")}</g>')
    p.append(f'<g class="k2">{t(R + 24, 244, "✓ 142 passed", 20, "#7ee0a1", "bold")}</g>')
    p.append(f'<g class="k3">{t(R + 225, 340, "told once, known from then on", 13, "#7ee0a1", anchor="middle", family=SANS)}</g>')
    p.append("</svg>")
    return "".join(p)


open(f"{OKE}/docs/assets/hero.svg", "w", encoding="utf-8", newline="\n").write(oke_hero())
open(f"{OKE}/docs/assets/mascots.svg", "w", encoding="utf-8", newline="\n").write(parade())
if os.path.isdir(f"{CLD}/docs"):
    os.makedirs(f"{CLD}/docs/assets", exist_ok=True)
    open(f"{CLD}/docs/assets/hero.svg", "w", encoding="utf-8", newline="\n").write(cld_hero())
# ------------------------------------------------------------- shared bits
LARGE = {}
for m in re.finditer(r"^  (\w+): \{.*?\n  \},", block, re.S | re.M):
    lg = re.search(r"large: \[(.*?)\]\],", m.group(0), re.S).group(1)
    LARGE[m.group(1)] = [re.findall(r"'([^']*)'", f) for f in re.findall(r"\[([^\[\]]*)\]", lg + "]")[:2]]


def sprite_of(frames, name, x, y, px, delay=0.0, period=1.2):
    out = []
    for i, frame in enumerate(frames):
        rects = []
        for r, row in enumerate(frame):
            for c, ch in enumerate(row):
                if ch != '.':
                    col = BODY[name] if ch == 'c' else PAL[ch]
                    rects.append(f'<rect x="{x + c * px}" y="{y + r * px}" width="{px}" height="{px}" fill="#{col}"/>')
        out.append(f'<g class="{"fa" if i == 0 else "fb"}" style="animation-duration:{period}s;animation-delay:{delay}s">'
                   f'{"".join(rects)}</g>')
    return "".join(out)


def svg_open(W, H, css="", grad=("#2a1d47", "#120c22")):
    return [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
            "<style>" + FRAME_CSS + css +
            ".dash{stroke-dasharray:5 6;animation:dash 1s linear infinite}@keyframes dash{to{stroke-dashoffset:-11}}"
            ".pulse{animation:pulse 1.6s ease-in-out infinite}@keyframes pulse{0%,100%{opacity:1}50%{opacity:.35}}"
            "@media (prefers-reduced-motion:reduce){*{animation:none!important}.fb,.only-anim{opacity:0}}</style>",
            '<defs><linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">'
            f'<stop offset="0" stop-color="{grad[0]}"/><stop offset="1" stop-color="{grad[1]}"/></linearGradient>'
            '<marker id="arr" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto">'
            '<path d="M0,0 L10,5 L0,10 z" fill="#8a76d8"/></marker></defs>',
            f'<rect width="{W}" height="{H}" rx="16" fill="url(#bg)"/>']


def pill(x, y, label, on, fill_on="#4b3a85", w=None):
    w = w or len(label) * 7.2 + 18
    return (f'<rect x="{x}" y="{y}" width="{w}" height="18" rx="9" fill="{fill_on if on else "#2a2142"}"/>'
            + t(x + w / 2, y + 13, label, 11, "#f4ecff" if on else "#8d84a8", anchor="middle")), w


# ----------------------------------------------------- OKe quick start art
def qs_orchestrate():
    W, H = 880, 260
    p = svg_open(W, H)
    # you
    p.append('<rect x="20" y="40" width="300" height="150" rx="12" fill="#1a1230" stroke="#3a2d5c"/>')
    p.append(t(36, 66, "you", 11, "#8d84a8"))
    p.append(t(36, 90, "> /oke:orchestrate", 13, "#c9b8ff", "bold"))
    p.append(t(36, 118, "> Fix the login timeout bug, and", 12, "#ffffff"))
    p.append(t(36, 136, "  in a separate session add CSV", 12, "#ffffff"))
    p.append(t(36, 154, "  export to the report page.", 12, "#ffffff"))
    # orchestrator
    p.append('<path d="M322,115 L372,115" stroke="#8a76d8" stroke-width="2" fill="none" class="dash" marker-end="url(#arr)"/>')
    p.append('<rect x="378" y="62" width="120" height="110" rx="14" fill="#1e1433" stroke="#6b55d6" stroke-width="1.5"/>')
    p.append(sprite_of(LARGE["cat"], "cat", 410, 74, 7))
    p.append(t(438, 154, "orchestrator", 11, "#c9b8ff", anchor="middle"))
    # sessions
    for i, (name, task) in enumerate((("login-fix", "fixing the timeout"), ("csv-export", "adding CSV export"))):
        y = 30 + i * 108
        p.append(f'<path d="M500,117 C540,117 540,{y + 45} 572,{y + 45}" stroke="#8a76d8" stroke-width="2" fill="none" '
                 f'class="dash" marker-end="url(#arr)"/>')
        p.append(f'<rect x="578" y="{y}" width="282" height="90" rx="12" fill="#1a1230" stroke="#3a2d5c"/>')
        p.append(t(594, y + 26, name, 13, "#ffffff", "bold"))
        p.append(f'<circle cx="{594 + len(name) * 8 + 14}" cy="{y + 22}" r="4" fill="#7ee0a1" class="pulse"/>')
        p.append(t(594 + len(name) * 8 + 24, y + 26, "busy", 12, "#7ee0a1"))
        p.append(t(594, y + 50, f"branch oke/{name}", 12, "#ffb86b"))
        p.append(t(594, y + 72, f"own worktree · {task}", 11, "#8d84a8"))
    p.append(t(W / 2, H - 16, "one job  →  one Claude Code session  →  one worktree", 13, "#b8afd3", anchor="middle", family=SANS))
    p.append("</svg>")
    return "".join(p)


def qs_board():
    """The board as hooks/board.tsx draws it: groups by whose turn it is, one line a session (theme default)."""
    W, H = 880, 330
    p = svg_open(W, H)
    p.append('<rect x="20" y="20" width="840" height="290" rx="12" fill="#15141b" stroke="#3a2d5c"/>')
    p.append(t(36, 44, "/oke:board", 11, "#6f6690"))
    p.append(sprite("cat", 36, 50, 4))
    p.append('<rect x="72" y="56" width="74" height="18" rx="3" fill="#72f1b8"/>')
    p.append(t(78, 70, "watching", 12, "#15141b", "bold"))
    p.append(t(156, 70, "1 needs you · 1 for the orchestrator · 1 working", 12, "#8c88a3"))
    s, _ = pill(740, 56, "new: off/off", False, w=104); p.append(s)

    def chip(x, y, label, on):
        w = len(label) * 7.8 + 14
        fill, ink = ("#c9b8ff", "#15141b") if on else ("#3a3354", "#c9c3e0")
        return (f'<rect x="{x}" y="{y - 13}" width="{w}" height="18" rx="3" fill="{fill}"/>'
                + t(x + 7, y, label, 12, ink, "bold" if on else "normal"))

    y = 106
    groups = [
        ("NEEDS YOU", "#fede5d", "bump-deps", [("yours", False)], "Merge locally, open a PR, or leave it?",
         "#f4f1ff", "go", None),
        ("FOR THE ORCHESTRATOR", "#ff7edb", "csv-export", [("answer", True)], "? Bash: npm install csv-stringify",
         "#fede5d", ">", "-> orchestrator is answering"),
        ("WORKING", "#72f1b8", "login-fix", [("answer", True)], "fixing the refresh race in auth/session.py",
         "#8c88a3", ">", "-> orchestrator: Approved. Go ahead with the plan. · 4m ago"),
    ]
    for title, dot, name, chips, text, ink, button, below in groups:
        p.append(t(36, y, title, 12, "#8c88a3", "bold"))
        y += 24
        cls = ' class="pulse"' if title == "WORKING" else ""
        p.append(f'<circle cx="41" cy="{y - 4}" r="4" fill="{dot}"{cls}/>')
        p.append(t(54, y, name, 13, "#f4f1ff", "bold"))
        cx = 170
        for label, on in chips:
            p.append(chip(cx, y, label, on))
        p.append(t(300, y, text, 12, ink))
        s, _ = pill(800 if button == ">" else 790, y - 13, button, button == "go", "#ff7edb",
                    w=34 if button == ">" else 44)
        p.append(s)
        if below:
            p.append(t(300, y + 20, below, 12, "#8c88a3"))
            y += 20
        y += 34
    p.append("</svg>")
    return "".join(p)


def qs_adopt():
    W, H = 880, 270
    css = (".s1{animation:s1 8s infinite}.s2{animation:s2 8s infinite}.s3{animation:s3 8s infinite}"
           ".s1,.s2,.s3{animation-delay:-7s}"
           "@keyframes s1{0%,8%{opacity:0}12%,96%{opacity:1}100%{opacity:0}}"
           "@keyframes s2{0%,12%{opacity:0}16%,50%{opacity:1}54%,100%{opacity:0}}"
           "@keyframes s3{0%,50%{opacity:0}54%,96%{opacity:1}100%{opacity:0}}")
    p = svg_open(W, H, css)
    p.append('<rect x="20" y="20" width="840" height="230" rx="12" fill="#1a1230" stroke="#3a2d5c"/>')
    p.append(t(36, 46, "a session you started yourself, an hour in", 11, "#6f6690"))
    p.append(t(36, 72, "> why does the login time out after 30s?", 12, "#6f6690"))
    p.append(t(36, 92, "● The session cookie refresh races the token check…", 12, "#6f6690"))
    p.append(f'<g class="s1">{t(36, 124, "> /oke:adopt login-fix keep the API the same", 13, "#c9b8ff", "bold")}'
             f'{t(36, 146, "● adopted login-fix (boundary: ~/code/app). Back to the timeout fix.", 12, "#7ee0a1")}</g>')
    # the band
    p.append('<rect x="36" y="168" width="808" height="62" rx="8" fill="#1e1433"/>')
    p.append(sprite_of(MASCOTS["cat"], "cat", 50, 176, 7))
    p.append(f'<g class="s2 only-anim">{t(104, 204, "login-fix ☾ yours: you answer and ship", 13, "#f4ecff")}</g>')
    p.append(f'<g class="s3">{t(104, 204, "login-fix ♫ orchestrator answers · you ship", 13, "#f4ecff")}</g>')
    p.append(t(830, 204, "the band", 11, "#6f6690", anchor="end"))
    p.append("</svg>")
    return "".join(p)


# --------------------------------------------- claudentity: memory by topic
def cld_identities():
    W, H = 960, 380
    css = "".join(f".r{i}{{animation:r{i} 9s infinite;animation-delay:-8.5s}}"
                  f"@keyframes r{i}{{0%,{i * 30}%{{opacity:.28}}{i * 30 + 4}%,{i * 30 + 30}%{{opacity:1}}{i * 30 + 34}%,100%{{opacity:.28}}}}"
                  for i in range(3))
    css = css.replace("animation-delay:-8.5s", "animation-delay:0s")
    p = svg_open(W, H, css + "@media (prefers-reduced-motion:reduce){.r0,.r1,.r2{opacity:1}}", ("#14203a", "#0b1020"))
    ids = [
        ("backend", "the API server and its tests", "#ffb86b",
         ["tests need `docker compose up db`", "never push to main"], "> the login API returns 500 after deploy"),
        ("frontend", "the React app and its styles", "#7ee0a1",
         ["colors come from theme.ts, never hex", "run `pnpm storybook` to check UI"], "> the chart legend overlaps on mobile"),
        ("infra", "deploys, CI and certificates", "#7cc4ff",
         ["staging deploys from the `stage` branch", "certs renew via `make cert`"], "> rotate the staging TLS certificate"),
    ]
    p.append(t(24, 30, "YOUR PROMPT", 11, "#8f80d8", "bold", family=SANS))
    p.append(t(450, 30, "THE IDENTITY IT PICKS", 11, "#8f80d8", "bold", family=SANS))
    for i, (name, soul, col, mem, prompt) in enumerate(ids):
        y = 44 + i * 96
        p.append(f'<g class="r{i}">')
        p.append(f'<rect x="20" y="{y + 18}" width="350" height="48" rx="10" fill="#121a2e" stroke="#2a3a5e"/>')
        p.append(t(36, y + 47, prompt, 12, "#ffffff"))
        p.append(f'<path d="M372,{y + 42} L440,{y + 42}" stroke="{col}" stroke-width="2" fill="none" class="dash" marker-end="url(#arr)"/>')
        p.append(f'<rect x="446" y="{y}" width="494" height="84" rx="12" fill="#161d33" stroke="{col}" stroke-width="1.5"/>')
        p.append(t(464, y + 28, name, 17, col, "bold"))
        p.append(t(464 + len(name) * 10.5 + 12, y + 28, soul, 12, "#9aa8c8", family=SANS))
        p.append(t(464, y + 52, "· " + mem[0], 12, "#c3d1f0"))
        p.append(t(464, y + 72, "· " + mem[1], 12, "#c3d1f0"))
        p.append("</g>")
    p.append(t(W / 2, H - 18, "Picked by topic · loaded at the start · learned as you work. All automatic.",
               14, "#e8e2ff", "bold", anchor="middle", family=SANS))
    p.append("</svg>")
    return "".join(p)


for fn, path in ((qs_orchestrate, "qs-orchestrate"), (qs_board, "qs-board"), (qs_adopt, "qs-adopt")):
    open(f"{OKE}/docs/assets/{path}.svg", "w", encoding="utf-8", newline="\n").write(fn())
if os.path.isdir(f"{CLD}/docs"):
    open(f"{CLD}/docs/assets/identities.svg", "w", encoding="utf-8", newline="\n").write(cld_identities())
print("ok", len(MASCOTS))

