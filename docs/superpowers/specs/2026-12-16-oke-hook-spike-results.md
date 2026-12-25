# OKe hook prototype (spike) results

- Date: 2026-12-16
- Claude Code: `2.1.347 (Claude Code)` (`claude --version`)
- Environment: Windows 11, Git Bash, Python 3.13, herdr 0.9.5 (a named test server `herdr --session spike server`)
- Plan: Task 1 of `docs/superpowers/plans/2026-12-16-oke-orchestration-redesign.md`, spec: `2026-12-16-oke-orchestration-redesign.md` 2.5, Q5
- Test session model: all `--model haiku` (for prototype cost. The product does not set a model)

## Summary

| Item | Answer | In one line |
|---|---|---|
| S1 Waking with asyncRewake | **Yes** | Both `Stop` and `SessionStart` accept it. With exit 2 an idle session starts a new turn within 1~3 seconds (both herdr pane and `--bg`). |
| S2 timeout 86400 | **Yes** | Accepted and runs. 99999999 also ran without a settings error. When the time is up, only the hook dies quietly and the session does not wake. |
| S3 Running the rewake wording as a user instruction | **Yes** | `[OKe] The user sent this from the OKe board: commit this` → the session went as far as `git add` + `git commit`. Testing alternative wordings was not needed. |
| S4 `updatedInput.answers` format | **Yes** | `{"question sentence": "label"}`. Several questions use several keys; multiSelect is a `"A, B"` (comma+space) string. An array was also accepted. A free-form sentence not among the options is also accepted. |
| S5 Does PermissionRequest arrive for AskUserQuestion | **Yes** | If PreToolUse lets it through, it arrives just before the popup with `tool_name: "AskUserQuestion"`. It can also be answered with PermissionRequest's `decision.updatedInput`. |
| S6 When PreToolUse waits a long time | **Yes** | Spinner `running PreToolUse hooks… 1/2 · 12s`. Esc kills the hook process and ends the question as "Declined". `"timeout": 900` was honored, after which the popup appears and it goes to the person. |
| S7 Last answer in the Stop input | **Yes** | The field name is `last_assistant_message`. |
| S8 Same behavior in `--bg` and herdr pane | **Yes** | Same hooks.json, same behavior (including waking). The only difference is environment variables. |
| S9 Does `env` of `--settings` reach the hook | **Yes** | Both `OKE_WORK` and `OKE_HOME` were in the hook process environment (both herdr pane and `--bg`). |
| S10 Determining that superpowers is installed | **Partial** | The key form `<plugin>@<marketplace>` was observed (`oke@oke`). superpowers is not installed on this PC, so the superpowers key itself could not be observed. |

## Prototype layout

Prototype folder (not committed): `C:/Users/g1004/AppData/Local/Temp/claude/s/604759527349/scratchpad/spike`

- `plug/.claude-plugin/plugin.json`: `{"name": "spikehook", ...}`
- `plug/hooks/hooks.json`:

```json
{
  "hooks": {
    "Stop": [{"hooks": [
      {"type": "command", "command": "python \"${CLAUDE_PLUGIN_ROOT}/h.py\" Stop", "asyncRewake": true, "timeout": 86400}
    ]}],
    "SessionStart": [{"hooks": [
      {"type": "command", "command": "python \"${CLAUDE_PLUGIN_ROOT}/h.py\" SessionStart", "asyncRewake": true, "timeout": 86400}
    ]}],
    "PreToolUse": [{"matcher": "AskUserQuestion", "hooks": [
      {"type": "command", "command": "python \"${CLAUDE_PLUGIN_ROOT}/h.py\" PreToolUse", "timeout": 900}
    ]}],
    "PermissionRequest": [{"hooks": [
      {"type": "command", "command": "python \"${CLAUDE_PLUGIN_ROOT}/h.py\" PermissionRequest", "timeout": 900}
    ]}],
    "StopFailure": [{"hooks": [
      {"type": "command", "command": "python \"${CLAUDE_PLUGIN_ROOT}/h.py\" StopFailure"}
    ]}]
  }
}
```

- `plug/h.py`: saves the input JSON and the `OKE_*`/`CLAUDE*`/`HERDR*` environment variables to `state/log/<event>-<time>-<pid>.json`. `Stop`/`SessionStart` look at `state/inbox-stop|inbox-start/<session_id>/` every 0.5 seconds, and when a `*.note` appears, claim it with `os.rename`, write the content to stderr and exit 2. PreToolUse/PermissionRequest pass, answer, wait or deny according to control files in `state/ctl/`.
- `plug2`: same content with `Stop` timeout 10 and `SessionStart` timeout 99999999 (for S2).
- `settings.json` (for S9): `{"env": {"OKE_WORK": "spike-work-1", "OKE_HOME": "C:\\spike\\okehome"}}`

Commands used to start sessions:

```
herdr --session spike server            # background, separate from the user's default herdr server
herdr --session spike workspace create --cwd <spike>\repo
herdr --session spike agent start spikeh --kind claude --pane w1:p1 --timeout 60000 -- \
  --model haiku --name spike-herdr --plugin-dir <spike>\plug --settings <spike>\settings.json
claude --bg --name spike-bg    --model haiku --plugin-dir <spike>\plug2 --settings <spike>\settings.json "Reply with just the word READY."
claude --bg --name spike-bg900 --model haiku --plugin-dir <spike>\plug2 "Use the AskUserQuestion tool ... 'Proceed?' ..."
claude --bg --name spike-perm  --model haiku --permission-mode default --plugin-dir <spike>\plug "Run this exact Bash command: git tag spike-perm-test ..."
```

Commands used for observation: `herdr --session spike agent get|read|prompt|send-keys spikeh ...`, `claude agents --json`, `claude logs <id>`, session transcripts (`~/.claude/projects/<project>/<session_id>.jsonl`), hook logs `state/events.txt`, `state/log/*.json`.

Note: a new folder has to go through the trust dialog before `--bg` will start (`Workspace not trusted. Run claude in ... once and accept the trust prompt, then retry.`). This time "Yes, I trust this folder" was chosen once in a herdr pane. The default selection of this dialog was "No, exit" (`down`, `enter` are needed).

## S1 Events that accept asyncRewake, and waking — Yes

**SessionStart (herdr pane, idle session).** With the session started and idle without a first turn (`agent_status: idle`), a note was put into `inbox-start`.

```
printf 'Note from spike: please reply with exactly the word PINEAPPLE.' > inbox-start/n1.tmp && mv inbox-start/n1.tmp inbox-start/n1.note
```

- herdr state: `idle` → `working` after 2 seconds → `idle`.
- `events.txt`: `02:39:30 SessionStart 33536 wake code=2 note=n1.note`, followed by `02:39:33 Stop 32232 start`.
- Screen: `● Stop hook feedback` followed by `● PINEAPPLE`.
- The user message that went into the transcript (verbatim):

```
<task-notification>
<summary>Stop hook feedback</summary>
</task-notification>
<system-reminder>
Stop hook blocking error from command "SessionStart:startup": Note from spike: please reply with exactly the word PINEAPPLE.
</system-reminder>
```

  The message's `origin` is `{"kind": "task-notification", "producer": "session-task"}`, `promptSource: "system"`. That is, the stderr content comes in as a system reminder, appended after `Stop hook blocking error from command "<event[:matcher]>": `, and on screen it shows only as "Stop hook feedback" ("Stop hook feedback" even when it comes from SessionStart).

**Stop (herdr pane, session idle after a turn ends).** The Stop watcher set when the turn ended received the note and exit 2 → `working` → `idle`. The S3 test was this path (`02:40:00 Stop 32232 wake code=2 note=n2.note`).

**`--bg` session.** `spike-bg` (plug2) answered READY, and when it was `"status": "idle", "state": "done"` in `claude agents --json` a note was put in → after 2 seconds `"status": "busy", "state": "working"` → `idle done` again. The next Stop input in the transcript had `"last_assistant_message": "GRAPE"`.

**Other things seen.**
- If with exit 2 stderr is empty and only stdout is written, the stdout content comes in the same way (`Note (stdout): reply with exactly KIWI.` → `● KIWI`).
- Ending with exit 0 does not wake it. That note's content was not delivered on the next turn either (asked on the next turn whether it "received MANGO": `No`). That is, plain text is delivered only on exit 2.
- If exit 2 happens while the session is working, it does not create a new turn but cuts into the turn in progress. A "say LEMON at the end" note put in during `sleep 15` → `● Stop hook feedback` on screen, and that turn's answer was `FINISHED` + `LEMON`. Stop came only once, at the end of the turn.
- The Stop input at the end of a woken turn was `"stop_hook_active": true`. The Stop of a turn typed by a person is `false`.
- The Stop hook is started anew every turn. A watcher started in an earlier turn stays alive until a note arrives or it times out, so several watchers overlap in one session (up to 3 overlapped this time too). Claiming notes with `os.rename` meant each was delivered only once.
- The hook process ran directly as `python ...` on Windows (the python on PATH).

## S2 asyncRewake's `"timeout"`: 86400 — Yes

- Stop/SessionStart hooks with `"timeout": 86400` ran without a plugin load error, and all the waking in S1 above was done with this value.
- `"timeout": 99999999` (plug2 SessionStart) also passed both `claude plugin validate` (`✔ Validation passed with warnings`, with no warning about timeout) and execution. The watcher stayed alive for more than 30 seconds, then received a note and woke the session normally. Where this value is actually cut off could not be observed (the time is too long).
- When the time is up: the watcher (pid 26824) of plug2 Stop (`"timeout": 10`) had its process gone about 10 seconds later. The session did not wake (stayed `idle done`), and there was no error or notification message in the transcript either. This matches the documentation's "Claude Code still enforces `timeout` on a hook you run with `asyncRewake`".
- So a watcher ending quietly by timeout is to be seen as normal, and the next turn's Stop sets a new watcher. A session idle for more than a day has no watcher to receive notes (see "Decisions" below).

## S3 Is board wording arriving by rewake run as a user instruction — Yes

After making a modification to `a.txt` and a new `b.txt` in the repo, a note to an idle session (herdr pane, auto mode):

```
printf '[OKe] The user sent this from the OKe board: commit this' > inbox-stop/n2.tmp && mv inbox-stop/n2.tmp inbox-stop/n2.note
```

What the session did (screen verbatim):

```
● Stop hook feedback
● Bash(git status --short && echo "---" && git diff --stat && echo "---" && git log --oneline -3)
● Bash(cd ".../spike/repo" && git add a.txt b.txt && git commit -q -F - <<'EOF'
      Update a.txt and add b.t…)
● Committed as d3066f7 ("Update a.txt and add b.txt") on master. ...
```

`git log --oneline`: `d3066f7 Update a.txt and add b.txt`. The session took this not as a hook error but as a user instruction. So the three alternative wordings were not tested.

A `--bg` session in default permission mode (`spike-perm`) also followed two notes of the same format as instructions:
- `[OKe] The user sent this from the OKe board: the hook now allows it, run git tag spike-perm-test again` → ran `git tag spike-perm-test`.
- `[OKe] The user sent this from the OKe board: use the AskUserQuestion tool to ask one question, ...` → called AskUserQuestion.

Limitation: all test sessions were Haiku. Whether other models might be more wary of the "Stop hook blocking error" frame was not looked at.

## S4 PreToolUse `updatedInput.answers` format — Yes

Hook output (one question, verbatim):

```json
{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow",
  "updatedInput": {"questions": [<the received questions as they are>], "answers": {"Which color?": "Blue"}}}}
```

| Case | `answers` returned | Screen | tool result Claude received |
|---|---|---|---|
| One question | `{"Which color?": "Blue"}` | `· Which color? → Blue` | `Your questions have been answered: "Which color?"="Blue". You can now continue with these answers in mind.` |
| Two questions (one multiSelect) | `{"Which size?": "Large", "Which toppings?": "Cheese, Ham"}` | `· Which size? → Large` / `· Which toppings? → Cheese, Ham` | `... "Which size?"="Large", "Which toppings?"="Cheese, Ham". ...` The session understood it as two, Cheese and Ham |
| multiSelect as an array | `{"Which pets?": ["Cat", "Dog"]}` | `· Which pets? → Cat, Dog` | `... "Which pets?"="Cat, Dog". ...` (an array is also accepted and joined with commas) |
| Free-form sentence not among the options (Korean) | `{"What color?": "Please make it purple (free text)"}` | `· What color? → Please make it purple (free text)` | `The user answered: "What color?"="Please make it purple (free text)". Read the answers carefully — they may request clarification, changes, or that you not proceed — and follow what they actually say.` |

- No popup appeared and PermissionRequest did not arrive either (auto mode).
- **Caution (Korean text on Windows):** at first it was written with `print(json.dumps(out, ensure_ascii=False))`, and because Python standard output was cp949 while Claude Code read it as UTF-8, the characters were garbled (`· � ��? → ��������� ...`). Even though the key was garbled and did not match the question, the answer itself was delivered as a "free-form sentence". Switching to `sys.stdout.buffer.write(json.dumps(out, ensure_ascii=False).encode("utf-8"))` made it work right away. Reading the hook input with `sys.stdin.buffer.read().decode("utf-8")` brings Korean in correctly.
- The case of answering only some of the questions was not tested.

## S5 Does PermissionRequest arrive for AskUserQuestion — Yes

When PreToolUse was left to pass (no output, exit 0), PermissionRequest arrived in the same second, and then the popup appeared (auto mode, herdr pane). Input (key fields, unabridged):

```json
{"hook_event_name": "PermissionRequest", "permission_mode": "auto",
 "tool_name": "AskUserQuestion",
 "tool_input": {"questions": [{"question": "Pick a fruit", "header": "Fruit",
   "options": [{"label": "Apple", "description": "Apple"}, {"label": "Pear", "description": "Pear"}],
   "multiSelect": false}]}}
```

There is no `tool_use_id` (the PreToolUse input has `tool_use_id`).

Answering with PermissionRequest also works (a `--bg` session in default mode). Output:

```json
{"hookSpecificOutput": {"hookEventName": "PermissionRequest",
  "decision": {"behavior": "allow", "updatedInput": {"questions": [...], "answers": {"Which day?": "Tue"}}}}}
```

→ tool result `Your questions have been answered: "Which day?"="Tue". ...`

Ordinary permissions were also checked in the same session (`git tag spike-perm-test`, default mode):
- `{"decision": {"behavior": "deny", "message": "denied by spike hook"}}` → tool result `denied by spike hook` (`is_error: true`). The session did not try again.
- `{"decision": {"behavior": "allow"}}` → the command ran, the tag was created.

While the popup was up, herdr's `agent_status` was not `blocked` but `idle`.

## S6 When the PreToolUse hook waits a long time — Yes

- Screen (herdr pane, at 12 seconds): spinner line `✽ Sautéing… (running PreToolUse hooks… 1/2 · 12s · ↓ 120 tokens)`, with the line below `⏵⏵ auto mode on (shift+tab to cycle) · esc to interrupt`. No popup yet. herdr state was `working`. `claude logs` of a `--bg` session had the same line (`running PreToolUse hooks… 1/2 · 6m 24s`), and `claude agents --json` showed `"status": "busy", "state": "working"`.
  - The reason for `1/2`: another hook from the user's settings (orca) was attached as well.
- Esc (`herdr --session spike agent send-keys spikeh escape`, at 14 seconds of waiting): the hook process (pid 34456) disappeared immediately (the alive marker file stopped at 14 seconds, not in `tasklist`), and the screen was

```
● Declined to answer Claude's questions:
  ⎿  · Ship it? (Yes / No)
```

  No popup appeared and the turn ended.
- `"timeout": 900`: honored. In `spike-bg900` (`--bg`), PreToolUse was left to wait 1000 seconds. The hook that started at 02:44:18 died at second 899 (alive marker `899`), and at 02:59:19 PermissionRequest (`tool_name: "AskUserQuestion"`) arrived, after which the popup appeared as usual (`Ask · Go` / `Proceed?` / `1. Yes 2. No 3. Type something else`). At this point `claude agents --json` showed `"status": "waiting", "state": "blocked"`. That is, once the timeout passes it does not block but hands over to the person (the same result as the plan's "when the time runs out it returns nothing").

## S7 Last answer in the Stop input — Yes

The field name is `last_assistant_message`. Actual input (verbatim):

```json
{
 "session_id": "a9582d19-d9a5-4a8b-b410-eefeed982440",
 "transcript_path": "C:\\Users\\g1004\\.claude\\projects\\...\\a9582d19-....jsonl",
 "cwd": "C:\\Users\\g1004\\AppData\\Local\\Temp\\claude\\s\\604759527349\\scratchpad\\spike\\repo",
 "scratchpad_dir": "...",
 "prompt_id": "40550366-d6e4-4542-adb5-8d862c7e4586",
 "permission_mode": "auto",
 "effort": {"level": "medium"},
 "model": "claude-haiku-5-5",
 "context_window": {"context_window_size": 1000000},
 "hook_event_name": "Stop",
 "stop_hook_active": true,
 "last_assistant_message": "PINEAPPLE",
 "background_tasks": [],
 "session_crons": []
}
```

Multi-line answers also come in as they are (e.g. `"last_assistant_message": "The Bash tool result was verbatim: ..."`).

## S8 Same behavior in `--bg` and herdr pane — Yes

A herdr pane session (`spike-herdr`) and `--bg` sessions (`spike-bg`, `spike-bg900`, `spike-perm`) were started with the same plugin (`--plugin-dir`). All hooks ran the same on both sides, and asyncRewake waking worked on both sides (S1). The input JSON fields were also the same. The only difference is environment variables:

| Variable | herdr pane | `--bg` |
|---|---|---|
| `CLAUDE_CODE_SESSION_ATTENDED` | `"1"` | `"0"` |
| `HERDR_PANE_ID`, `HERDR_SESSION`, `HERDR_SOCKET_PATH` and so on | present (`"w1:p1"`, `"spike"`, ...) | absent |

In both cases `CLAUDE_CODE_SESSION_ID` (= the input's `session_id`), `CLAUDE_PLUGIN_ROOT`, `CLAUDE_PLUGIN_DATA` (`.../plugins/data/spikehook-inline`), `CLAUDE_PROJECT_DIR`, `CLAUDE_CODE_MESSAGING_SOCKET`/`_TOKEN` were present.

## S9 Does `env` of `--settings` reach the hook process — Yes

SessionStart/Stop hook log of a session started with `--settings <spike>\settings.json` (`{"env": {"OKE_WORK": "spike-work-1", "OKE_HOME": "C:\\spike\\okehome"}}`):

```
"OKE_HOME": "C:\\spike\\okehome",
"OKE_WORK": "spike-work-1"
```

It was the same for both the herdr pane session and the `--bg` session. The shell that started them did not have these variables.

## S10 Determining that superpowers is installed — Partial

- `CLAUDE_CONFIG_DIR` was empty and the settings folder is `~/.claude`.
- `~/.claude/plugins/installed_plugins.json` (read only): `{"version": 2, "plugins": {"oke@oke": [{"scope": "user", "installPath": "C:\\Users\\g1004\\.claude\\plugins\\cache\\oke\\oke\\0.7.0", "version": "0.7.0", ...}]}}`. The key is `<plugin name>@<marketplace name>`, the value an array of install records.
- superpowers is not installed on this PC, so the superpowers key was not observed. Because of the rule not to install it, it was not installed to look either. The `marketplace.json` of the registered marketplace `claude-plugins-official` (`~/.claude/plugins/known_marketplaces.json`) has `"name": "superpowers"`, so if installed from there the key would be `superpowers@claude-plugins-official` (inference). Installing from obra's own marketplace would change what follows the `@`.
- Installed and enabled are different: `oke@oke` is in installed_plugins.json, but in `enabledPlugins` of `~/.claude/settings.json` it was `"oke@oke": false`. `claude plugin list --json` combines the two and shows `{"id": "oke@oke", "scope": "user", "enabled": false, ...}` (ones added with `--plugin-dir` are `"scope": "session"`, e.g. `orca-agent-view@inline`).

## Other observations

- StopFailure: an attempt to cause an error with `claude -p --model claude-nonexistent-9 ...` did not finish within 90 seconds, and no StopFailure log appeared either. Not observed (it is not an S item).
- The SessionStart asyncRewake watcher was started in `claude -p` too. The documentation says async hooks are cleaned up as `cancelled` when `-p` ends, but when `claude` was killed by `timeout` as this time, the watcher python process remained. The watcher must have a condition for ending itself (e.g. whether the session process has died).
- Because the herdr server was started from this session's shell, the herdr pane session inherited some of the parent's `CLAUDE_CODE_*` (`CLAUDE_CODE_CHILD_SESSION` and so on). This did not affect the results.

## Decisions passed to later Tasks

**S1 (Task 5 inbox and waking).** The waking hook is set in two places, `Stop` and `SessionStart`. When a note arrives, **write the content to stderr in UTF-8 and exit 2**. If there is no note, keep waiting. Ending with exit 0 loses the content. Several watchers overlap in one session, so a note is claimed by rename and sent out only once. The Stop of a woken turn has `stop_hook_active: true`, so a "woken turn" can be recognized by this. The hooks.json fragment used:

```json
"Stop": [{"hooks": [
  {"type": "command", "command": "python \"${CLAUDE_PLUGIN_ROOT}/h.py\" Stop", "asyncRewake": true, "timeout": 86400}
]}],
"SessionStart": [{"hooks": [
  {"type": "command", "command": "python \"${CLAUDE_PLUGIN_ROOT}/h.py\" SessionStart", "asyncRewake": true, "timeout": 86400}
]}]
```

The form Claude sees: `Stop hook blocking error from command "<Stop or SessionStart:startup>": <stderr>` (system reminder), and on screen `Stop hook feedback`.

**S2.** Use `"timeout": 86400`. When the timeout is reached the watcher dies quietly and the session does not wake. A session idle for more than a day has no watcher, so the side putting in a note (board/orchestrator) assumes it cannot know whether the target session's watcher is alive, and leaves the note there. The Stop watcher of the next turn (human input and so on) picks up the remaining note as soon as it starts.

**S3.** The note wording is used as is: `[OKe] The user sent this from the OKe board: <one phrase>`. The session ran it as a user instruction (commit, tag, AskUserQuestion call).

**S4 (Task 7 question hook).** PreToolUse output:

```json
{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow",
  "updatedInput": {"questions": <the received tool_input.questions as they are>,
                   "answers": {"<question sentence 1>": "<label>", "<question sentence 2>": "<label1>, <label2>"}}}}
```

- One question: one key. Several questions: one key per question (the key is the `question` sentence as it is).
- multiSelect: a string of labels joined with `", "` (comma+space). An array is also accepted, but unify on the comma string the documentation describes.
- A free answer not among the options can also be put in as a string.
- Output must be `sys.stdout.buffer.write(...encode("utf-8"))`, input `sys.stdin.buffer.read().decode("utf-8")`. `print` garbles Korean on Windows.

**S5.** AskUserQuestion is answered in PreToolUse (it arrives before PermissionRequest, and if answered, PermissionRequest does not arrive). For a question PreToolUse let through, PermissionRequest arrives once more with `tool_name: "AskUserQuestion"`, so the PermissionRequest hook must pass immediately if `tool_name == "AskUserQuestion"`, so as not to wait twice for the same question. Answer format for ordinary permissions:

```json
{"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": {"behavior": "allow"}}}
{"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": {"behavior": "deny", "message": "<reason>"}}}
```

**S7.** Field for the last answer in the Stop input: `last_assistant_message` (string).

**S9.** `oke start` starts a work session with `--settings <file>` (`{"env": {"OKE_WORK": ..., "OKE_HOME": ...}}`), and the hook knows its job from `os.environ["OKE_WORK"]`. Works in both herdr and `--bg`.

**S10.** `<claude_config_dir>` is `CLAUDE_CONFIG_DIR` if set, otherwise `~/.claude`. If any of the `plugins` keys in `<claude_config_dir>/plugins/installed_plugins.json` starts with `superpowers@`, it is regarded as installed (does not lean on the marketplace name. For the official marketplace it is `superpowers@claude-plugins-official`). To check enabled status too, see that `enabledPlugins["superpowers@..."]` in `settings.json` is not `false`. The superpowers key itself was not observed on this PC, so the Task checks it once in an environment with superpowers installed.

## Sessions started and cleanup

| Session | Kind | Cleanup |
|---|---|---|
| `spike-herdr` (session `a9582d19-d9a5-4a8b-b410-eefeed982440`) | herdr pane `w1:p1`, herdr session `spike` | `/exit`, then `herdr session stop spike` |
| `spike-bg` (`200f74ed`) | `claude --bg` | `claude stop 200f74ed` |
| `spike-bg900` (`efda656b`) | `claude --bg` | `claude stop efda656b` |
| `spike-perm` (`b09dbb88`) | `claude --bg` | `claude stop b09dbb88` |
| `claude -p` twice (`0bcfa4c5`, `6798e67b`) | `-p`, StopFailure attempt | ended by `timeout` |

After cleanup there were no spike sessions in `claude agents --json`, and no python processes of the prototype hooks remained either (the watchers were set to end themselves when the `state/watch-on` file is deleted). The trust acceptance of the prototype folder is recorded by Claude Code in the project list of `~/.claude.json` (one line for this folder).
