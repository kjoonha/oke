# OKe PM Consult Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** a job's PM consults the PMs the intake names while it reviews the design and while it plans (team mode, SendMessage between live PM sessions); a basic-mode session bound to a PM may read other PMs' wiki pages. Spec: `docs/superpowers/specs/2026-12-08-oke-pm-consult-design.md`.

**Architecture:** one code change in team mode (`child_alerts` in `oke/bin/oke.py` also watches PMs a job's PM waits on), one in basic mode (`basic.start_context` lists other PMs' page indexes); the rest is skill text.

**Tech Stack:** Python 3.6 stdlib only; tests: `cd oke/bin && python -m unittest discover -p "test_*.py"`.

## Global Constraints

- No new `oke` command, no new state field: the intake's `consult:` line and the PM's `waiting` report carry it.
- Repo docs describe current behaviour only (README, README.ko, docs/team-mode.md, the skills).
- Headings and header keys OKe or agents read stay English (`consult:`, `## Consult`, `on: pm <b>`).

---

### Task 1: `child_alerts` watches the PMs a job's PM waits on

**Files:**
- Modify: `oke/bin/oke.py` (`child_alerts`, after the loop over `CHILD_WATCH_PHASES` jobs; its docstring)
- Test: `oke/bin/test_children.py`

`child_alerts` is called by the PM's tick (its mod tells the PM) and by the orchestrator's `unheard` check (`a["key"].split(":")[1]` is the job): the new alerts keep the job second in the key.

- [ ] Tests first (fake runtime, two PMs `shop` owning `fix-a` and `web`; `pm_report("waiting", on="pm web")`):
  - `web` idle: one alert, key `consult:fix-a:2:web:0`, text names `web` and says to send the question once more;
  - `on: pm web (reminded)`, `web` idle: key `consult:fix-a:2:web:1`, text says to plan without its answer and write `no answer (reminded once)` under `## Consult`;
  - `web` working: none; `web` gone (no live agent): key `consult-gone:fix-a:2:web`, text with `$OKE pm revive web`;
  - `on: pm web, docs` with both idle: one alert each;
  - report `done`, or a `waiting` report whose seq is not the assignment's: none;
  - `on: pm nobody` (no such PM) and `on: pm shop` (itself): none;
  - the job in `planning` and in `design` (phases outside `CHILD_WATCH_PHASES`): alerts still come;
  - the runtime's agent list fails: `{"key": "hold:fix-a", "hold": True}`.
- [ ] Run them: they fail.
- [ ] Implement: for every open job of `key` (any phase) whose PM report is `waiting` with the current seq and whose `wait_target(header)` starts with `pm `: parse the names (comma separated, `(reminded)` stripped; `reminded` = the target holds `reminded`), skip names not in `state["pms"]` and `key` itself, look each up with `live_agent((state["pms"][b].get("pm") or {}), runtime_named(rec.get("runtime") or "bg").agents())`, and append as above. Status `idle` or `done` is idle; `blocked` gives nothing here (B's own mod and the orchestrator's watch handle a blocked PM).
- [ ] Run the whole suite: pass.
- [ ] Commit: `feat(team): a PM waiting on a consulted PM hears when that PM sits idle or is gone`

### Task 2: basic mode lists other PMs' page indexes

**Files:**
- Modify: `oke/bin/basic.py` (`start_context`, bound branch)
- Test: `oke/bin/test_basic.py`

- [ ] Tests first: a session bound to `web`, with PM `backend` holding a page: its start text holds `backend`'s soul line and page index (`wiki.pm_wikis_block` form, the bound PM left out) and the note naming `oke wiki read <page> --wiki <pm>` and the one-line notice to the user; with only one PM: no such block. Unbound sessions: unchanged.
- [ ] Implement: `oke.wiki.pm_wikis_block([(n, oke.pm_wiki_path(n)) for n in sorted(state["pms"]) if n != bound])` in place of the plain roster for a bound session, plus the note: "When the user's request reaches another PM's area, read its pages read-only (`<command> wiki read <page> --wiki <pm>`), never edit them, and tell the user in one line, in their language, which PM's page you read."
- [ ] Check the `learn.py` caller of `roster_text` is unaffected.
- [ ] Suite passes. Commit: `feat(basic): a bound session sees other PMs' page indexes and may read them`

### Task 3: PM skill

**Files:** `oke/skills/pm/SKILL.md` (and `references/consult.md` if the answering part passes ~10 lines)

- [ ] `kind: design` review bullet: replace "ask them directly when one may work in the same files" with: ask the PMs the intake's `consult:` line names (see **Consults**); put a line per consulted PM in `## Summary`.
- [ ] `kind: plan` step 2: consult the intake's PMs (asked already in the design review: again only for what is still open); plan template gets `## Consult` after `## Approach` (`none` when the intake names none).
- [ ] `waiting` targets: add `pm <name>` (several: `pm web, docs`; after a reminder `(reminded)`).
- [ ] New section **Consults**: asking (SendMessage to the PM's name, `[<job> consult] from <me>: ...`, `waiting` `on: pm <b>`, end the turn; a failed send: `$OKE pm revive <b>` and send again; the two alerts and what to do); answering (a `[<job> consult] from <pm>:` message is neither the user nor an assignment; read memory, pages, open jobs, code of your places, Explore in the background for a wide search; change nothing; no report for that job; answer with SendMessage `[<job> consult] from <me>: ...`; your own job affected: handle it as your own job's new fact).
- [ ] Alert table: the two `consult` lines and the `consult-gone` line.
- [ ] Commit: `docs(pm): consult the intake's PMs while reviewing the design and planning`

### Task 4: orchestrator skill

**Files:** `oke/skills/orchestrator/SKILL.md`, `oke/skills/orchestrator/references/pms.md` if PM picking lives there

- [ ] Intake template: `consult: <pms or none>` in the header.
- [ ] PM pick: the second question in the same popup (multiSelect, other PMs with recommended ones first, "None"); when the main PM is taken without a popup, the consult question alone, only when another PM's soul or pages fit.
- [ ] After `job new`: `$OKE pm revive <b>` per consult PM; a failure: one line to the user, drop it from `consult:`.
- [ ] Auto: take the recommended consult PMs, `$OKE job decided`.
- [ ] Adding a consult PM later on the user's word: Edit intake.md, revive, `kind: answer` to the PM.
- [ ] Plan approval and design approval: show `## Consult` lines when not `none`.
- [ ] Commit: `docs(orchestrator): pick consult PMs at intake`

### Task 5: user docs

- [ ] README.md and README.ko.md: basic mode bullet (other PMs' pages), team mode paragraph (consult PMs at intake).
- [ ] docs/team-mode.md: the PM paragraph.
- [ ] Commit: `docs: PM consults`

### Task 6: e2e on Sonnet

Isolated `OKE_HOME`, herdr or bg, every agent on Sonnet (recipe in `docs/superpowers/plans/2026-12-06-team-slim-sonnet-e2e.md`).

- [ ] Two toy repos: `api` (a function returning a dict) and `app` (calls it, prints a field). PMs `api` and `app`, each with one earlier job so places are known.
- [ ] Request: change the function's return shape and show the new field in `app`'s output. Check: the popup asks the consult question; intake has `consult: app`; `api` PM sends `[<job> consult]` during design review and planning; `app` answers from its code; plan has `## Consult`; the job finishes.
- [ ] Run 2: `app` told (by typing into its pane) to ignore consult messages. Check: first alert, a reminder, second alert, plan says `no answer (reminded once)`.
- [ ] Basic mode: a session bound to `app` asked about `api`'s function reads `api`'s page and says so in one line.
- [ ] Record results in `docs/probe-results.md` style in the PR description.
