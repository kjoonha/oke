# New OKe Orchestration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn OKe from a memory and team mode product into "an orchestration plugin that automates the way a person used to handle sessions in herdr". One job = one ordinary Claude Code session that follows the superpowers flow. Depending on the delegation level, the orchestrator answers in place of the user.

**Architecture:** The new Python modules (`work.py`, `inbox.py`, `launch.py`, `hooks.py`, `board.py`) do not import `team.py` or the memory code at all. That way team mode can be deleted file by file at the end. Sessions contact each other through a file inbox (`~/.oke/.../inbox/`) and an `asyncRewake` command hook. Popups and permission requests are held briefly by a PreToolUse/PermissionRequest command hook that waits for `oke answer`. The board is a pane of a mod (`oke/hooks/board.tsx`). Session placement uses the existing `runtime_herdr.py`/`runtime_bg.py` as they are.

**Tech Stack:** Python 3.8+ (standard library only), Claude Code command hooks, Claude Code mod (TSX, `claude plugin test oke`), herdr (if present), `claude --bg` (if not), git.

**Spec:** `docs/superpowers/specs/2026-12-16-oke-orchestration-redesign.md` (the 2.x decisions + the "Decided" items in chapter 3 take precedence)

## Global Constraints

- Python 3.8 compatible, standard library only. It must pass the CI matrix (ubuntu 3.8/3.12, macOS 3.12, Windows 3.12).
- The new modules do not import `team`, `basic`, `learn`, `wiki`, `recall`, `embed`, `setup_embed`, `prov`. The only ones they may use are `core`, `files`, `runtime_herdr`, `runtime_bg`, `automate`.
- State files are written with `files.write_text_atomic`/`core.write_json_atomic`, and any section that reads, modifies and writes state is wrapped in `core.locked("work")`.
- Sessions are identified only by name or session ID. Pane numbers are reused after herdr restarts, so they are not used for identification.
- OKe does not set the model/effort of a work session. It never adds `--model` or `--effort`.
- Work sessions rely on the superpowers plugin. If it is not installed, `oke start` fails with installation instructions.
- OKe does not delete files that have never been committed. If there are such files, `clean` refuses and shows the list.
- The before-handoff delegation level is one of 1, 2, 3, and after handoff it is on/off. Defaults are kept in `defaults` in `work.json` (`level: 1`, `handoff: false`).
- The question hook passes **immediately** if there is no orchestrator, it is dead, or the level is 1. The time spent waiting for an answer is config `ask_wait_seconds` (default 300), and when the time runs out it returns nothing. Then it goes to the person as usual.
- Product strings (CLI output, text put into sessions, skill documents) are written in English. Only the README is kept in both English and Korean.
- At the end there must be zero leftovers (Task 14).

## Review Focus

1. **Sessions at level 2 or 3 when the orchestrator is missing or dead**: the question hook must pass right away without waiting 300 seconds. The board shows "no orchestrator". → Task 7 `test_ask_passes_at_once_without_live_orchestrator`
2. **Inbox race**: even if the watcher reads at the moment a note is being put in, or two watchers run at once, the note is delivered exactly once. → Task 5 `test_two_watchers_one_delivery`, `test_note_posted_during_take_is_kept`
3. **clean of a worktree with uncommitted files**: refuses, shows the file list, and deletes nothing. → Task 6 `test_clean_refuses_untracked_and_lists_them`
4. **Pane number reuse after a herdr restart**: another session's pane is not taken to be this session. → Task 4 `test_same_agent_ignores_reused_pane`
5. **Korean text and Windows paths**: Korean text in notes and questions travels back and forth as UTF-8, and the inside/outside-worktree judgment for `C:\...` paths is correct. → Task 5 `test_korean_note_roundtrip`, Task 7 `test_outside_worktree_windows_paths`

---

## Phase 0: Prototype

### Task 1: hook prototype (spike) and recording the results

This is throwaway code. The prototype code is not committed; only the results document is committed.

**Files:**
- Create: `docs/superpowers/specs/2026-12-16-oke-hook-spike-results.md`
- Prototype working folder: a temporary repository inside the session scratchpad (not committed)

**Interfaces:**
- Produces: the answers to S1~S10 below. Tasks 5, 6 and 7 follow these results, and for items whose result is "no", they use the alternative written in that Task.

- [ ] **Step 1: Build a plugin for checking.** Attach command hooks (a single Python file) to one temporary plugin: `Stop`·`SessionStart` (asyncRewake: true), `PreToolUse` (matcher `AskUserQuestion`), `PermissionRequest`, `StopFailure`. Each hook saves the input JSON to a file.
- [ ] **Step 2: Check the following one by one and write them in the results document.** For each item, write yes/no, what was seen, the commands used, and the Claude Code version.
  - S1 Events that accept asyncRewake: whether `Stop` and `SessionStart` accept it, whether exit 2 wakes an idle session, and how the stderr content appears
  - S2 Whether the asyncRewake hook's `"timeout"` can be given 86400, and what happens when it is exceeded
  - S3 Whether the session takes `[OKe] The user sent this from the OKe board: commit this`, coming in by rewake, as a user instruction and runs it. If it does not, test three candidate wordings
  - S4 Format of PreToolUse `updatedInput.answers`: one question, several, multiSelect (comma-joined labels or an array)
  - S5 Whether PermissionRequest also arrives for AskUserQuestion
  - S6 How the screen looks while the PreToolUse hook waits for a long time, what happens to the hook when Esc is pressed, and whether `"timeout": 900` is honored
  - S7 Whether the Stop input has `last_assistant_message` (or a field serving the same purpose)
  - S8 Whether the same hook runs identically in both `claude --bg` sessions and herdr pane sessions
  - S9 Whether the `env` (OKE_WORK, OKE_HOME) of `--settings <file>` reaches the hook process
  - S10 How to determine that superpowers is installed: the key form in `<claude_config_dir>/plugins/installed_plugins.json`
- [ ] **Step 3: Commit.** `git add -- docs/superpowers/specs/2026-12-16-oke-hook-spike-results.md && git commit -m "docs: hook spike results for the OKe redesign" -- docs/superpowers/specs/2026-12-16-oke-hook-spike-results.md`
- [ ] **Step 4: Stop and report to the user.** If S1 or S3 is "no", the way sessions are woken (spec Q5) has to be decided again, so do not move on to the next Task.

---

## Phase 1: Delete the memory code

### Task 2: Delete the memory Python code and tests

**Files:**
- Delete: `oke/bin/basic.py`, `learn.py`, `wiki.py`, `recall.py`, `embed.py`, `setup_embed.py`, `prov.py`
- Delete: `oke/bin/test_basic.py`, `test_learn.py`, `test_embed.py`, `test_prov.py`, `test_recall.py`, `test_share.py`, `test_wiki.py`
- Delete: all of `bench/`
- Modify: `oke/bin/oke.py`, `oke/bin/core.py`, `oke/bin/team.py`, `oke/bin/test_oke.py`, other tests that import the modules above, `.github/workflows/ci.yml`
- Keep: `oke/bin/files.py`. Spec 2.1 put this file in the memory list, but it is shared code used by `core`, `runtime_bg` and `automate`.

**Interfaces:**
- Produces: no `wiki` import, `pm_wiki_path`, `wiki_dir`, `shared_wiki`, `about_problem`, `memory_snapshot`, `rules_block`, `main_basic`, or config `wiki_path` remains in `core.py`. `oke.py` sends every command to `team.main`, without `BASIC_COMMANDS` and the `setup embeddings` branch (until Task 12).

- [ ] **Step 1: Delete files.** Delete the files above and `bench/`, and remove the `bench/memory` step from CI.
- [ ] **Step 2: Cut the memory calls.**
  - `team.py`: delete every place that imports `wiki`, `learn`, `basic` and every place that calls them. The targets are the wiki command, `pm soul/export/import`, `record_wiki_use`, `clean_wikis`, `daily_wiki_cleanup`, `seal_snapshot`, the board's `learned`, and tick `self`.
  - `write_pm_assignment` drops the memory snapshot and writes only the header.
  - `launcher_bypasses` returns `False`, since `basic.read_session` goes away. Team mode is deleted wholesale in Task 12, so this is enough.
- [ ] **Step 3: Tidy the test base.** Delete the `embed` import and `embed.reset()` in `test_oke.py`, and delete the memory-only test classes.
- [ ] **Step 4: Run.** Run `cd oke/bin && python -m unittest discover -p "test_*.py"`. Expected result: OK. If a failing test asserts memory behavior, delete that test.
- [ ] **Step 5: Check.** `rg -n "import (wiki|learn|basic|recall|embed|prov|setup_embed)|from (wiki|learn|basic|recall|embed|prov) " oke drill` must give no results.
- [ ] **Step 6: Commit.** `refactor: drop the memory code (moved to claudentity)`

### Task 3: Delete memory from the plugin surface

**Files:**
- Delete: `oke/commands/hire.md`, `oke/commands/memory.md`, `oke/skills/learn/`, `docs/basic-mode.md`, `docs/basic-mode.ko.md`, `docs/figures/basic-session.svg`, `docs/figures/basic-session.ko.svg`, `docs/superpowers/plans/2026-12-02-basic-mode-sonnet-e2e.md`, `docs/superpowers/plans/2026-12-02-oke-basic-mode.md`, `docs/superpowers/specs/2026-11-25-role-pm-design.md`
- Modify: `oke/hooks/hooks.json`, `oke/hooks/register.tsx`, `oke/hooks/register.test.tsx`, `oke/types/index.d.ts`

- [ ] **Step 1: Delete the five command hooks in hooks.json.** The targets are SessionStart, PreCompact, Stop, SessionEnd, SubagentStop. Keep `modules`.
- [ ] **Step 2: Delete the memory parts from the mod.**
  - the band's "learned today" line and ✕ (forget)
  - the statusline's memory % and learned value
  - `ownOkeCommand`/`OWN_COMMANDS` in `tool.check`
  - `firstRecall`/`learnedNews` in `prompt.submit`
  - `refreshLearned`
  - the wiki snapshot that was attached to PM Agent calls
  - atom `learned`, `learnedOpen`, and `Learned` in types
- [ ] **Step 3: Test.** Delete the mod tests that assert the behavior above and run `claude plugin test oke`. Expected result: pass.
- [ ] **Step 4: Run.** Run the Python tests again. Expected result: OK.
- [ ] **Step 5: Commit.** `refactor: drop memory commands, hooks and mod parts`

---

## Phase 2: Build the new features alongside

`oke.py` sends the new command words `start`, `sessions`, `attach`, `close`, `clean`, `level`, `handoff`, `orchestrate`, `answer`, `send`, `board`, `hook`, `inbox` to `cli.main`. Team mode's `attach`, `close` and `board` are dropped from the team parser in Task 4. It is accepted that team mode loses these three inside the branch. main stays as it is until the merge.

### Task 4: Work state and identification (`work.py`, `cli.py`)

**Files:**
- Create: `oke/bin/work.py`, `oke/bin/cli.py`, `oke/bin/test_work.py`, `oke/bin/worktestutil.py` (a new shared test base. Reuses `fake/herdr.py`, `fake/claude.py`)
- Modify: `oke/bin/oke.py` (new words go to `cli.main`), `oke/bin/core.py` (add `ask_wait_seconds: 300`, `inbox_wait_seconds: 86400`, `permission_mode: None` to `load_config`), `oke/bin/team.py` (remove `attach`, `close`, `board` from the parser)

**Interfaces:**
- Produces:
  - `NAME: re.Pattern` = `^[a-z0-9][a-z0-9-]{0,39}$`
  - `work_path() -> str`: `<oke_home>/work.json`
  - `load_work() -> dict`: default `{"orchestrator": None, "defaults": {"level": 1, "handoff": False}, "sessions": {}}`
  - `save_work(data: dict) -> None`
  - `session_dir(name: str) -> str`: `<oke_home>/work/<name>`
  - `orchestrator_dir() -> str`: `<oke_home>/orchestrator`
  - `get_session(data, name) -> dict` (`WorkError("unknown session: <name>")` if absent)
  - `set_level(name: Optional[str], level: int) -> None` (`name=None` changes the default)
  - `set_handoff(name: Optional[str], on: bool) -> None`
  - `level_of(data, name) -> int`, `handoff_of(data, name) -> bool`
  - `same_agent(record: dict, agent: dict) -> bool` (moved from team.py 2363. Looks only at name or session ID)
  - `caller(env: dict, hook_input: dict) -> Tuple[str, Optional[str]]`: `("work", name)` / `("orchestrator", None)` / `(None, None)`. Order of judgment: `env["OKE_WORK"]` → the session record matching `hook_input["session_id"]` → the orchestrator session ID
  - `live_sessions() -> List[dict]`: herdr `agent list` (when inside herdr) combined with the rows of `claude agents --json --all`
  - `alive(record: dict) -> bool`
  - `orchestrator_alive(data) -> bool`
  - `class WorkError(Exception)`
  - session record fields: `request, path, repo, worktree{path, branch, base_branch, id, place} | None, size, runtime, pane, session, cwd, level, handoff, started`
  - `cli.main(argv: List[str]) -> int`: subcommands are added per Task. In this Task, `sessions [--json]`, `level <name>|--default <1|2|3>`, `handoff <name>|--default on|off`

- [ ] **Step 1: Write failing tests** (`test_work.py`)
  - `test_defaults_when_no_file`: `load_work()["defaults"] == {"level": 1, "handoff": False}`
  - `test_level_default_and_override`: after changing the default to 2, a new session is 2; after `set_level("a", 3)`, `level_of(.., "a") == 3` and the default stays 2
  - `test_level_rejects_out_of_range`: 0 and 4 give `WorkError`
  - `test_same_agent_ignores_reused_pane`: record `{agent:"a", session:"s1", pane:"p1"}` with agent `{name:"b", pane_id:"p1"}` is False, `{name:"a"}` is True
  - `test_caller_by_env_then_session_then_orchestrator`
  - `test_orchestrator_alive_false_when_unregistered_or_gone` (uses fake claude agents)
- [ ] **Step 2: Run and confirm failure.** `python -m unittest test_work -v`
- [ ] **Step 3: Implement.** Write `work.py` and `cli.py`, and add the `oke.py` branch and the config defaults.
- [ ] **Step 4: Run and confirm they pass.** The whole Python test suite must also be OK.
- [ ] **Step 5: Commit.** `feat(work): session state, levels and identity`

### Task 5: Inbox and questions (`inbox.py`)

Follow the S1·S2 results. If asyncRewake does not work, leave this Task's `wait` as it is and replace only the waking with the alternative decided in Task 1.

**Files:**
- Create: `oke/bin/inbox.py`, `oke/bin/test_inbox.py`
- Modify: `oke/bin/cli.py` (`inbox wait <owner>`)

**Interfaces:**
- Consumes: `work.session_dir`, `work.orchestrator_dir`
- Produces:
  - owner is a work name or `"orchestrator"`. The inbox is `<dir>/inbox/`, and read notes go in `<dir>/inbox/read/`.
  - `post(owner: str, kind: str, text: str, sender: str, ask: Optional[str] = None) -> str`: writes one note atomically as `<ts>-<rand>.json` (temporary file, then rename). The fields are `kind, text, sender, ask, at`. kind is `say | answer | question | permission | turn-end | error`, and sender is `user | orchestrator | <work name>`.
  - `take(owner) -> List[dict]`: returns only the notes it renamed into `read/` (a note whose rename failed was taken by another watcher). Returns them in time order.
  - `wait(owner, timeout: float, poll: float = 1.0) -> List[dict]`: writes its own pid and token in `<dir>/inbox/.watcher`, and on every poll ends with `[]` if the token is not its own (a new watcher has taken over). When a note appears it returns the result of `take`.
  - `render(notes: List[dict]) -> str`: the wording is as below.
    - say: `[OKe] The user sent this from the OKe board: {text}`
    - answer: `[OKe] Your user's delegate (the OKe orchestrator) answers: {text}`
    - Note received by the orchestrator: `[OKe] Session {sender} — {kind}{ (ask {ask})}:\n{text}\nLevel {level}, after-handoff {on|off}. Answer: oke answer {sender} [--ask {ask}] --basis "..." [--guess] -- "<answer>"`
  - Questions: `open_ask(name, kind, payload: dict) -> str` (id), `pending_asks(name) -> List[dict]`, `answer_ask(name, ask_id, answer: dict) -> None` (`<dir>/asks/<id>.answer.json`), `wait_answer(name, ask_id, timeout, poll=0.5) -> Optional[dict]`, `close_ask(name, ask_id)`
  - CLI `inbox wait <owner>`: waits for `inbox_wait_seconds`. If there are notes, writes `render` to stderr and exits 2; if not, exits 0.
- [ ] **Step 1: Write failing tests**
  - `test_post_take_order`
  - `test_two_watchers_one_delivery`: when two threads `wait` and there is one `post`, the total of everything delivered is exactly 1
  - `test_newer_watcher_takes_over`
  - `test_note_posted_during_take_is_kept`
  - `test_korean_note_roundtrip`: `"Commit it"`
  - `test_ask_answer_roundtrip`
  - `test_wait_answer_times_out_none`
  - `test_inbox_wait_cli_exit_codes`: with a note, 2 and the render result in stderr; without one, 0 (timeout set to 1 second by config)
- [ ] **Step 2~4: Confirm failure → implement → confirm pass**
- [ ] **Step 5: Commit.** `feat(inbox): file inbox, watcher hand-over and asks`

### Task 6: Starting, closing and cleaning sessions (`launch.py`)

**Files:**
- Create: `oke/bin/launch.py`, `oke/bin/test_launch.py`
- Modify: `oke/bin/cli.py` (`start`, `attach`, `close`, `clean`), `oke/bin/runtime_herdr.py`, `oke/bin/runtime_bg.py` (rename `place_for_job_pm` to `place_for_session(session: dict, near=None)`. The dict it receives stays `{"name", "cwd", "folder", "git"}`. Change the team mode call sites too)

**Interfaces:**
- Consumes: `work.*`, `runtime_herdr.HerdrRuntime`, `runtime_bg.BgRuntime`, `core.find_claude`, `core.claude_config_dir`
- Produces:
  - `superpowers_installed() -> bool`: judges the way found in S10
  - `choose_runtime()`: HerdrRuntime if `HERDR_ENV == "1"`, otherwise BgRuntime
  - `first_prompt(request: str, where: str, size: Optional[str], worktree: Optional[dict]) -> str`. The exact wording is as below.
    ```
    {request}

    ---
    (OKe) You are a work session OKe started for this request.
    - You work in {where}.{ This git worktree (branch {branch}, from {base_branch}) is ready: work here, do not make another worktree.}
    - {Size: {size} (set by whoever started you).|Judge the size once you have read the code, say it in one line, and go on.}
    - Follow the superpowers workflow as it is. Ask what you need to ask the way you would ask a person, and wait for the answer.
    ```
  - `start(name, request, path=None, worktree="auto", size=None, level=None, handoff=None) -> dict`
    - `worktree` is `auto | new | here`. auto is new if it is a git repository, otherwise here. new means branch `oke/<name>`.
    - Order: check the name → check superpowers → refuse if there is a record or a live session with the same name → create the worktree → decide the place (`place_for_session`) → write `{"env": {"OKE_WORK": name, "OKE_HOME": home}}` to `<session_dir>/settings.json` → argv `["--session-id", uuid, "--name", name, "--settings", file]` (+ `["--permission-mode", m]` if config `permission_mode` is set) → `rt.start(name, place, argv, first_prompt(...), trusted, registered)` → save the record. `request` is also written to `<session_dir>/request.md`.
    - If level and handoff are not given, the defaults are used.
  - `attach(name) -> str`: for herdr, focus then `""`; for bg, returns the hint `"claude attach <name>"`
  - `close(name) -> None`: closes the session's place. The record is kept.
  - `clean(name, force_branch=False) -> dict`
    - If `git status --porcelain -uall` in the worktree gives any result, raise `WorkError` and show the list (Global Constraints).
    - If not, remove the worktree, and delete the branch only if it has been merged into base.
    - Finally, delete the record and `session_dir`.
  - CLI: `start <name> (--request TEXT | --request-file F) [--path P] [--worktree auto|new|here] [--size small|normal|large] [--level 1|2|3] [--handoff on|off]`, `attach <name>`, `close <name>`, `clean <name>`
- [ ] **Step 1: Write failing tests** (using fake herdr, fake claude, a temporary git repository)
  - `test_start_refuses_without_superpowers`: the error message contains `superpowers` and `https://github.com/obra/superpowers`
  - `test_start_argv_has_no_model_or_effort`
  - `test_start_argv_session_id_name_settings`
  - `test_settings_env_has_oke_work`
  - `test_first_prompt_variants`: with and without size, with and without worktree
  - `test_start_in_git_makes_branch_oke_name`
  - `test_start_herdr_uses_place_for_session` / `test_start_bg_outside_herdr`
  - `test_start_refuses_taken_name`
  - `test_clean_refuses_untracked_and_lists_them`: the worktree and the files must remain as they are
  - `test_clean_keeps_unmerged_branch`
  - `test_attach_bg_hint`
- [ ] **Step 2~4: Confirm failure → implement → confirm pass**
- [ ] **Step 5: Commit.** `feat(launch): start, attach, close and clean work sessions`

### Task 7: Question hooks (`hooks.py`, `hooks.json`)

Follow the S4~S9 results. If S5 is "yes" (PermissionRequest also arrives for AskUserQuestion), let AskUserQuestion pass right away in `permission`. That way the same question is not asked twice.

**Files:**
- Create: `oke/bin/hooks.py`, `oke/bin/test_hooks.py`
- Modify: `oke/hooks/hooks.json`, `oke/bin/cli.py` (`hook <event>`)

**Interfaces:**
- Consumes: `work.caller`, `work.level_of`, `work.orchestrator_alive`, `inbox.*`, `core.load_config`
- Produces: `hook <event>` takes stdin JSON and writes hook output JSON to stdout (when doing nothing, empty output, exit 0).
  - `pre-tool-use`(matcher `AskUserQuestion`)
    - If it is not a work session, or the level is 1, or the orchestrator is dead, pass immediately.
    - Otherwise, after `open_ask(kind="question", payload={"questions": ...})`, `post(kind="question", ask=id)` to the orchestrator and wait with `wait_answer(ask_wait_seconds)`.
    - When the answer arrives, output `{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow", "updatedInput": {"questions": <original>, "answers": <S4 format>}}}`.
    - In every case, do `close_ask` when it ends.
  - `permission-request`
    - The same conditions as above, plus one more. If `outside_worktree(tool_name, tool_input, root) -> bool` is True, pass immediately (goes to the person). The targets are the paths of Edit/Write/NotebookEdit/Read, and root is the record's `worktree.path`, or `cwd` if there is none.
    - When the answer arrives, `{"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": {"behavior": "allow"|"deny", "message"?: str}}}`
  - `stop`
    - If it is a work session, write `{at, kind: "turn-end", message}` (S7 field) to `<session_dir>/last.json`.
    - If the level is 2 or higher and the orchestrator is alive, post `turn-end` to the orchestrator.
    - If the record has `macro_at` and this is the first Stop after it, run `post_macro_check` and clear `macro_at`.
  - `stop-failure`: write kind `error` to `last.json`, and if the level is 2 or higher, post `error` to the orchestrator.
  - `wait-inbox` (asyncRewake: true, `Stop` and `SessionStart`, `"timeout"` per the S2 result): if the caller is a work session, owner is its name; if the orchestrator, `"orchestrator"`; if neither, exit 0 immediately. From then on it is the same as `inbox wait`.
  - `post_macro_check(name) -> Optional[str]`: if `git status --porcelain -uall` of the worktree is not empty, puts a warning string in the record's `warning`.
  - `outside_worktree` compares with `core.normalize_path` (Windows letter case, separators).
- [ ] **Step 1: Write failing tests**
  - `test_ask_passes_at_once_without_live_orchestrator`: empty output within 0.5 seconds
  - `test_ask_passes_at_level_1`
  - `test_ask_answered_returns_updated_input`: when another thread does `answer_ask`, the output JSON has the form above
  - `test_ask_times_out_empty`
  - `test_permission_outside_worktree_passes_to_human`
  - `test_outside_worktree_windows_paths`
  - `test_stop_writes_last_and_posts_at_level_2`
  - `test_stop_posts_nothing_at_level_1`
  - `test_macro_check_flags_dirty_worktree`
  - `test_wait_inbox_ignores_plain_sessions`
- [ ] **Step 2~4: Confirm failure → implement → confirm pass**
- [ ] **Step 5: Write hooks.json.** Attach `sh "${CLAUDE_PLUGIN_ROOT}/bin/oke" hook <event>` to each event. The `"timeout"` of `pre-tool-use` and `permission-request` is `ask_wait_seconds + 60` (360 with the default). `wait-inbox` is `"async": true, "asyncRewake": true`.
- [ ] **Step 6: Commit.** `feat(hooks): questions, permissions, turn ends and the inbox wake`

### Task 8: Answering, sending, registering the orchestrator

**Files:**
- Modify: `oke/bin/cli.py`, `oke/bin/work.py`
- Create: `oke/bin/test_answer.py`

**Interfaces:**
- Produces:
  - `orchestrate()`: records the calling session (`CLAUDE_CODE_SESSION_ID`, and `HERDR_PANE_ID` too under herdr) in `work.json.orchestrator`. The previous record is overwritten (one at a time). The output is `{"orchestrator": {...}, "sessions": [...]}`.
  - `answer(name, text, ask=None, basis="", guess=False)`
    - If there is an `ask` and that question is still open, do `answer_ask`.
      - For a question, convert `text` to the S4 format. For several questions, take an answer object with `--json`.
      - For a permission, `text` is `allow` or `deny[: message]`.
    - Otherwise do `post(name, "answer", text, "orchestrator")`.
    - In every case, leave `{at, by: "orchestrator", ask, text, basis, guess}` in `<session_dir>/log.jsonl`.
  - `send(name, text, sender="user", macro=False)`: `post(name, "say", text, sender)`. If `macro=True`, put `macro_at` in the record and leave a log.
  - CLI: `orchestrate`, `answer <name> [--ask ID] [--json] --basis TEXT [--guess] -- <text>`, `send <name> [--macro] [--from orchestrator] -- <text>`
- [ ] **Step 1: Write failing tests**
  - `test_orchestrate_replaces_previous`
  - `test_answer_open_ask_writes_answer_file`
  - `test_answer_without_ask_posts_note`
  - `test_answer_logs_basis_and_guess`
  - `test_send_macro_sets_macro_at`
  - `test_answer_unknown_session_fails`
- [ ] **Step 2~4: Confirm failure → implement → confirm pass**
- [ ] **Step 5: Commit.** `feat(work): orchestrate, answer and send`

### Task 9: `/oke:orchestrate` skill

**Files:**
- Create: `oke/skills/orchestrate/SKILL.md`

**Interfaces:**
- Consumes: the CLI of Tasks 4~8
- Content (this list is the whole of the skill, carrying over the spec sentences as they are):
  1. The first action is `$OKE orchestrate`. This session becomes the orchestrator, the user's delegate. It is not a supervisor.
  2. Starting: split the request as the user says, and do `$OKE start <name> --request-file ...` for each session. Pass the size with `--size` only when the user said it.
  3. On receiving a `[OKe] Session ...` note, look at that session's level and act.
     - Level 1: no notes arrive.
     - Level 2: if it is a question asking about intent (who it is for, why, what counts as success) and the record has no answer, escalate it to the user and do not answer. Answer the rest.
     - Level 3: if the record has no answer, pick the answer the session recommended and add `--guess`.
  4. Order of looking for grounds: `request.md` → that session's design and plan documents → `log.jsonl` (earlier decisions) → the repository's CLAUDE.md. Write in `--basis` one line on what it was based on.
  5. Always escalate to the person regardless of level: permissions that touch outside the worktree, external transmission that is not a handoff (web, issues, comments, deployment), irreversible things (discard, deleting uncommitted files, `reset --hard`, force push). For Bash commands, judge whether they stay inside the worktree, and escalate if not certain.
  6. Answer the handoff method question (local merge / push+PR / leave as is) only when that session's after-handoff switch is on.
  7. When escalating to the person, tell the user in one line and do nothing. After the time passes, the popup goes to the person.
  8. If the user overturns an answer given on their behalf, send `$OKE send <name> --from orchestrator -- "The premise changed: ..."`.
  9. Adjusting switches by the user's words: `$OKE level ...`, `$OKE handoff ...`
  10. Macros ("commit it" and so on) are sent with `$OKE send <name> --macro -- "<words>"`.
- [ ] **Step 1: Write SKILL.md.** Put the content above in as it is, with a line defining `$OKE` in front (`sh "${CLAUDE_PLUGIN_ROOT}/bin/oke"`).
- [ ] **Step 2: Commit.** `feat(skills): /oke:orchestrate`

### Task 10: Board (`board.py`, `oke/hooks/board.tsx`)

**Files:**
- Create: `oke/bin/board.py`, `oke/bin/test_board.py`, `oke/hooks/board.tsx`, `oke/hooks/board.test.tsx`
- Modify: `oke/hooks/hooks.json` (add `./board.tsx` to `modules`), `oke/hooks/register.tsx` and `register.test.tsx` (delete the old board pane, `oke:board` command.run, and board tick parts), `oke/commands/board.md` (text board: `$OKE board`), `oke/types/index.d.ts` (new `BoardRow` type. The old BoardPm/BoardJob/BoardNode are deleted in Task 12)

**Interfaces:**
- Produces:
  - `rows() -> List[dict]`. Each row is `{name, state, line, level, handoff, warning, runtime, guesses}`.
    - `state` is decided in the order below.
      - `stopped`: the session is dead or `last.kind == error`
      - `waiting`: there is an open question, or it is idle and the last non-empty line of the last message ends in `?` or `？`
      - `done`: idle and otherwise
      - `working`: none of the above
    - `line`: if waiting, the first line of the question; if done, the first line of the last message, each up to 80 characters
    - `guesses`: the number of items in the log that are `guess`
  - `header() -> dict`: `{orchestrator: "alive"|"none", defaults: {level, handoff}}`
  - CLI `board [--json]`: if json, `{"header":..., "rows":[...]}`, otherwise human-readable text
  - board.tsx
    - pane id `oke-board`, command `oke:board` (opens the pane), `oke board --json` every 10 seconds
    - For each row: name, state, one line, `L1/L2/L3` button (pressing it goes to the next level, `oke level`), `handoff on/off` (`oke handoff`), macro buttons `commit`/`merge`/`review` (`oke send <name> --macro -- "<phrase>"`. The phrases are "Commit this.", "Merge this.", "Get a code review of this." respectively), `go` (`oke attach`), warning and guess marks
    - At the very top, the default level and after-handoff default toggles, and an indication if there is no orchestrator
    - Raise `$.ui.notify` once at the moment the state changes to `waiting` or `stopped` (spec 2.7 "watch: stall detection → notification")
  - The "check the test exit code" of spec 2.6 is not included (my judgment). OKe cannot know the test command for every repository. Also, superpowers finishing only moves to handoff when tests are green, so the session already does the same check. The check after a macro looks only at whether the worktree is clean (Task 7 `post_macro_check`).
- [ ] **Step 1: Write failing tests**
  - `test_board.py`: `test_state_waiting_on_open_ask`, `test_state_waiting_on_question_mark`, `test_state_done`, `test_state_stopped_on_error`, `test_guesses_counted`, `test_header_without_orchestrator`
  - `board.test.tsx`: row rendering, whether the L button calls `level`, whether the macro button calls `send --macro`, whether notify is raised only once when it changes to waiting
- [ ] **Step 2~4: Confirm failure → implement → confirm `python -m unittest` and `claude plugin test oke` pass**
- [ ] **Step 5: Commit.** `feat(board): one row per work session, switches and macros`

### Task 11: New drill

**Files:**
- Modify: `drill/drill.py`, `drill/brief.md`, `drill/README.md`, `drill/test_drill.py`
- Replace: `drill/parts/*` (delete all the old parts)

**Interfaces:**
- Consumes: the current drill's machinery (toy repo setup, herdr workspace start and dialog answering, `type_line`, `wait_for`, driver `claude -p` loop, transcript search, PASS/FAIL/LOOK table) is reused. Delete the `core.ORCH_NAME` import.
- Produces: four new parts
  - part1 `small-delegated`: shop repository, level 3, after handoff on. small request → goes all the way to merge without a person typing. Checks: the `oke/<name>` branch is merged, there are no junk files in the worktree, the log has orchestrator answers, there is no `--model` in the session transcript
  - part2 `normal-level2`: level 2. A question asking about intent → the orchestrator escalates it to the user (driver); a question asking about method → the orchestrator answers. A plan document is created. After handoff off → the handoff question goes to the person
  - part3 `level1-macro`: level 1. There are zero orchestrator notes. The driver sends the board macro `commit` → the session wakes up and commits. Check: the worktree is clean
  - part4 `bg-runtime`: `claude --bg` without herdr. Starting, waking by note, `clean` refusing (uncommitted file)
  - `checks()`: the check items above. Uses none of the team mode concepts.
- [ ] **Step 1: Fix test_drill first.** Write tests that assert the new `checks()` with fake evidence.
- [ ] **Step 2: Rewrite the drill code and parts.**
- [ ] **Step 3: Run.** `python -m unittest discover -s drill -p "test_*.py"` must be OK.
- [ ] **Step 4: Run the real drill together with the user.** `python drill/drill.py all --parts 1,2,3,4`. This run costs model usage, so ask the user before starting. Show the result table to the user. If there are failures, fix them and run again.
- [ ] **Step 5: Commit.** `test(drill): drill the work-session flow`

---

## Phase 3: Delete team mode

### Task 12: Delete team mode code, skills, mod, tests and documents

Start only after passing the real drill of Task 11.

**Files:**
- Delete: `oke/bin/team.py`, `oke/agents/`(worker, reviewer, researcher), `oke/skills/orchestrator/`, `oke/skills/pm/`, `oke/skills/auto/`, `oke/commands/team.md`, `oke/hooks/register.tsx`, `oke/hooks/register.test.tsx`
- Delete tests: `test_oke.py`, `testutil.py` (the new base `worktestutil.py` replaces it. Move the needed fake settings first), `test_agents.py`, `test_children.py`, `test_claim_models.py`, `test_code_steps.py`, `test_done.py`, `test_fastpath.py`, `test_fewer_turns.py`, `test_flow.py`, `test_hardening.py`, `test_job_pms.py`, `test_pm_jobs.py`, `test_pms.py`, `test_watch.py`, `test_runtime_cmds.py`
- Delete docs: `docs/team-mode.md`, `docs/work-checklist.md`, `docs/overnight-2026-12-07.md`, `docs/probe-results.md`, `docs/probe-results-2026-12-06-team-slim.md`, `docs/oke-band.svg`, `docs/oke-org.svg`, `docs/make_org_svg.py`, `docs/figures/team-herdr*.svg`, `docs/figures/board.svg`, and all files dated before 2026-12-16 in `docs/superpowers/plans` and `docs/superpowers/specs` (keep only this design, plan and spike results)
- Modify:
  - `oke/bin/oke.py`: sends every command to `cli.main`
  - `oke/bin/cli.py`: attach the `automate` parser with `automate.add_parser`, and move `feedback` and `cost` if needed. Criterion: delete them if neither the board nor a skill uses them
  - `oke/bin/core.py`: `write_pm_assignment`, `pm_dir`, `pm_name_problem`, `all_keys`, `ORCH_NAME`, `records`, `state_path`/`load_state`/`save_state`/`EMPTY_STATE`/`KEPT_KEYS`/`RUNTIME_NAMES` (if the new code does not use them), config `models`, `lean_launch`, `effort`, `compact_min_percent`, `watch_minutes`, `allowed_models`, `theme`, `statusline`, `icons` (if the new mod does not use them)
  - `runtime_herdr.py`, `runtime_bg.py`: methods the new code does not call, such as `place_for_pm` and `close_spare`, and docstrings and comments carrying PM and job names
  - `oke/bin/test_runtime_bg.py`: change the dependency on the team base class to `worktestutil`
  - `oke/types/index.d.ts`: BoardPm/BoardJob/BoardNode, old atom types
  - `.github/workflows/ci.yml`
  - old references remaining in `drill/`
- [ ] **Step 1: Check that the new code does not import the files to be deleted.** `rg -n "import team|from team|testutil" oke/bin drill` must show results only inside files to be deleted.
- [ ] **Step 2: Delete and modify.**
- [ ] **Step 3: Find unused functions in core and runtime.** Check each function with `rg -n "\b<name>\b" oke drill`, and delete it if nothing uses it apart from the definition.
- [ ] **Step 4: Run.** `cd oke/bin && python -m unittest discover -p "test_*.py"`, `python -m unittest discover -s drill -p "test_*.py"`, and `claude plugin test oke` must all be OK.
- [ ] **Step 5: Commit.** `refactor: drop team mode`

---

## Phase 4: Documents, version, leftovers

### Task 13: README, marketplace, plugin.json, 1.0.0

**Files:**
- Modify: `README.md`, `README.ko.md` (complete rewrite), `.claude-plugin/marketplace.json`, `oke/.claude-plugin/plugin.json`

**Interfaces:**
- README structure: what it is (automating what a person did handling sessions in herdr) / installation (that superpowers is needed, and its link. claudentity is not mentioned. The spec's independence principle and "good to use together" are in open-question state, so ask the user if you want to include it) / starting sessions (inside and outside herdr) / size and the superpowers flow / delegation levels 1·2·3 and the after-handoff switch, what always goes to the person / board / orchestrator (`/oke:orchestrate`) / scheduled runs (`/oke:automate`) / privacy and cost
- description (marketplace and plugin.json): `"Run several Claude Code sessions the way you would by hand: OKe starts each job in its own session and worktree, and answers for you only as far as you let it."`
- plugin.json `version`: `1.0.0`
- [ ] **Step 1: Write.** Write the two READMEs with the same structure.
- [ ] **Step 2: Check links.** Check that every relative path in the README actually exists.
- [ ] **Step 3: Commit.** `docs: OKe 1.0 — orchestration only`

### Task 14: Leftover check

**Files:** files caught by the check

- [ ] **Step 1: Name grep.** The command below must give 0 lines of results (only git-tracked files, excluding this spec, plan and spike results documents).
  ```bash
  git ls-files | grep -v -e '^docs/superpowers/specs/2026-12-16-' -e '^docs/superpowers/plans/2026-12-16-' \
    | xargs rg -n -i -w -e 'pm' -e 'pms' -e 'assignment' -e 'verdict' -e 'reviewer' -e 'worker' \
      -e 'wiki' -e 'learn(ed|ing)?' -e 'recall' -e 'embed(ding)?s?' -e 'prov' -e 'hire' -e 'soul' \
      -e 'intake' -e 'basic mode' -e 'team mode' -e 'job pm' -e 'subagent_settings' -e 'review_round'
  ```
  Look at the caught lines one by one. Keep only those used as ordinary English words (like "worker thread"), and write the reason for keeping them in the commit message.
- [ ] **Step 2: Unused code.** For every top-level `def` and `class` in `oke/bin`, find the ones with zero references apart from the definition and delete them. Ones used only in tests are also targets. Keep the checking script in the scratchpad and do not commit it.
- [ ] **Step 3: Config keys and state fields.** For each key of `core.load_config` and each field of the `work.json` record, check that there is a place that reads it.
- [ ] **Step 4: File list.** Skim `git ls-files` to check that there are no orphan files (fixtures, svg, tracked `__pycache__` and so on). Check `.gitignore` too.
- [ ] **Step 5: Report on the user's home.** Report to the user the list and size of items under `~/.oke` that the new code does not use (`state.json`, `pms/`, `jobs/`, `archive/`, `wiki/`, `learn/`, `sessions/`, `journal/`, `backup/` and so on). **Do not delete them.**
- [ ] **Step 6: Full tests.** Run all three test commands again.
- [ ] **Step 7: Commit.** `chore: remove leftovers of the old OKe`
- [ ] **Step 8: Whole-branch review.** After getting the whole branch reviewed with superpowers requesting-code-review, move on to finishing-a-development-branch.
