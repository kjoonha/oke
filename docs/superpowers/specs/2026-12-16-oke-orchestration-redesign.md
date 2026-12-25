# New OKe: Orchestration Redesign (handoff)

2026-12-16. Contains only what was decided in the previous session (design discussion). The dropped options (team mode improvement plan A, engine plan C, server daemon, Codex integration) are not brought out here again. For the background reports see "References" at the bottom.

What the next session has to do: read this document, decide the "open questions" with the user first using the superpowers flow (brainstorming → writing-plans), then write the implementation plan.

## 1. Why change

The user originally ran several Claude Code sessions in herdr and managed them directly. There are two kinds of management.

- Mechanical: "review it", "commit it", "merge it"
- Judgment: "try again in this direction", "the code is wrong here"

As the number of sessions grew this management became hard, so they made OKe. But the current team mode (orchestrator → job PM → worker/reviewer subagents, step gates, verdict records):

- is heavy. One small normal job took 75 model responses, 8 messages between sessions and 3 popups (measured, drill of 2026-12-13~14). Most of it was spent not on the work but on handing work back and forth and recording it.
- is inflexible. The fixed frame sits above the user's judgment. Example: a reviewer would not give a verdict pass to the end over trivial remarks, and the user had no way to get past it.

Lesson: what is expensive is not the agent but **the path one sentence takes to reach the session that has the context**. Turning "commit it" into code is not the answer either. If a cache file is mixed into the worktree, code cannot filter it out, but the session that did the work handles it with one sentence.

## 2. What has been decided

### 2.1 OKe's identity

- OKe does **orchestration only**. It automates, as it is, the way a person handled sessions in herdr.
- Memory (learning, rules and search per role, the former basic mode) has been split into a separate plugin called **claudentity**: https://github.com/kjoonha/claudentity (public, MIT). The two plugins are **completely independent of each other**.
  - OKe does not import claudentity, does not read its data (`~/.claudentity`), and does not assume its existence.
  - If both are installed, claudentity attaches identity memory to work sessions on its own. OKe does nothing.
  - The claudentity documents do not mention OKe either. The OKe documents do not lean on claudentity either (a mention along the lines of "good to use together" in the installation guide is an open question).
- The memory code in the current OKe repository (`basic.py`, `learn.py`, `wiki.py`, `recall.py`, `embed.py`, `setup_embed.py`, `prov.py`, `files.py`, `/oke:memory`, `/oke:hire`, learning hooks) is **deleted when the new OKe is built**. Until then it is left as it is.

### 2.2 Work sessions: started the way a person would

- One job = one long-lived **ordinary Claude Code session**. There is no PM layer and no management session that spawns workers/reviewers for you.
- The orchestrator (or the board) does only as much as a person did: decides the right path, creates the worktree, starts `claude` in a herdr tab there, and puts in the first instruction.
- The session does the work, tests, review subagents, commit and merge **with its own context**. The user can talk to that tab directly at any time.
- The placement (which herdr space/tab) uses the current rules as they are: `runtime_herdr.py:614` `place_for_job_pm`, `:675` `repo_space`.
  - New worktree → that worktree's space (under the repository space). Already open worktree → that space. The repository itself → the repository space. Ordinary folder → the space of that folder's pane, or the caller's if there is none. No folder → the caller's.
  - Tabs are `--no-focus`.
- Session identification: when starting, set `--session-id <uuid>` and `--name <job>`, and write the pane, session ID and worktree in the state file. Whether it is the same session is judged only by name or session ID (pane numbers are reused after a herdr restart). Current code: `team.py:1520-1550` (record), `team.py:2363` `same_agent`, `team.py:2391` `whoami`.

### 2.3 Flow by size: the superpowers way

- The **session judges the size, says it in one line and proceeds**. The user (or the delegated orchestrator) can overturn it. If it is specified at start, follow that. If it grows during the work, stop, say so, and move up one step.
- The flow follows the three sizes of superpowers (obra/superpowers) brainstorming.

| Size | superpowers name | Flow |
|---|---|---|
| small | A change shown in full | work → wait for handoff. No design document or plan |
| normal | Small change | short design → (approval) → work → review → wait for handoff |
| large | Project | design → approval → plan → approval → work → review (repeat) → wait for handoff |

  - superpowers principles: nothing is built before design approval (HARD-GATE). The plan (writing-plans) comes after design approval. Code review is after finishing a large feature and before merging to main.
  - Handoff is superpowers finishing-a-development-branch: tests must be green, and the choices are ① local merge ② push + PR ③ leave as is. Discarding only when the user typed "discard".
  - The exact normal flow (whether it gets design approval and so on) is to be settled by rereading the superpowers original → open question Q1.
- **Keep the harness light.** Like superpowers, skill documents + minimal hooks. Do not build things such as gates that enforce steps in code, or secret keys to prevent verdict forgery. A review is advice, not a verdict. Whether to fix a remark is judged first by the session, which asks when it is unclear.
  - For reference, omc (oh-my-claudecode) has the user pick a mode by keyword/command without size classification, and blocks stopping with a Stop hook. It is on the heavy side, so it is not followed.

### 2.4 Delegation: the orchestrator answers like a person

- A work session asks as it would ask a person: design approval, plan approval, questions during work, stopping on an API error, handoff method (commit/PR/merge).
- By default the user answers. When the **delegation switch** is on, the orchestrator answers like a person. The switch is on the board, and the user can also turn it on and off by telling the orchestrator.
- There are **two** switches:
  - **Before handoff**: design and plan approval, questions during work, error recovery. Mistakes stay local only.
  - **After handoff**: commit/merge/push/PR. These go outside, so they are turned on separately.
  - Proviso (agreed during the discussion): even with the before-handoff switch on, things like permission requests that touch outside the worktree, push, and external transmission are escalated to the person. The exact list is open question Q3.
- The orchestrator is not a supervisor but **the user's delegate**. If delegation is off, it does not step into the session's questions.

### 2.5 How questions are received and answered: built-in Claude Code features

They are received by hooks, not by key input (`oke keys`) or screen reading (`oke read`). Work sessions have the OKe plugin, so the hooks run inside them.

| Question | Method | Basis |
|---|---|---|
| AskUserQuestion popup | When the **PreToolUse hook** returns `permissionDecision: "allow"` + `updatedInput` (the original `questions` as they are + `answers: {"question sentence": "chosen answer"}`), it proceeds without a popup. allow alone is not enough. | https://code.claude.com/docs/en/hooks , https://code.claude.com/docs/en/tools-reference#askuserquestion-tool-behavior |
| Permission dialog | The **PermissionRequest hook** returns `decision: {behavior: "allow"\|"deny", ...}`. deny takes `message`, `interrupt`. | hooks documentation |
| Plain-text question (ends the turn and waits) | Message between sessions (SendMessage) or `herdr agent prompt`. Sending it to an idle session starts a turn. | The way the current team mode uses |
| Waking the orchestrator | The work session's **Stop hook** (immediately when the turn ends) + herdr state (`agent_status` of `herdr agent get`: working/idle/done/blocked; as a safeguard against API errors and dead sessions). The same as a person reacting to herdr's red/green light. | `agent wait --until ...` near `runtime_herdr.py:152` |

- Flow: the hook writes the question into OKe state and wakes the orchestrator → the orchestrator runs `oke answer <job> ...` (new command) → the waiting hook receives the answer and returns it. If there is no answer in time, the hook does nothing, and as usual the popup appears and it goes to the person. If delegation is off, the hook passes from the start.
- Cautions:
  - Messages between sessions cannot answer a permission dialog ("a message does not count as user consent"). Permissions only through the PermissionRequest hook.
  - The command hook time limit is 600 seconds by default and can be changed per hook with `"timeout"`. On timeout the default is not to block (`onFailure`). No upper bound is in the documentation.
  - The Notification hook (`permission_prompt` after about 6 seconds, `idle_prompt` after about 60 seconds) arrives only when the user seems to be away and cannot return a decision. Auxiliary only.
  - `askUserQuestionTimeout` setting: an unanswered question is closed and Claude judges for itself and proceeds. A candidate safety net for delegation.
  - `--permission-prompt-tool` is for print mode only, and Channels is a research preview, so they are not used.

### 2.6 Board and orchestrator

- Both are entrances on top of the same OKe state. The orchestrator is not a mandatory gate.
- Board: per session, the state (working / waiting for me + one line on what it asks / done + one line of result / stopped), the two delegation switches, sending one-phrase macros ("commit it", "merge it", "get it reviewed", "redo it in this direction") to the right session, and moving to the tab with `oke attach`.
- Orchestrator: starting by speech ("split this into three and start them"), a one-sentence instruction to several sessions, asking about the situation, answering when delegated.
- After sending a macro, OKe code checks only the result, cheaply (whether an unreported file got into the commit, whether the worktree is clean, the test exit code). It notifies only when something is odd. The execution itself is done by the session that has the context.
  - Known limitation (1.0): the check after a macro looks only at whether the worktree is clean. It does not look at whether an unreported file got into the commit or at the test exit code.
  - Known limitation (1.0): "redo it in this direction" is not a board button. It needs a free-form sentence, so tell the orchestrator or type it directly in the session tab.
  - Confirmed in a real drill (2026-12-16): Claude Code marked a macro that came in through a hook (asyncRewake) as an automated event, so a session that had received the request "do not commit until I say so" did not follow "Commit this.". So the user's words (board macros, `oke send` sent by the user) are, inside herdr, typed directly into the session pane. Outside herdr (background sessions) there is no pane to type into, so they remain hook messages, and the README guides the user to speak directly with `claude attach`. Words written by the orchestrator are always hook messages.

### 2.7 In the current code

- To keep: herdr integration (`runtime_herdr.py`: opening tabs/spaces/worktrees, `agent start/prompt/wait/get/read/send-keys`), placement rules, session identification (`same_agent`, `whoami`), board, watching (stall detection → notification), `oke attach`.
- To remove: PM layer, assignment/report file procedure, step gates, verdict records and secret keys, mandatory passage through the orchestrator, all of memory (→ claudentity).
- To build new: starting work sessions (including size and switches), flow skills by size, question hooks (PreToolUse/PermissionRequest/Stop) + `oke answer`, the two delegation switches, macro sending + result check.
- The recent commit `fc34076` (model and effort per worker/reviewer) is only for the current team mode. In the new structure a single work session decides the model, so it mostly disappears. Whether to keep it alive as a setting that decides the session's model/effort at start is Q6.
  - **Decided (2026-12-16): not kept.** OKe does not set a work session's model and effort. It does not add `--model` or `--effort` at start, and has no per-size defaults either. The session follows the user's Claude Code settings, and if a change is wanted a person types `/model` in that session. The size is determined only after the session has read the code, so there is no guarantee that a model picked at start fits, and a mechanism to make it fit is heavy compared with the benefit. The per-role settings of `fc34076` are deleted along with team mode.

## 3. Open questions (to be decided with the user in the next session)

1. **Details of the normal flow**: reread the superpowers originals (brainstorming, writing-plans, requesting-code-review, finishing-a-development-branch of obra/superpowers) and settle which approvals and reviews there are for each of small/normal/large. The user's instruction is "as superpowers does it, for all of small, normal and large".
   - **Decided (2026-12-16): the original as it is, no OKe-style variation.** The table in 2.3 was lighter than the original, so the original takes precedence. By the original, small also gets a "shall I?" approval for the change shown, and normal also goes through writing-plans after a short design approval → plan review and choice of execution method → work → whole-branch review. large adds a long design document and a builder check. Review before merge is mandatory regardless of size, and files never committed are kept until the user answers. The step of doing it right away when the request has everything needed is also kept as in the original.
2. **Concrete harness plan**: what will make the per-size flow be followed. Candidates: put a flow skill in the first instruction at start / inject it with a SessionStart hook (the superpowers way) / lean on the superpowers plugin itself (does it conflict with the independence principle?).
   - **Decided (2026-12-16): lean on the superpowers plugin (A).** At start OKe checks that superpowers is installed, and if not, stops with installation instructions. The flow is handled by superpowers' own SessionStart hook (`using-superpowers`) and skill chain. OKe's first instruction contains only OKe-side circumstances: the size if one was specified, that the worktree has already been created, and that questions can be asked as one would ask a person. Copying the skills (B) would diverge from the original, and a summary (C) is not the original as it is. The independence principle is about claudentity, so it does not clash with this.
   - Consequence: most of the original's approvals and handoffs are plain-text questions that end the turn and wait. So the Stop hook is the main delegation path and PreToolUse (AskUserQuestion) is auxiliary.
3. **Boundaries of the delegation switches**: the list of things to escalate to the person even with the before-handoff switch. Whether a switch is per job or global.
   - **Decided (2026-12-16):**
     - Before-handoff switch: choosing an approach, design approval, plan approval and execution method, questions during work, stopping on errors, spike proposals, confirming the base branch, permission requests that stay inside the worktree (file edits, reads, running tests).
     - After-handoff switch: the three handoff methods (local merge / push+PR / leave as is).
     - Always escalated to the person regardless of switches: permission requests that touch outside the worktree (writing to other folders, global installs, settings files), external transmission that is not a handoff (sending to the web, issues or comments, deployment), irreversible things (discard, deleting files never committed, `reset --hard` or force push).
     - For ambiguous Bash commands the orchestrator judges whether they stay inside the worktree, and escalates to the person if not certain.
     - Switches are per job, and their defaults come from global settings. A new session starts with the global defaults, and after start it is changed per session on the board or by speech. "Turn everything on" applies to all sessions at once.
4. **Grounds for the orchestrator's answers**: what it looks at to judge in order to answer like a person (the session's design/plan documents, the user's original request, earlier decisions). The criterion for escalating to the user when it does not know.
   - **Decided (2026-12-16):**
     - Grounds: ① the user's original request (the words received at start are kept as they are in the state file) ② that session's design and plan documents and the message now asking (including the answer the session recommended) ③ earlier decisions (answers the user gave directly, answers the orchestrator gave on their behalf) ④ repository rules (CLAUDE.md and so on).
     - Each time it answers on the user's behalf, it leaves one line in the state file and shows it on the board (what was answered, what the grounds were). The point is not to record a verdict but to let the user skim it and overturn it.
     - **The before-handoff switch is not on/off but has 3 levels** (replaces the "before-handoff switch" of Q3). The user sets the level.
       - Level 1: the orchestrator does not step in. A person receives every question.
       - Level 2: the orchestrator answers. However, for questions with no right answer like those in brainstorming (intent, who it is for, why, what counts as success), the orchestrator uses its judgment and escalates them to the user.
       - Level 3: fully autonomous. If the record has no answer, pick the answer the session recommended, mark it "guess" on the board and raise a notification once. The session does not stop.
     - The after-handoff switch stays on/off. The "always escalated to the person" list of Q3 applies regardless of level.
     - If the user overturns a guessed answer (or one given on their behalf), the orchestrator sends that session "this premise has changed". What to roll back is judged by the session following the superpowers flow.
5. **What to check with a hook prototype**: the `answers` format for popups with several questions and multiple selection (not in the documentation), whether the OKe mod's `tool.call` can return `updatedInput` (otherwise a command hook), how the session screen looks when a hook waits a long time, and whether PermissionRequest also arrives for AskUserQuestion.
   - **Decided (2026-12-16): the first task of the implementation plan is the prototype (spike), which checks the items above.** The check of the wake-up path below goes into the same prototype.
   - **Paths for waking another session (documentation checked, 2026-12-16):** there is no documented way for a hook of another session A to put a turn into an already running session B. For this reason, changing 2.5's "waking the orchestrator with Stop hook + `herdr agent prompt`" as below is being considered. The approach below works without herdr too.
     - `asyncRewake` command hook (https://code.claude.com/docs/en/hooks): when a session's own hook runs in the background and ends with exit 2, even an idle session wakes immediately. stderr is shown to Claude as a system reminder. It is **not set by the waking side but by the side to be woken**. Proposal: each OKe session (orchestrator, work session) sets, whenever a turn ends, a watcher that watches its own OKe inbox. To check: the events that accept this field, whether an idle session actually wakes, and whether Claude accepts a macro ("commit it") arriving as a system reminder as a user instruction.
     - Message socket (https://code.claude.com/docs/en/cross-session-messaging): hooks are given `CLAUDE_CODE_MESSAGING_SOCKET` and `_TOKEN`, and the documented use is "posting text to one's own session socket". Posting with another session's token is not in the documentation. Kept only as an alternative.
     - SendMessage: only Claude can call it. It is used for the orchestrator → work session direction.
     - Monitor has no documentation saying it wakes an idle session, and has a 30-minute maximum. `claude --resume <name> "prompt"` works only in a real terminal and sends nothing if input/output is intercepted. Channels is a research preview, so it is not used.
6. **Scope and order of cleaning up existing code**: whether to delete the current team mode and memory code at once, or delete after building the new features alongside. When to change the README and marketplace description (currently the description of a memory product). Guidance for existing installed users.
   - **Decided (2026-12-16):** the work is done on one branch, and main stays as it is until the merge. The order is as follows.
     1. Delete the memory code (the whole 2.1 list: code, commands, hooks, tests).
     2. Build the new features next to team mode (reuse `runtime_herdr.py`, `same_agent`/`whoami`, the board).
     3. When the new flow passes the drill, delete team mode (PM, assignment/report, step gates, verdict records and secret keys, worker/reviewer/researcher agents).
     4. At merge, change the README (English and Korean), the marketplace and plugin.json descriptions, and the version (→ 1.0.0) all at once.
   - The only existing installed user is the author. No migration mechanism or guidance is made.
   - **Zero leftovers is a requirement.** A leftover check is set aside as the plan's last task. What to check: the names of deleted concepts (PM, assignment, report, verdict, gate, basic, learn, wiki, recall, embed, prov, hire and so on) do not turn up by grep in code, tests, skills, commands, agents, hook settings, `types/`, README, drill/bench, docs. No unused functions, state file fields, config keys or test fixtures are left either. Old data in the user's home (memory in `~/.oke` and so on) is not deleted, only listed in a report.
7. **Orchestrator session**: whether it is an ordinary session the user opened or one OKe starts. If claudentity is also present, which identity gets attached is claudentity's business and OKe is not involved (independence).
   - **Decided (2026-12-16): an ordinary session the user opened becomes the orchestrator.** Typing `/oke:orchestrate` in any session registers that session as the orchestrator (its session ID is written via `whoami`). There is only one orchestrator at a time, and typing it in another session moves it there. When a delegated question arrives, it comes in as a turn to the session that was talking with the user. If there is no registered orchestrator or it is dead, a delegated question goes to the person as usual after the time passes, and the board shows that state.
   - **Decided (2026-12-16): herdr is not required.** If the orchestrator is inside herdr, work sessions are started in herdr spaces according to the rules in 2.2. If it is outside herdr, they are started as background sessions (`claude --bg --name <job>`, the current `runtime_bg.py`). In that case the user sees the session list with `claude agents` and enters with `claude attach <name>`. No new terminal windows are opened (because the method differs per OS). Sessions are woken with the inbox and `asyncRewake` method of Q5, and neither has anything to do with herdr.

## 4. References

Reports from the previous session (local, not committed: `docs/reports/`). Dropped options are mixed in, so look at them only as grounds for decisions.

- `2026-12-15-turns-models-agents.html`: turn count baseline (75 responses, 8 messages, 3 popups) and measurement method.
- `2026-12-15-turn-flow-and-daemon.html`: sequence diagram of the current flow, daemon review (decided not to build it).
- `2026-12-15-option-c-engine.html`: engine plan (not adopted).
- `2026-12-15-team-mode-redesign-ux.html`: user experience of a clean-slate design (board mockup, scenes, autonomy dial). 2.2 and 2.6 of this document came from here. However, its "autonomy dial (by hand/semi-automatic/all the way)" has been replaced by this document's per-size flow + two delegation switches.
