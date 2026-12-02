# OKe Basic Mode Plan: a Session with a Soul and a Memory That Grows

> **For agentic workers:** Use superpowers:subagent-driven-development or superpowers:executing-plans to carry this out task by task. Steps use checkboxes (`- [ ]`). Implementers run on sonnet; reviews on Opus.

**Goal:**
- Any Claude Code session, without `/oke:start`, can work as a PM: it reads the PM's `soul.md` and memory and works as a plain Claude session with them. There is no PM/worker/reviewer hierarchy, and a review runs only when the user asks.
- The session model picks the PM from the nature of the user's request, using a roster OKe injects at session start, and says so in one line. Folders are only a hint. There is no repo-root concept.
- Hooks, not the agent's goodwill, write what a session learned. They do so mid-session, before compaction and at session end, on sonnet. A single curator writes the wiki.
- OKe creates PMs by itself when nothing fits, leaning hard toward reusing an existing PM.
- `/oke:hire` proposes using, renaming or creating a PM. `/oke:start` becomes `/oke:team`.
- Learned facts show in the status line and on the board, never in the chat.

**Out of scope here:** removing team mode's enforcement (later plan), and the team-mode worker that spawns its own reviewer (a separate live check, Task 0).

**Tech stack:** Python 3.6 stdlib (`oke/bin/oke.py`, `oke/bin/wiki.py`), the mod (`oke/hooks/register.tsx`), plugin hooks (`oke/hooks/hooks.json`). Tests: `cd oke/bin && python -m unittest discover -p "test_*.py"` and `claude plugin test oke`.

## Global constraints

- Whoever picks the permission mode owns the safety net. In basic mode the user picks it, so OKe adds no guard: no git block, no path guard, nothing (Task 1b). In team mode OKe picks bypass/dontAsk for its agents, so that dozens of background agents do not flood a default-permission user with prompts. There OKe keeps the destructive-git block and the whole-tree block (with its `--disallowedTools` git rules).
- The wiki injection scan stays in both modes, inside the curator. It guards the memory channel OKe itself creates, not agent behaviour.
- OKe's own dirty/unmerged checks before `job clean` go. git's own refusals (`worktree remove` without `--force`, `branch -d`) do that job (Task 1b).
- A hook never blocks the user's turn. Hook commands return within about 1 s and run model calls detached.
- Model calls OKe starts itself (extractor) run with `OKE_LEARNER=1`. Every OKe hook exits at once under it, so there is no recursion.
- A team-mode agent (a session OKe started with a role) is skipped by the basic-mode hooks until Phase 3.
- Repo docs describe current behaviour only. README, README.ko and skills change in the same task as the behaviour.

## Data

- `$OKE_HOME/sessions/<session_id>.json`: `{"pm": <name or null>, "transcript": <path>, "offset": <bytes already extracted>, "seen": <wiki log mark for delta injection>, "started": <time>}`.
- `$OKE_HOME/learn/queue/<time>-<session>.json`: candidates from one extraction.
- `$OKE_HOME/learn/learned.log`: one JSON line per applied change `{time, pm, target, text}`. The status line and board read it.

---

## Phase 1: bind a session, learn at compact and end

### Task 0: live check that a worker can spawn its reviewer (team mode, separate)
- [ ] On claude_free, in a toy repo: a session spawns a worker subagent, and the worker spawns a clean reviewer subagent (not a fork) and fixes the findings. Record whether the mod's `agent.spawn` hook sees the nested spawn and whether the guard gives the reviewer its read-only rules. Write the result in `docs/probe-results.md`. Nothing else in this plan waits on it.

### Task 1: `oke be` and session records
- [ ] `oke be <pm> --session <id>`: record the binding in `sessions/<id>.json` and print the PM's snapshot (`memory_snapshot(pm, soul=True)`) and one user-facing line (`backend로 일합니다`, in the user's language: the model writes that line itself, and OKe prints only the data).
- [ ] `oke be --none --session <id>`: unbind.
- [ ] `oke be <pm> --subagent`: print the preamble (soul and snapshot) a session puts at the top of an Agent prompt to run another PM as a subagent. Binding a subagent's learning comes in Task 9.
- [ ] Refuse an unknown PM with the roster in the message. A PM is created only by `pm add` (hire) or the curator.
- [ ] Tests in `test_basic.py`: bind, rebind, unbind, unknown PM, snapshot content.

### Task 1b: no guard outside team mode; clean relies on git
- [ ] Mod: every guard in `register.tsx` (git blocks, path guards, tool refusals) applies only when the session has a team-mode role. A session with no role, bound to a PM or not, and its subagents (another PM run with `oke be --subagent` included) are never refused anything by OKe.
- [ ] `oke job clean` and its kin: drop OKe's own dirty-worktree and unmerged-branch checks. Run `git worktree remove` and `git branch -d` without force and pass git's refusal on to the user. `--force` maps to git's force.
- [ ] Tests: a roleless session runs `git reset --hard` and a whole-tree checkout unrefused. A team-mode worker is still refused. `job clean` on a dirty worktree reports git's error.

### Task 2: SessionStart hook
- [ ] `oke hook session-start` reads the hook's stdin JSON (`session_id`, `transcript_path`, `cwd`, `source`) and creates or refreshes `sessions/<id>.json`.
- [ ] Bound session (resume, compact, clear): print `additionalContext` with the PM's snapshot.
- [ ] Unbound session with at least one PM: print the roster (name and soul line per PM) and a short instruction. Judge the PM from the nature of the user's request, never from the folder alone. Prefer an existing PM. If one fits, run `oke be <pm> --session <id>` before working and tell the user in one line. If none fits, work as usual (learning still happens). When the user names another PM inside a bound session, run it as a subagent with `oke be <pm> --subagent`.
- [ ] Zero PMs: inject nothing but the session id line.
- [ ] Skip under `OKE_LEARNER=1` and for team-mode agents.
- [ ] Wire it in `hooks.json` for all SessionStart sources. Keep the existing `compact` team hook.
- [ ] Tests: each source, bound and unbound, zero PMs, team agent skipped.

### Task 3: extractor
- [ ] `oke learn extract --session <id>` (detached by the hooks; `--wait` for tests). Take `try_lock("learn-<id>")` and leave quietly when it is held.
- [ ] Read the transcript JSONL from `offset`. Condense it: user text, assistant text, and tool calls as one line each (tool name, path or command, and an exit status or error first line). Cut tool output. Cap the input at about 60k characters, keeping the newest.
- [ ] Prompt (a new file `oke/skills/learn/extract.md`, reusing the rules of `skills/pm/references/wiki.md`: exact names and commands, no one-off failures, no job names or dates). Inputs: the condensed text, the bound PM's soul and memory (or the roster when unbound), and the shared `user.md`. Output: JSON only, `{"pm": <existing name> | {"new": {"name", "about"}} | null, "items": [{"target": "memory"|"user"|"page", "text", "page"?, "replaces"?}]}`.
- [ ] Run `claude -p --model <config learn.model, default sonnet> --output-format json` with `OKE_LEARNER=1`, lean settings (as `lean_launch` builds) and no tools. Timeout 5 minutes.
- [ ] Write the result to the queue and advance `offset` only on success. Then run the curator (Task 4) in the same process.
- [ ] Unit tests with a fake `claude` on PATH (new `oke/bin/fake/claude.py`) that returns canned JSON: offset moves, a failure keeps the offset, the lock is held, input is capped.

### Task 4: curator
- [ ] `oke learn apply`: under the wiki lock, take the queue files oldest first.
- [ ] PM choice and reuse bias in code. `pm: null` with items while PMs exist goes to the PM the session is bound to, else it is dropped (logged). A `new` PM whose name or soul line closely matches an existing PM (`difflib` ratio ≥ 0.6 on the soul line, or the same name stem) maps to that PM. A new PM is created only when there are no PMs, or none matches. Then `pm add` with the extractor's name and about, and the session is bound to it.
- [ ] Items: `memory` → `wiki.memory_add`, or `memory_patch` when `replaces` is given. `user` → shared `user.md`. `page` → `wiki.write` or `patch`. A near-duplicate is skipped silently. Over a cap, the item goes into a page named for its topic instead of `memory.md`. If that also fails, it is logged and dropped. The curator never asks the user.
- [ ] Each applied change goes to `learned.log` and to the wiki's `log.md` (label `learn`).
- [ ] Tests: mapping to an existing PM, the first PM created, dup skipped, over-cap fallback, `replaces`.

### Task 5: PreCompact and SessionEnd hooks
- [ ] `oke hook pre-compact` and `oke hook session-end`: spawn `oke learn extract --session <id>` detached (Windows `DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP`, POSIX `start_new_session`), then exit.
- [ ] Wire both in `hooks.json`. Test that each spawns once and returns fast.

**Phase 1 check:** on claude_free, a toy repo with a fact the README does not say (the bench's `SHOP_ENV` trap). Session 1 hits the trap and ends. Session 2, asked a related task without naming anyone, is bound to the same PM and runs the tests right the first time.

## Phase 2: learn mid-session, show it, keep sessions in sync

### Task 6: Stop hook
- [x] `oke hook stop`: when the transcript grew by at least `learn.every_kb` (default 200) since `offset`, spawn the extractor detached. Otherwise exit. It does a stat only, never a model call, and never blocks.

### Task 7: delta injection
- [x] `oke hook prompt` (UserPromptSubmit): for a bound session, print as `additionalContext` the lines `learned.log` gained for its PM since `seen` that came from other sessions, then move `seen` (kept in `sessions/<id>.seen`, apart from the record the extractor writes). Facts from the session's own subagents do not count as another session's. Print nothing when there are none.

### Task 8: status line and board
- [x] Mod: in a session with no team role, show the bound PM and how many facts it learned today in the band (`✦ backend · 배운 것 3`). Opening it lists the last few `learned.log` lines.
- [x] `oke board` and `/oke:board`: a "learned" line per PM (the newest few). `oke learned [--pm <name>] [--since <time>]` prints them from a shell.

### Task 9: another PM as a subagent
- [x] Confirm what the SubagentStop hook receives (does it give the subagent's transcript path?). Record it in `docs/probe-results.md`.
- [x] When a subagent's prompt starts with the `oke be --subagent` preamble, the SubagentStop hook spawns an extraction of that subagent's transcript bound to that PM.

## Phase 3: hire, team, docs

### Task 10: `/oke:hire`
- [ ] `oke/commands/hire.md`: run `oke pm list` (extend it with each PM's memory line count and newest learned lines). If a PM looks like the one asked for, ask in one popup: use it as is, rename it (and update its soul), or create a new one. Otherwise create it. Then offer to bind this session.
- [ ] `pm rename` stays refused only while the PM has open team-mode jobs.

### Task 11: `/oke:start` → `/oke:team`
- [ ] Rename the command file and every mention (about 17 outside `docs/superpowers`), including skills, README, README.ko and tests. `/oke:resume` stays.

### Task 12: team mode learns through the extractor
- [ ] PM sessions and their work subagents are bound to their PM at assignment, so the same hooks extract from them.
- [ ] Remove the `## Learned` sections from the worker, reviewer and PM report formats, `cmd_learn`, `LEARN_PROMPT`, the mod's learning-fork start, and the skill text about them. Update the tests.

### Task 13: docs
- [ ] README and README.ko open with basic mode: install, then just use Claude; `/oke:hire`; how memory grows and where to see it. Team mode moves to its own section. Config: `learn.model`, `learn.every_kb`.

## Open points (decide while implementing; ask the user if a choice changes what they see)

- `soul.md` cap of 200 characters: a soul written by hire may need more. Raising it is a user-visible change, so ask.
- Extraction cost on long sessions: watch `usage.csv` in the Phase 1 check and tune `learn.every_kb`.
