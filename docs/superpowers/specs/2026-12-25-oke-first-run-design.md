# OKe: a first run that shows what OKe does, and an orchestrator trusted to judge

Date: 2026-12-25. Status: approved 2026-12-25. The user asked for this design after an audit, then decided:
**while a switch is on, what comes to the user is the orchestrator's judgment**, not more rules in code. They declined
sending every script named deploy, publish or release, and every connected (MCP) tool, to the user. They added the
cleanup, the GitHub page and the drill guide (3 to 5). With the approval they asked that nothing but `README.ko.md` stays
in Korean.

## Why

The goal is an OKe many people love. Two things stand in the way first:

- **The first run hides the point.** OKe is "one of them answers the others for you", but both switches start off and
  nobody says so. `oke start` prints `started <name> in <folder>`, and the skill never has the orchestrator offer a
  switch. Without herdr the session has no tab either, so a new user can see nothing happen.
- **The README promises more than the code does.** It says anything sent out "always comes to you". The guard knows a
  fixed set of commands; deploys, uploads and MCP tools go to the orchestrator, which decides (run against
  `guard.reason`, 2026-12-25). That is how it should work, so the words change, and the orchestrator gets a clear test.

**Goals.** A new user sees the orchestrator answer a session in their first sitting. The README says
plainly what the code stops and what the orchestrator judges.

**Not in this.** Notifications, a morning summary, a demo recording, new guard rules, a new setting.

**Would make it a failure.** Auto-answer turned on without the user's yes. An orchestrator that hands
back so much that the switch is worth little.

## 1. What comes to the user

### Approaches

- (a) **More rules in code.** Predictable, but more dialogs, and the list is never complete. Proposed first; declined.
- (b) **Remove the guard too.** Purest, but the user asked for that guard on 2026-12-24 and did not ask to drop it.
- (c) **Keep the guard as it is; the orchestrator judges the rest by a clear test.** *Picked, from the user's answer.*

### What changes

`guard.py` stays as it is. The skill changes. Today it lists "a deploy" and anything sent out as always the user's,
which leaves nothing to judge. For what the guard lets through, the orchestrator asks instead:

1. **Did the user's request, or the plan they approved, call for this?** Then allow it, also a deploy, an upload or an
   MCP tool that writes.
2. **Is it an ordinary step of that work that changes nothing outside** (reading an issue, a local `release` script that
   only builds)? Then allow it.
3. **Otherwise**, or when it cannot tell what a script would do after reading it, hand it to the user.

What cannot be undone stays the user's, as now, also when no rule in code catches it: `terraform destroy`, dropping a
database. So does a handoff while auto-ship is off, through whatever tool: merging a PR with an MCP tool is a merge.

### What the README says

> 🔒 **Risky calls stay yours.** OKe always hands you deletes outside the worktree, global installs and commands like a
> force push. For the rest, the orchestrator judges as you would: what you asked for goes ahead, and what you didn't ask
> for, or can't be undone, comes to you.

The guide says which part is code and which is judgment, and that `bypassPermissions`, auto mode and your own allow rules
ask for less, so both see less.

## 2. The first run

### Approaches

- (a) **auto-answer on by default.** The quickest demo, but it acts for people who never said yes.
- (b) **Print a hint about the switches.** Cheap, and easy to miss.
- (c) **The orchestrator asks once, after the first start.** *Proposed.* One question, at the moment it makes sense.

### What the user sees

```
Started login-fix on branch oke/login-fix.
Open it any time: claude attach login-fix

It will stop to ask things: which approach, whether the plan is fine. Shall I answer those for you?
  1. Yes, for login-fix
  2. Yes, for every new session too
  3. No, I'll answer myself
I'll still bring you anything risky you didn't ask for, and the merge.
```

- 1 turns auto-answer on for that session. 2 does that and makes it the default. 3 changes nothing.
- auto-ship is not offered; the last line says the merge stays theirs.
- The session starts working at once and does not wait for the answer. A popup already on its screen stays the user's.
- When several sessions start from one request, it asks once, for all of them.
- It asks once per computer. It never asks when a switch was given with the start, when a default is on, or when any
  session has a switch on. Someone who upgrades with everything off is asked once.

### How

- `oke start` prints how to open the session, for every runtime.
- When the question is due, it also prints one line telling the orchestrator to ask, and notes in `work.json` that it
  did (`offered`). Code decides **when**, the skill says **how**, so `/clear` cannot make it ask twice.
- The note is written with the start's final save: a start that fails does not use the question up.
- `--after` does not trigger it: nothing runs yet. The later `--now` can.

### `/oke:doctor`

`oke doctor` checks the setup and changes nothing. One line per check, with the fix under what is wrong:

```
ok    Claude Code 2.1.358 (2.1.348 or later)
ok    Python 3.12, git 2.43
FAIL  superpowers is not installed
      claude plugin install superpowers@claude-plugins-official
ok    ~/.oke can be written, config.json is fine
note  no herdr: sessions run in the background; open one with claude attach <name>
note  no orchestrator is watching: type /oke:orchestrate
```

- It also checks that Claude Code trusts this repository, which a background start needs, and `crossSessionInbound`,
  which adopted sessions need.
- Exit code 1 only on a FAIL. It starts no session and uses no network. The README points to it right after the install.

## 3. Code cleanup

No behavior changes, except the text board's headings.

- **Shared git helpers.** `after.py` and `overlap.py` call seven private functions of `diff.py`. Those move to a new
  `span.py` ("where a session's work begins and ends"), with public names. `diff.py` keeps what draws a diff.
- **`launch.start`.** About 200 lines with four functions inside it. It becomes a small class for one start: reserve the
  name, prepare the place, start, and roll back. Its tests stay as they are and must pass unchanged.
- **The text board.** `oke board` lists the sessions under the pane's headings, NEEDS YOU first, for people without the
  pane. An empty one says what to type.

## 4. The GitHub page

- **Description** (today it describes the version before 1.0): "Run many Claude Code sessions at once. One of them
  answers the others for you."
- **Topics:** `claude-code`, `claude-code-plugin`, `ai-agents`, `git-worktree`, `developer-tools`, `orchestration`.
- **Release:** tag `v1.6.0` on its version commit, with short notes. It has no tags today.

These are live as soon as they are made, so they wait for the approval of this design.

## 5. The drill guide

- `drill/README.md` becomes English, with no Korean copy.
- Every other Korean text becomes English too: the drill's prompts, test data, old specs, plans and reports. The Korean
  guide goes, and `README.ko.md` links to the English one. Test data stays outside ASCII, so UTF-8 is still tested.
- It says "parts 1 to 6" clearly at the top, what each costs, and which one to run first (`--parts 5,6`).
- `CONTRIBUTING.md`, short: how to run the three test suites, and when a change needs the drill.

## Tests

- **First run:** the line prints once; not after a failed start, with a switch given, or with one already on.
- **Doctor:** each FAIL and note against the fake `claude`, on all three systems in CI.
- **Judgment, with the drill:** new cases in part 5, the switch on. A deploy the request asks for (allowed), one it does
  not (handed to the user), a harmless local `release` script (allowed), a `terraform destroy` (handed over). These use
  fake programs that only write a file. An MCP case needs a small local server.
- **First question, live:** a fresh `~/.oke`, one job, the question, answer 1, and the orchestrator answering the
  session's first question.
- **Cleanup:** the 510 unit, 85 drill and 73 board tests pass before and after each step.

The drill needs a Claude login and uses the user's plan, so it runs only with their yes. Docs change with the code, in
English, and `README.ko.md` with `README.md`.

## Risks

- **A wrong judgment is not caught by code.** The orchestrator may allow a deploy or an upload it should not have. That
  follows from the decision above. The drill cases measure it, and `oke decisions` shows what it allowed.
- **The `launch.start` change** touches the riskiest function, so it goes last among the code.

## Order

1. The orchestrator's test in the skill, with the README's new wording.
2. The question after the first start.
3. `/oke:doctor`.
4. The GitHub page, and the drill guide.
5. Cleanup: the text board, the git helpers, `launch.start`.

Each can merge alone, but the question must not ship before the orchestrator's test.

## Left to the builder

Exact wording, and doctor's order of checks.
