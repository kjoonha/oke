# Work sessions as herdr-app tabs

**Why.** In herdr-app (the desktop app) work sessions ran as `claude --bg`, unseen. The app runs its terminals with
herdr-core (`hc`), not with the `herdr` command OKe knows.

**Goal.**
- **Start.** From a tab of the app, a session opens as a tab in the same space, without the focus, and outlives the
  orchestrator's tab.
- **Go to session / attach** focuses its tab; with no window open it prints `hc attach <address>`.
- **Close** ends it and its tab, also for a session adopted in a tab.
- **Unchanged:** herdr, plain terminals, and `hc` terminals the app does not show.

**Approaches.**
1. `hc run` with the label `herdr.space=<id>` (picked): the app shows such a terminal as a tab; no window is needed to
   start one, and `--no-parent` keeps it running without the orchestrator.
2. `herdr-app do tab.new`: needs an open window and has no option for the parent.
3. A tab with `claude attach`: closing the tab would leave the session running.

**How.** `runtime_app.py`, a third runtime. The first prompt is an argument of claude, not typed: seen live, it is taken
after the trust dialog too. The terminal's address is the record's `pane`, for `claude agents` gives these sessions no
id; the label `oke.work=<name>` on the terminal guards against an address that is another's by now.

**Checked live (2026-12-24).** The app 0.1.21, core 0.1.23 and claude 2.1.358 on Windows, with a real orchestrator in a
tab: start (the tab appears without the focus), attach, close by the orchestrator, and adopt, attach and close of a
session opened in another tab. The app on Linux (virtual display, placeholder programs): the same, and the tab stays when
the orchestrator's closes. Not checked: macOS, and a click on the board's **go** (it runs `oke attach`).
